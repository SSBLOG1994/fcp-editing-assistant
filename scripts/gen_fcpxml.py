#!/usr/bin/env python3
"""話者ラベル付き文字起こしJSONから、話者別カラーのテロップFCPXMLを生成する。

入力JSON (中間表現):
    [{"start": 1.23, "end": 4.56, "speaker": "A", "text": "..."}, ...]

使い方:
    python3 scripts/gen_fcpxml.py input.json -o out.fcpxml
"""

import argparse
import json
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 実FCP書き出しから確認したリテラル値。先頭の "..." は省略ではなくFCPの表記そのもの
TEXT_EFFECT_UID = (
    ".../Titles.localized/Basic Text.localized/Text.localized/Text.moti"
)

# 未登録の話者に自動で割り当てる色。視認性と区別しやすさで選んだ順
SPEAKER_PALETTE = [
    "1 0.85 0.2 1",    # 黄
    "0.35 0.8 1 1",    # 水色
    "0.6 1 0.6 1",     # 黄緑
    "1 0.65 0.85 1",   # ピンク
    "1 0.7 0.35 1",    # オレンジ
    "0.8 0.75 1 1",    # 藤色
]

# プロファイル未登録時の既定値。学習済みスタイルは profiles/<名前>/style.json が持ち、
# ここは「控えめな側に倒した汎用値」に留める
DEFAULT_STYLE_CONFIG = {
    "font": "Hiragino Sans",  # 未インストールのフォントを指定するとFCPが黙って差し替える
    "font_size": 72,
    "bold": True,
    "stroke_color": "0 0 0 1",
    "stroke_width": 6,
    "alignment": "center",
    # fontColorはRGBA 0〜1のスペース区切り(0-255ではない)
    # 単一ミックス音声のSPEAKER_00は実行ごとに番号が入れ替わるため、実名に寄せてから使う
    "speakers": {
        "A": {"color": "1 0.85 0.2 1", "name": "話者A"},   # 黄
        "B": {"color": "0.35 0.8 1 1", "name": "話者B"},   # 水色
        "C": {"color": "0.6 1 0.6 1", "name": "話者C"},    # 黄緑
    },
    "default_speaker": {"color": "1 1 1 1", "name": "不明"},
}


def load_style(profile: str | None) -> tuple[dict, str]:
    """スタイル設定を読む。優先順: --profile 指定 > 選択中プロファイル > 既定値。

    learn-style で学習した内容を生成物に反映する要の部分。
    どこから読んだかを必ず返し、呼び出し側で利用者に明示する。
    """
    name = profile
    if name is None:
        active = ROOT / "profiles" / ".active"
        if active.exists():
            name = active.read_text(encoding="utf-8").strip() or None

    if name:
        path = ROOT / "profiles" / name / "style.json"
        if not path.exists():
            sys.exit(
                f"プロファイル '{name}' に style.json がありません: {path}\n"
                "  python3 scripts/profile.py list  で状態を確認してください"
            )
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            sys.exit(f"style.json の形式が不正です ({path}): {e}")
        cfg = {**DEFAULT_STYLE_CONFIG, **loaded}
        return cfg, f"プロファイル '{name}'"
    return dict(DEFAULT_STYLE_CONFIG), "既定値(プロファイル未選択)"


def to_time(seconds: float, fps: int) -> str:
    """秒をFCPXMLの有理数表記に変換する。フレーム境界に丸める"""
    frames = round(seconds * fps)
    return f"{frames}/{fps}s"


