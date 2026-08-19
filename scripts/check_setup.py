#!/usr/bin/env python3
"""セットアップ状況を診断する。何が足りないかと、その入れ方を出す。

    python3 scripts/check_setup.py
"""

import importlib.util
import os
import platform
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def cmd_exists(name: str) -> bool:
    return shutil.which(name) is not None


def module_exists(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def app_exists(*names: str) -> bool:
    return any(Path(f"/Applications/{n}.app").exists() for n in names)


def check(label: str, ok: bool, need: str, fix: str = "") -> bool:
    mark = "✅" if ok else ("❌" if need == "必須" else "⚠️ ")
    print(f"  {mark} {label:24} {'' if ok else f'[{need}]'}")
    if not ok and fix:
        print(f"       → {fix}")
    return ok


def main() -> None:
    print("\n=== 環境 ===")
    print(f"  {platform.system()} {platform.mac_ver()[0]} / {platform.machine()}")
    print(f"  Python {platform.python_version()}")
    if platform.machine() != "arm64":
        print("  ⚠️  Apple Silicon ではありません。文字起こしのMLX版は使えません")

    print("\n=== 必須 ===")
    required = [
        check("ffmpeg", cmd_exists("ffmpeg"), "必須", "brew install ffmpeg"),
        check("ffprobe", cmd_exists("ffprobe"), "必須", "ffmpeg に同梱"),
        check("xmllint", cmd_exists("xmllint"), "必須", "macOS標準。無ければ brew install libxml2"),
    ]

    print("\n=== 文字起こし(どちらか) ===")
    asr = module_exists("mlx_qwen3_asr") or cmd_exists("mlx_qwen3_asr")
    whisper = cmd_exists("whisper-cli") or module_exists("mlx_whisper")
    check("mlx-qwen3-asr", asr, "推奨", 'pip install "mlx-qwen3-asr[aligner]"')
    check("whisper系(代替)", whisper, "任意", "brew install whisper-cpp")

    print("\n=== 映像解析(長尺を漏れなく見る) ===")
    genai_ok = module_exists("google.genai")
    api_key = bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))
    check("google-genai", genai_ok, "推奨", "pip install google-genai")
    check("GEMINI_API_KEY", api_key, "推奨",
          'export GEMINI_API_KEY="..." → https://aistudio.google.com/apikey')
    if api_key:
        print("       ※ 無料枠だと素材がモデル学習に使われます。課金設定の確認を")

    print("\n=== 出力先 ===")
    fcp = app_exists("Final Cut Pro")
    check("Final Cut Pro", fcp, "任意", "App Storeから購入。無くてもFCPXML生成とDTD検証は可能")

    print("\n=== プロジェクト ===")
    files = [
        ("DTD (v1.13)", ROOT / "samples/v113.dtd"),
        ("生成スクリプト", ROOT / "scripts/gen_fcpxml.py"),
        ("スタイル定義", ROOT / ".claude/skills/video-edit/references/style-metrics.md"),
    ]
    for label, p in files:
        check(label, p.exists(), "必須", f"{p} がありません")

    print("\n=== スタイル定義の記入状況 ===")
    for name in ("style-metrics.md", "cut-decisions.md"):
        p = ROOT / ".claude/skills/video-edit/references" / name
        if not p.exists():
            print(f"  ❌ {name:20} ファイルなし")
            continue
        text = p.read_text(encoding="utf-8")
        unfilled = "status: 未記入" in text
        mark = "⚠️ " if unfilled else "✅"
        state = "未記入 → /learn-style で埋める" if unfilled else "記入あり"
        print(f"  {mark} {name:20} {state}")

    print("\n=== 動作確認 ===")
    if all(required[2:]):  # xmllint があれば生成→検証は通せる
        # xmllintは日本語を含む絶対パスのDTDを解決できないため、cwdを移して相対パスで渡す
        r = subprocess.run(
            ["python3", "scripts/gen_fcpxml.py",
             "samples/sample_transcript.json", "-o", "/tmp/_check.fcpxml"],
            capture_output=True, text=True, cwd=ROOT,
        )
        if r.returncode == 0:
            v = subprocess.run(
                ["xmllint", "--noout", "--dtdvalid",
                 "samples/v113.dtd", "/tmp/_check.fcpxml"],
                capture_output=True, text=True, cwd=ROOT,
            )
            print("  ✅ FCPXML生成 → DTD検証 OK" if v.returncode == 0
                  else f"  ❌ DTD検証に失敗\n{v.stderr}")
        else:
            print(f"  ❌ 生成に失敗\n{r.stderr}")
    else:
        print("  ⏭  必須ツールが揃っていないためスキップ")

    print("\n次にやることは docs/セットアップ.md を参照\n")


if __name__ == "__main__":
    main()
