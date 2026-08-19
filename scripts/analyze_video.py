#!/usr/bin/env python3
"""動画をGeminiに渡して、全編を漏れなく見てもらう。

Claudeは静止画しか読めないため、フレームを抜いて見ると間隔より短い場面を取りこぼす。
Geminiは動画をネイティブに(1フレーム/秒で)処理できるので、
「いつ何が起きたか」を全編分、タイムスタンプ付きで取得できる。

- 解析が終わった素材はGoogle側から即座に削除する(放置すると最大48時間残る)
- 上限(低解像度3時間/標準1時間)を超える長尺は自動で分割して解析し、結果を結合する

事前準備:
    pip install google-genai
    export GEMINI_API_KEY="..."     # https://aistudio.google.com/apikey
    ※ 無料枠は素材がモデル学習に使われる。課金設定を有効にすること

使い方:
    python3 scripts/analyze_video.py 素材.mov
    python3 scripts/analyze_video.py 素材.mov --focus "釣りのロケ。魚がかかる瞬間を重視"
    python3 scripts/analyze_video.py 素材.mov -o work/案件名/scenes.json
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

DEFAULT_MODEL = "gemini-3.7-flash"

# モデルが一度に見られる上限より安全側に切る(低解像度3h/標準1hが公称)
CHUNK_LIMIT_SEC = {"low": 170 * 60, "default": 50 * 60}

SCHEMA = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "start": {"type": "string", "description": "開始時刻 MM:SS または HH:MM:SS"},
            "end": {"type": "string", "description": "終了時刻 MM:SS または HH:MM:SS"},
            "description": {"type": "string", "description": "この区間で何が起きているか"},
            "subject": {"type": "string", "description": "画面の主役(人物、対象物、風景など)"},
            "highlight": {"type": "boolean", "description": "見せ場・使えそうな場面か"},
            "issue": {"type": "string", "description": "撮影上の問題(ブレ、ピンボケ、露出、事故)。無ければ空"},
            "audio": {"type": "string", "description": "音声で起きていること(発話の要旨、歓声、環境音)"},
        },
        "required": ["start", "end", "description", "highlight"],
    },
}

BASE_PROMPT = """この動画を最初から最後まで、抜けなく分析してください。

動画を意味のある区間に区切り、各区間について次を記録します。

- start / end: 時刻(MM:SS 形式。1時間を超える場合は HH:MM:SS)
- description: その区間で何が起きているか。具体的に
- subject: 画面の主役
- highlight: 編集で使えそうな見せ場なら true
- issue: ブレ、ピンボケ、露出の問題、撮影事故があれば記載。無ければ空文字
- audio: 音声で起きていること(発話の要旨、歓声、環境音)

重要な指示:

