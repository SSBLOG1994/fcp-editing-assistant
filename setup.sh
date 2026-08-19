#!/bin/bash
# セットアップスクリプト
#
# 使い方: ターミナルでこのファイルがある場所に移動して
#   bash setup.sh
#
# 何をするか:
#   1. 必要なツール(ffmpeg)が入っているか確認し、無ければ入れる
#   2. 文字起こしツールを入れる(任意)
#   3. 動作確認をする

set -u

cd "$(dirname "$0")"

echo ""
echo "============================================"
echo " 動画編集アシスタント セットアップ"
echo "============================================"
echo ""

# --- macOS / Apple Silicon の確認 -------------------------------------------
if [ "$(uname)" != "Darwin" ]; then
    echo "❌ このツールは macOS 専用です(Final Cut Pro を使うため)"
    exit 1
fi
if [ "$(uname -m)" != "arm64" ]; then
    echo "❌ このツールは Apple Silicon (M1以降) 専用です"
    echo "   文字起こしエンジンが Apple Silicon の機械学習機構を使うためです"
    exit 1
fi

# --- Homebrew の確認 --------------------------------------------------------
echo "▶ Homebrew を確認しています..."
if ! command -v brew >/dev/null 2>&1; then
    echo ""
    echo "❌ Homebrew が入っていません。"
    echo "   これはツールを入れるための道具です。先に以下を実行してください:"
    echo ""
    echo '   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"'
    echo ""
    echo "   入れ終わったら、もう一度 bash setup.sh を実行してください。"
    exit 1
fi
echo "  ✅ あります"

# --- ffmpeg -----------------------------------------------------------------
echo ""
echo "▶ ffmpeg を確認しています(動画を扱うのに必須)..."
if command -v ffmpeg >/dev/null 2>&1; then
    echo "  ✅ あります"
else
    echo "  入っていないので、これから入れます(数分かかります)"
    if brew install ffmpeg; then
        echo "  ✅ 入りました"
    else
        echo "  ❌ 失敗しました。手動で「brew install ffmpeg」を試してください"
        exit 1
    fi
fi

# --- Python -----------------------------------------------------------------
echo ""
echo "▶ Python を確認しています..."
if ! command -v python3 >/dev/null 2>&1; then
    echo "  ❌ Python3 がありません。brew install python で入れてください"
    exit 1
fi
echo "  ✅ $(python3 --version)"

# --- 文字起こし(任意) ------------------------------------------------------
echo ""
echo "▶ 文字起こしツールを入れますか?"
echo "  動画の音声を自動で文字にするために使います。"
echo "  初回はモデルのダウンロードで数GB使います。"
echo ""
read -r -p "  入れる場合は y、あとで入れる場合は n [y/N]: " answer

if [ "${answer:-n}" = "y" ] || [ "${answer:-n}" = "Y" ]; then
    echo "  mlx-qwen3-asr を入れます..."
    if python3 -m pip install --quiet "mlx-qwen3-asr[aligner]"; then
        echo "  ✅ 入りました"
    else
        echo "  ⚠️  失敗しました。Homebrew管理のPythonでは直接インストールできません。"
        echo "     仮想環境を作ってから再実行してください:"
        echo "       python3 -m venv .venv && source .venv/bin/activate && bash setup.sh"
    fi
else
    echo "  スキップしました(あとで docs/セットアップ.md を見て入れられます)"
fi

# --- 映像解析(Gemini) -------------------------------------------------------
echo ""
echo "▶ 映像解析ツールを入れますか?"
echo "  長い動画を漏れなく見るために Gemini を使います。"
echo "  1時間の動画で十数円ほどかかります(要APIキー)。"
echo ""
read -r -p "  入れる場合は y [y/N]: " vision

if [ "${vision:-n}" = "y" ] || [ "${vision:-n}" = "Y" ]; then
    if python3 -m pip install --quiet google-genai; then
        echo "  ✅ 入りました"
    else
        echo "  ⚠️  失敗しました。Homebrew管理のPythonでは直接インストールできません。"
        echo "     仮想環境を作ってから再実行してください:"
        echo "       python3 -m venv .venv && source .venv/bin/activate && bash setup.sh"
    fi
    if [ -z "${GEMINI_API_KEY:-}" ]; then
        echo ""
        echo "  APIキーの設定がまだです。以下を行ってください:"
        echo ""
        echo "    1. https://aistudio.google.com/apikey でキーを取得"
        echo "    2. 課金設定を有効にする(無料枠だと素材が学習に使われます)"
        echo "    3. 次の行を ~/.zshrc に追記して、ターミナルを開き直す"
        echo ""
        echo "       export GEMINI_API_KEY=\"取得したキー\""
        echo ""
    else
        echo "  ✅ GEMINI_API_KEY は設定済みです"
    fi
else
    echo "  スキップしました"
fi

# --- 動作確認 ---------------------------------------------------------------
echo ""
echo "▶ 動作を確認しています..."
python3 scripts/check_setup.py

echo ""
echo "============================================"
echo " 次にやること"
echo "============================================"
echo ""
echo " 1. Final Cut Pro を持っていない場合は App Store で購入"
echo "    (無くても動作確認まではできます)"
echo ""
echo " 2. 過去に作った動画を learn/ に置く"
echo "    詳しくは learn/README.md"
echo ""
echo " 3. Claude Code で /learn-style を実行"
echo "    質問に答えると、あなたの編集の好みが記録されます"
echo ""
echo " 4. 以降は /video-edit で編集できます"
echo ""
