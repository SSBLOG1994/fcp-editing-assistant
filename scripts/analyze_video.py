#!/usr/bin/env python3
"""動画をGeminiに渡して、全編を漏れなく見てもらう。

Claudeは静止画しか読めないため、フレームを抜いて見ると間隔より短い場面を取りこぼす。
Geminiは動画をネイティブに(1フレーム/秒で)処理できるので、
「いつ何が起きたか」を全編分、タイムスタンプ付きで取得できる。

事前準備:
    pip install google-genai
    export GEMINI_API_KEY="..."     # https://aistudio.google.com/apikey

使い方:
    python3 scripts/analyze_video.py 素材.mov
    python3 scripts/analyze_video.py 素材.mov --focus "釣りのロケ。魚がかかる瞬間と魚体が見える場面を重視"
    python3 scripts/analyze_video.py 素材.mov -o work/案件名/scenes.json
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path

# 低解像度で 100トークン/秒、標準で 300トークン/秒。
# 1時間の動画でも低解像度なら十数円で済むので、既定は low にする。
DEFAULT_MODEL = "gemini-3.7-flash"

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

    size_mb = args.video.stat().st_size / 1024 / 1024
    print(f"▶ アップロード中: {args.video.name} ({size_mb:.0f}MB)", file=sys.stderr)
    myfile = client.files.upload(file=str(args.video))

    print("▶ Gemini側で処理中...", file=sys.stderr)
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
            print(f"  ...{waited}秒経過", file=sys.stderr)
        myfile = client.files.get(name=myfile.name)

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
            print("  ※ 解像度指定に対応していないSDKのため既定値で実行します", file=sys.stderr)

    print(f"▶ 解析中(model={args.model}, resolution={args.resolution})...", file=sys.stderr)
    response = client.models.generate_content(
        model=args.model,
        contents=[myfile, prompt],
        config=types.GenerateContentConfig(**config_args),
    )

    try:
        scenes = json.loads(response.text)
    except json.JSONDecodeError:
        sys.exit(f"JSONとして解釈できませんでした:\n{response.text[:500]}")

    # 秒に変換した値を足しておく(後段のツールが扱いやすいように)
    for s in scenes:
        s["start_sec"] = to_seconds(s.get("start", "0:00"))
        s["end_sec"] = to_seconds(s.get("end", "0:00"))

    body = json.dumps(scenes, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(body, encoding="utf-8")
        print(f"\n✅ {len(scenes)}区間を {args.output} に書き出しました", file=sys.stderr)
    else:
        print(body)

    highlights = [s for s in scenes if s.get("highlight")]
    issues = [s for s in scenes if s.get("issue")]
    last = max((s["end_sec"] for s in scenes), default=0)
    print(
        f"   見せ場 {len(highlights)}箇所 / 要注意 {len(issues)}箇所 / "
        f"最終区間 {last / 60:.1f}分地点",
        file=sys.stderr,
    )
    print(
        "   ※ 最終区間が動画の尺と大きく違う場合、全編を見きれていない可能性があります",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