1. **全編を通して分析すること。** 途中を飛ばさない。動画の末尾まで必ず到達すること
2. 区間は内容が変わるところで区切る。無理に等間隔にしない
3. 短い見せ場(1〜2秒)も見落とさず拾うこと
4. 判断に迷う場面は highlight を false にし、description に迷う理由を書くこと
5. 推測で補わない。映っていないことは書かない
"""


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def to_seconds(stamp: str) -> float:
    """MM:SS / HH:MM:SS を秒に変換する"""
    parts = [p.strip() for p in str(stamp).split(":")]
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        return 0.0
    if len(nums) == 3:
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    return nums[0] if nums else 0.0


def to_stamp(sec: float) -> str:
    h, rest = divmod(int(sec), 3600)
    m, s = divmod(rest, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def probe_duration(path: Path) -> float | None:
    if not shutil.which("ffprobe"):
        return None
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True,
    )
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None


def split_video(path: Path, chunk_sec: float, outdir: Path) -> list[Path]:
    """再エンコードせずにキーフレーム境界で分割する"""
    if not shutil.which("ffmpeg"):
        sys.exit(
            "❌ この動画は一度に解析できる長さを超えていますが、"
            "分割に必要な ffmpeg がありません:  brew install ffmpeg"
        )
    pattern = outdir / f"{path.stem}_%03d{path.suffix}"
    r = subprocess.run(
        ["ffmpeg", "-nostdin", "-y", "-i", str(path), "-c", "copy",
         "-f", "segment", "-segment_time", str(chunk_sec),
         "-reset_timestamps", "1", str(pattern)],
        capture_output=True, text=True,
    )
    chunks = sorted(outdir.glob(f"{path.stem}_*{path.suffix}"))
    if r.returncode != 0 or not chunks:
        sys.exit(f"❌ 分割に失敗しました:\n{r.stderr[-500:]}")
    return chunks


def analyze_file(client, types, path: Path, prompt: str, config_args: dict,
                 model: str) -> list[dict]:
    """1ファイルをアップロード→解析→Google側から削除。削除は失敗時も必ず試みる"""
    size_mb = path.stat().st_size / 1024 / 1024
    log(f"▶ アップロード中: {path.name} ({size_mb:.0f}MB)")
    myfile = client.files.upload(file=str(path))
    try:
        log("▶ Gemini側で処理中...")
        waited = 0
        while not myfile.state or myfile.state.name != "ACTIVE":
            if myfile.state and myfile.state.name == "FAILED":
                detail = getattr(myfile, "error", None)
                msg = getattr(detail, "message", None) or detail or "(理由の情報なし)"
                sys.exit(
                    f"Gemini側の処理に失敗しました: {msg}\n"
                    "ファイルが壊れている、対応外のコーデック、"
                    "または映像トラックが無い可能性があります。\n"
                    "  ffprobe -v error -show_streams 対象ファイル   で中身を確認してください"
                )
            time.sleep(5)
            waited += 5
            if waited % 30 == 0:
                log(f"  ...{waited}秒経過")
            myfile = client.files.get(name=myfile.name)

        log(f"▶ 解析中(model={model})...")
        response = client.models.generate_content(
            model=model,
            contents=[myfile, prompt],
            config=types.GenerateContentConfig(**config_args),
        )
    finally:
        # 素材を外部に残さない。解析の成否に関わらず削除する
        try:
            client.files.delete(name=myfile.name)
            log("▶ アップロードした素材をGoogle側から削除しました")
        except Exception as e:  # 削除失敗は致命ではないが、残ることは必ず伝える
            log(f"⚠️  Google側のファイル削除に失敗しました({e})。"
                "最大48時間で自動削除されます")

    try:
        return json.loads(response.text)
    except json.JSONDecodeError:
        sys.exit(
            "❌ 応答をJSONとして解釈できませんでした。"
            "出力が長すぎて途切れた可能性があります。"
            "--chunk-minutes で分割を細かくして再実行してください。\n"
            f"応答先頭: {response.text[:300]}"
        )


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("video", type=Path)
    p.add_argument("-o", "--output", type=Path, help="JSON出力先(省略時は標準出力)")
    p.add_argument(
        "--focus",
        help="素材の性質と、見てほしい観点。例: 'ロケ映像。魚がかかる瞬間を重視'",
    )
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument(
        "--resolution", choices=["low", "default"], default="low",
        help="low は 100トークン/秒、default は 300トークン/秒(既定: low)",
    )
    p.add_argument(
        "--chunk-minutes", type=float,
        help="この分数ごとに分割して解析する(省略時は上限超過のときだけ自動分割)",
    )
    args = p.parse_args()

    if not args.video.exists():
        sys.exit(f"見つかりません: {args.video}")

    if not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")):
        sys.exit(
            "GEMINI_API_KEY が設定されていません。\n"
            "  1. https://aistudio.google.com/apikey でキーを取得\n"
            "  2. export GEMINI_API_KEY=\"取得したキー\"\n"
            "  ※ 無料枠は素材がモデル学習に使われます。課金設定を有効にしてください"
        )

    try:
        from google import genai
        from google.genai import types
    except ImportError:
        sys.exit("google-genai が必要です:  pip install google-genai")

    client = genai.Client()

    prompt = BASE_PROMPT
    if args.focus:
        prompt += f"\n## この素材について\n\n{args.focus}\n\n上記を踏まえて重点的に見てください。"

    config_args = {
        "response_mime_type": "application/json",
        "response_schema": SCHEMA,
        # 関数呼び出しは使わないので無効化する(有効なままだとSDKが警告を出す)
        "automatic_function_calling": types.AutomaticFunctionCallingConfig(disable=True),
    }
    if args.resolution == "low":
        try:
            config_args["media_resolution"] = types.MediaResolution.MEDIA_RESOLUTION_LOW
        except AttributeError:
            log("  ※ 解像度指定に対応していないSDKのため既定値で実行します")

    duration = probe_duration(args.video)
    limit = (args.chunk_minutes * 60) if args.chunk_minutes \
        else CHUNK_LIMIT_SEC[args.resolution]

    scenes: list[dict] = []
    if duration and duration > limit:
        n = int(duration // limit) + 1
        log(f"▶ 全長 {duration / 60:.1f}分は一度に解析できる上限を超えるため、"
            f"{n}分割して解析します")
        with tempfile.TemporaryDirectory() as td:
            chunks = split_video(args.video, limit, Path(td))
            # -c copy はキーフレーム境界で切るため各チャンクの実尺を測って積算する
            offset = 0.0
            for i, chunk in enumerate(chunks):
                log(f"--- チャンク {i + 1}/{len(chunks)} (開始位置 {to_stamp(offset)}) ---")
                part = analyze_file(client, types, chunk, prompt, config_args, args.model)
                for s in part:
                    s["start_sec"] = to_seconds(s.get("start", "0:00")) + offset
                    s["end_sec"] = to_seconds(s.get("end", "0:00")) + offset
                    s["start"] = to_stamp(s["start_sec"])
                    s["end"] = to_stamp(s["end_sec"])
                scenes += part
                offset += probe_duration(chunk) or limit
    else:
        if duration is None:
            log("⚠️  ffprobe が無いため尺を確認できません。上限超過の自動分割は働きません")
        scenes = analyze_file(client, types, args.video, prompt, config_args, args.model)
        for s in scenes:
            s["start_sec"] = to_seconds(s.get("start", "0:00"))
            s["end_sec"] = to_seconds(s.get("end", "0:00"))

    body = json.dumps(scenes, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(body, encoding="utf-8")
        log(f"\n✅ {len(scenes)}区間を {args.output} に書き出しました")
    else:
        print(body)

    highlights = [s for s in scenes if s.get("highlight")]
    issues = [s for s in scenes if s.get("issue")]
    last = max((s["end_sec"] for s in scenes), default=0)
    log(f"   見せ場 {len(highlights)}箇所 / 要注意 {len(issues)}箇所 / "
        f"最終区間 {last / 60:.1f}分地点")
    if duration and last < duration * 0.9:
        log(f"⚠️  動画は {duration / 60:.1f}分ありますが、解析は "
            f"{last / 60:.1f}分地点までしか届いていません。"
            "--chunk-minutes で分割を細かくして再実行してください")


if __name__ == "__main__":
    main()
