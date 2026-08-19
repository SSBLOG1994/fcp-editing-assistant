#!/usr/bin/env python3
"""音声・動画を文字起こしして、中間表現JSONに変換する。

パイプラインの入口。出力は gen_fcpxml.py がそのまま読める形式:
    [{"start": 1.23, "end": 4.56, "speaker": "A", "text": "..."}, ...]

使い方:
    # 単一ファイル(話者1人、または話者不明のミックス)
    python3 scripts/transcribe.py 素材.mov -o work/案件/transcript.json
    python3 scripts/transcribe.py 素材.mov --speaker 山田

    # マルチトラック(話者ごとに別ファイル)
    python3 scripts/transcribe.py --track 山田=trackA.wav --track 佐藤=trackB.wav -o transcript.json

エンジンは mlx-qwen3-asr(Apple Silicon専用。日本語word timestamp対応)。

注意:
    - 単一ミックス音声で話者が複数いる場合、このスクリプトは話者を推定しない。
      speaker は指定値(既定 "?")のまま出すので、話者分離は別工程で行うこと。
    - マルチトラックのかぶり(クロストーク)除去は行わない。
      同時刻に複数トラックで同じ発話が出た場合の除去は docs/設計.md を参照。
"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def die(msg: str) -> None:
    sys.exit(f"❌ {msg}")


def to_wav16k(src: Path, tmpdir: Path) -> Path:
    """バックエンドが確実に読めるよう 16kHz mono WAV に変換する"""
    if not shutil.which("ffmpeg"):
        die("ffmpeg が必要です:  brew install ffmpeg")
    out = tmpdir / (src.stem + "_16k.wav")
    r = subprocess.run(
        ["ffmpeg", "-nostdin", "-y", "-i", str(src),
         "-vn", "-ac", "1", "-ar", "16000", str(out)],
        capture_output=True, text=True,
    )
    if r.returncode != 0 or not out.exists():
        die(f"音声変換に失敗しました: {src}\n{r.stderr[-500:]}")
    return out


def run_qwen(wav: Path, language: str, model: str | None) -> list[dict]:
    """mlx-qwen3-asr で文字起こしする。--timestamps でword-levelの時刻が付く"""
    cmd = ["mlx-qwen3-asr", str(wav), "-f", "json", "--timestamps",
           "--language", language]
    if model:
        cmd += ["--model", model]
    with tempfile.TemporaryDirectory() as td:
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=td)
        if r.returncode != 0:
            die(f"mlx-qwen3-asr が失敗しました:\n{r.stderr[-800:]}")
        # 出力先はバージョンにより stdout かファイルの可能性があるため両方を探す
        raw = None
        try:
            raw = json.loads(r.stdout)
        except json.JSONDecodeError:
            for f in sorted(Path(td).glob("*.json")):
                raw = json.loads(f.read_text(encoding="utf-8"))
                break
        if raw is None:
            die(
                "mlx-qwen3-asr のJSON出力を取得できませんでした。\n"
                f"stdout先頭: {r.stdout[:300]!r}"
            )

    segs = raw.get("segments") if isinstance(raw, dict) else raw
    if not segs:
        # タイムスタンプ無しでtextだけ返るケース
        text = raw.get("text", "") if isinstance(raw, dict) else ""
        return [{"start": 0.0, "end": 0.0, "text": text}] if text else []
    return [
        {"start": float(s["start"]), "end": float(s["end"]), "text": s["text"]}
        for s in segs
        if s.get("text", "").strip()
    ]


ENDINGS = "。．.!?！?"


def run_qwen_fulltext(wav: Path, language: str, model: str | None) -> str:
    """句読点付きの全文を取得する。

    --timestamps を付けた出力は単語ごとに分割されており句読点が落ちるため、
    文の切れ目を知るには句読点付きの全文が別途必要になる。
    """
    cmd = ["mlx-qwen3-asr", str(wav), "--stdout-only", "--no-progress",
           "--language", language]
    if model:
        cmd += ["--model", model]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        return ""
    return r.stdout.strip()


def split_sentences(text: str, max_chars: int) -> list[str]:
    """句読点で文に割る。長すぎる文は読点で、それでも長ければ字数で割る"""
    out: list[str] = []
    buf = ""
    for ch in text:
        buf += ch
        if ch in ENDINGS:
            out.append(buf.strip())
            buf = ""
    if buf.strip():
        out.append(buf.strip())

    result: list[str] = []
    for sent in out:
        while len(sent) > max_chars:
            # 上限内で最も後ろの読点を探し、無ければ字数で切る
            cut = max(sent.rfind("、", 0, max_chars), sent.rfind("，", 0, max_chars))
            if cut <= 0:
                cut = max_chars - 1
            result.append(sent[:cut + 1].strip())
            sent = sent[cut + 1:].strip()
        if sent:
            result.append(sent)
    return result


def group_into_sentences(
    words: list[dict], full_text: str, max_gap: float, max_chars: int,
) -> list[dict]:
    """単語単位の結果を文単位にまとめる。

    単語のまま出すとテロップが「今日」「は」「動画」とバラバラになるためまとめ直す。
    句読点付きの全文が取れていれば、その文の切れ目に単語列を割り当てる(精度が高い)。
    取れていない場合は、語間の無音と字数で機械的に区切る。
    """
    if not words:
        return []

    sentences = split_sentences(full_text, max_chars) if full_text else []
    if sentences:
        # 句読点を除いた文字数で単語列を消費し、文の境界に対応する時刻を求める
        out: list[dict] = []
        idx = 0
        for sent in sentences:
            target = len("".join(c for c in sent if c not in ENDINGS + "、，"))
            if idx >= len(words):
                break
            start_idx = idx
            got = 0
            while idx < len(words) and got < target:
                got += len(words[idx]["text"])
                idx += 1
            out.append({
                "start": words[start_idx]["start"],
                "end": words[idx - 1]["end"],
                "text": sent,
            })
        if idx < len(words):  # 取りこぼした語を最後の文に足す
            if out:
                out[-1]["end"] = words[-1]["end"]
        return out

    # フォールバック: 無音と字数で区切る
    out = []
    buf: list[dict] = []

    def flush() -> None:
        if not buf:
            return
        text = "".join(w["text"] for w in buf).strip()
        if text:
            out.append({"start": buf[0]["start"], "end": buf[-1]["end"], "text": text})
        buf.clear()

    for w in words:
        if buf:
            gap = w["start"] - buf[-1]["end"]
            cur_len = sum(len(x["text"]) for x in buf)
            if gap >= max_gap or cur_len + len(w["text"]) > max_chars:
                flush()
        buf.append(w)
    flush()
    return out


def transcribe_one(
    src: Path, speaker: str, language: str, model: str | None, tmpdir: Path,
    granularity: str, max_gap: float, max_chars: int,
) -> list[dict]:
    print(f"▶ 文字起こし中: {src.name} (話者: {speaker})", file=sys.stderr)
    wav = to_wav16k(src, tmpdir)
    words = run_qwen(wav, language, model)
    if granularity == "sentence":
        full = run_qwen_fulltext(wav, language, model)
        if not full:
            print("   ※ 句読点付き全文を取得できず、無音と字数で区切ります",
                  file=sys.stderr)
        segs = group_into_sentences(words, full, max_gap, max_chars)
        print(f"   {len(words)}語 → {len(segs)}文", file=sys.stderr)
    else:
        segs = words
        print(f"   {len(segs)}語", file=sys.stderr)
    for x in segs:
        x["speaker"] = speaker
    return segs


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("input", nargs="?", type=Path, help="音声または動画ファイル")
    p.add_argument("--speaker", default="?",
                   help="単一ファイル時の話者ラベル(既定 '?' = 未確定)")
    p.add_argument("--track", action="append", default=[],
                   metavar="話者=ファイル", help="マルチトラック指定。複数回使える")
    p.add_argument("-o", "--output", type=Path, help="出力JSON(省略時は標準出力)")
    p.add_argument("--language", default="Japanese")
    p.add_argument("--model", help="例: Qwen/Qwen3-ASR-0.6B(省略時はツールの既定)")
    p.add_argument(
        "--granularity", choices=["sentence", "word"], default="sentence",
        help="sentence=文単位にまとめる(既定、テロップ向き) / word=単語単位のまま",
    )
    p.add_argument("--max-gap", type=float, default=0.6,
                   help="この秒数以上空いたら文を区切る(既定0.6)")
    p.add_argument("--max-chars", type=int, default=40,
                   help="1文の最大文字数。超えたら区切る(既定40)")
    args = p.parse_args()

    # 入力の組み立て: (話者, ファイル) のリスト
    jobs: list[tuple[str, Path]] = []
    for t in args.track:
        if "=" not in t:
            die(f"--track は 話者=ファイル の形式で指定してください: {t}")
        name, _, path = t.partition("=")
        jobs.append((name.strip(), Path(path).expanduser()))
    if args.input:
        jobs.append((args.speaker, args.input))
    if not jobs:
        die("入力がありません。ファイルを指定するか --track を使ってください")
    for _, f in jobs:
        if not f.exists():
            die(f"見つかりません: {f}")

    import platform
    if platform.machine() != "arm64":
        die("このツールは Apple Silicon 専用です(mlx-qwen3-asr がMLX依存のため)")
    if not shutil.which("mlx-qwen3-asr"):
        die('mlx-qwen3-asr が必要です:  pip install "mlx-qwen3-asr[aligner]"')

    merged: list[dict] = []
    with tempfile.TemporaryDirectory() as td:
        for speaker, src in jobs:
            merged += transcribe_one(
                src, speaker, args.language, args.model, Path(td),
                args.granularity, args.max_gap, args.max_chars,
            )
    merged.sort(key=lambda s: (s["start"], s["end"]))

    if len(jobs) > 1:
        print(
            "ℹ️  マルチトラックをマージしました。かぶり(同一発話の重複)の除去は"
            "行っていません。docs/設計.md の手順で確認してください",
            file=sys.stderr,
        )
    if any(s["speaker"] == "?" for s in merged):
        print(
            "ℹ️  話者が未確定(?)のセグメントがあります。話者分離は別工程で行い、"
            "speaker を実名に置き換えてください",
            file=sys.stderr,
        )

    body = json.dumps(merged, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(body, encoding="utf-8")
        print(f"✅ {len(merged)}セグメントを {args.output} に書き出しました",
              file=sys.stderr)
    else:
        print(body)


if __name__ == "__main__":
    main()