def build(
    segments: list[dict], fps: int, width: int, height: int, version: str,
    style: dict,
) -> ET.Element:
    total = max((s["end"] for s in segments), default=0)
    # 末尾に余白を1秒足す
    seq_dur = to_time(total + 1, fps)
    # frameDurationは 1/fps 秒。100/3000s のような表記にする
    frame_dur = Fraction(100, 100 * fps)

    fcpxml = ET.Element("fcpxml", version=version)
    resources = ET.SubElement(fcpxml, "resources")
    ET.SubElement(
        resources, "format",
        id="r1", name=f"FFVideoFormat{height}p{fps}",
        frameDuration=f"{frame_dur.numerator}/{frame_dur.denominator}s",
        width=str(width), height=str(height),
        colorSpace="1-1-1 (Rec. 709)",
    )
    ET.SubElement(resources, "effect", id="r2", name="Text", uid=TEXT_EFFECT_UID)

    library = ET.SubElement(fcpxml, "library")
    event = ET.SubElement(library, "event", name="Telop")
    project = ET.SubElement(event, "project", name="SpeakerColors")
    sequence = ET.SubElement(
        project, "sequence",
        format="r1", duration=seq_dur, tcStart="0s", tcFormat="NDF",
        audioLayout="stereo", audioRate="48k",
    )
    spine = ET.SubElement(sequence, "spine")
    # gapにアンカーする。アンカー要素のoffsetは親のローカル時間座標なので、
    # start="0s" のgapにぶら下げれば秒数をそのまま使える
    gap = ET.SubElement(
        spine, "gap", name="Gap", offset="0s", start="0s", duration=seq_dur
    )

    # style.json に登録の無い話者にはパレットから順に色を割り当てる。
    # transcribe.py は任意の話者名(実名など)を付けられるため、
    # 固定キー(A/B/C)だけだと全員が既定色になってしまう
    assigned: dict[str, dict] = {}
    palette_idx = 0

    def resolve_speaker(name: str) -> dict:
        nonlocal palette_idx
        if name in style["speakers"]:
            return style["speakers"][name]
        if name in assigned:
            return assigned[name]
        if name in ("?", ""):
            return style["default_speaker"]
        color = SPEAKER_PALETTE[palette_idx % len(SPEAKER_PALETTE)]
        palette_idx += 1
        assigned[name] = {"color": color, "name": name}
        return assigned[name]

    for i, seg in enumerate(segments):
        speaker = seg.get("speaker", "?")
        spk = resolve_speaker(speaker)
        text = seg["text"].strip()
        if not text:
            continue

        style_id = f"ts{i}"
        title = ET.SubElement(
            gap, "title",
            ref="r2", lane="1",
            offset=to_time(seg["start"], fps),
            duration=to_time(seg["end"] - seg["start"], fps),
            name=f"{speaker}: {text[:20]}",
            start="0s",
            # サブロールを分けるとFCP側で話者別に一括表示ON/OFFができる
            role=f"Titles.{spk['name']}",
        )
        text_el = ET.SubElement(title, "text")
        ET.SubElement(text_el, "text-style", ref=style_id).text = text

        style_def = ET.SubElement(title, "text-style-def", id=style_id)
        attrs = {
            "font": style["font"],
            "fontSize": str(style["font_size"]),
            "fontColor": spk["color"],
            "strokeColor": style["stroke_color"],
            "strokeWidth": str(style["stroke_width"]),
            "alignment": style["alignment"],
        }
        if style.get("bold"):
            attrs["bold"] = "1"
        ET.SubElement(style_def, "text-style", **attrs)

    return fcpxml


def validate(target: Path, version: str) -> bool:
    """生成したFCPXMLをApple公式DTDで検証する。

    xmllintは日本語などを含む絶対パスのDTDを解決できないため、
    プロジェクトルートに移動して相対パスで渡す。
    利用者が xmllint を直接叩かなくて済むよう、生成時に自動で走らせる。
    """
    if not shutil.which("xmllint"):
        print("ℹ️  xmllint が無いため検証をスキップしました")
        return True

    root_dir = Path(__file__).resolve().parent.parent
    dtd = root_dir / "samples" / f"v{version.replace('.', '')}.dtd"
    if not dtd.exists():
        print(f"ℹ️  DTDが見つからないため検証をスキップしました ({dtd.name})")
        return True

    r = subprocess.run(
        ["xmllint", "--noout", "--dtdvalid",
         str(dtd.relative_to(root_dir)), str(target.resolve())],
        capture_output=True, text=True, cwd=root_dir,
    )
    if r.returncode == 0:
        print(f"✅ DTD {version} で検証を通過しました")
        return True
    print(f"❌ DTD検証に失敗しました\n{r.stderr}")
    return False


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("input", type=Path, help="文字起こしJSON")
    p.add_argument("-o", "--output", type=Path, default=Path("out.fcpxml"))
    p.add_argument("--fps", type=int, default=30)
    # 1.13(FCP 11系)と1.14(FCP 12系)でtitle/text関連の定義は同一
    p.add_argument("--fcpxml-version", default="1.13", choices=["1.13", "1.14"])
    p.add_argument("--width", type=int, default=1920)
    p.add_argument("--height", type=int, default=1080)
    p.add_argument("--no-validate", action="store_true", help="DTD検証をしない")
    p.add_argument("--profile", help="使うプロファイル名(省略時は選択中→既定値の順)")
    args = p.parse_args()

    style, source = load_style(args.profile)
    print(f"スタイル: {source}")

    segments = json.loads(args.input.read_text(encoding="utf-8"))
    known = set(style["speakers"])
    unknown = sorted({s.get("speaker", "?") for s in segments} - known - {"?", ""})
    if unknown:
        print(
            f"ℹ️  style.json に未登録の話者に色を自動割り当てしました: {', '.join(unknown)}\n"
            "   色を固定したい場合は style.json の speakers に追記してください"
        )
    root = build(segments, args.fps, args.width, args.height, args.fcpxml_version, style)
    ET.indent(root, space="    ")

    body = ET.tostring(root, encoding="unicode")
    args.output.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n' + body,
        encoding="utf-8",
    )
    print(f"{args.output} に {len(segments)} 件のテロップを書き出しました")

    if not args.no_validate:
        validate(args.output, args.fcpxml_version)


if __name__ == "__main__":
    main()
