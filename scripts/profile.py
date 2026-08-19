#!/usr/bin/env python3
"""編集スタイルのプロファイルを管理する。

プロファイルは「誰の編集か」でも「どんなテイストの動画か」でも分けられる。
    例) 山元 / 外注Aさん / 釣りチャンネル / 商品紹介 / ショート縦型

使い方:
    python3 scripts/profile.py list           一覧と記入状況
    python3 scripts/profile.py new 釣り        新規作成
    python3 scripts/profile.py use 釣り        これを使う状態にする
    python3 scripts/profile.py current        いま選ばれているもの
    python3 scripts/profile.py path           選択中プロファイルのパス
    python3 scripts/profile.py copy 釣り 渓流   既存を複製して派生を作る
"""

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROFILES = ROOT / "profiles"
TEMPLATE = PROFILES / "_template"
ACTIVE_FILE = PROFILES / ".active"
FILES = ("style-metrics.md", "cut-decisions.md")


def all_profiles() -> list[str]:
    if not PROFILES.exists():
        return []
    return sorted(
        d.name for d in PROFILES.iterdir()
        if d.is_dir() and not d.name.startswith("_") and not d.name.startswith(".")
    )


def get_active() -> str | None:
    if ACTIVE_FILE.exists():
        name = ACTIVE_FILE.read_text(encoding="utf-8").strip()
        if name and (PROFILES / name).is_dir():
            return name
    return None


def filled_state(name: str) -> str:
    """記入済みか未記入かを返す"""
    d = PROFILES / name
    states = []
    for f in FILES:
        p = d / f
        if not p.exists():
            states.append("欠落")
        elif "status: 未記入" in p.read_text(encoding="utf-8"):
            states.append("未記入")
        else:
            states.append("記入あり")
    return " / ".join(f"{f.split('-')[0]}:{s}" for f, s in zip(FILES, states))


def cmd_list() -> None:
    names = all_profiles()
    active = get_active()
    if not names:
        print("プロファイルがありません。")
        print("  python3 scripts/profile.py new <名前>   で作成してください")
        return
    print("\nプロファイル一覧:\n")
    for n in names:
        mark = "▶" if n == active else " "
        print(f" {mark} {n:20} {filled_state(n)}")
    print()
    if active:
        print(f"選択中: {active}")
    else:
        print("選択中: なし →  python3 scripts/profile.py use <名前>")
    print()


def valid_name(name: str) -> bool:
    """プロファイル名として安全か。パス区切りを含む名前は profiles/ の外に
    書き込めてしまう(パストラバーサル)ため拒否する"""
    return bool(name) and not name.startswith((".", "_")) and name == Path(name).name


def cmd_new(name: str) -> None:
    if not valid_name(name):
        sys.exit("その名前は使えません(先頭の . _ とパス区切りは不可)")
    dest = PROFILES / name
    if dest.exists():
        sys.exit(f"すでにあります: {name}")
    if not TEMPLATE.exists():
        sys.exit(f"雛形が見つかりません: {TEMPLATE}")
    shutil.copytree(TEMPLATE, dest)
    print(f"✅ 作成しました: profiles/{name}/")
    if not get_active():
        ACTIVE_FILE.write_text(name, encoding="utf-8")
        print(f"   選択中に設定しました")
    print(f"\n中身を埋めるには Claude Code で:  /learn-style")


def cmd_copy(src: str, dest_name: str) -> None:
    if not valid_name(dest_name):
        sys.exit("その名前は使えません(先頭の . _ とパス区切りは不可)")
    src_dir = PROFILES / src
    dest = PROFILES / dest_name
    if not src_dir.is_dir():
        sys.exit(f"見つかりません: {src}")
    if dest.exists():
        sys.exit(f"すでにあります: {dest_name}")
    shutil.copytree(src_dir, dest)
    print(f"✅ {src} を複製して {dest_name} を作成しました")


def cmd_use(name: str) -> None:
    if not valid_name(name) or not (PROFILES / name).is_dir():
        print(f"見つかりません: {name}\n")
        cmd_list()
        sys.exit(1)
    ACTIVE_FILE.write_text(name, encoding="utf-8")
    print(f"✅ 選択中のプロファイル: {name}")
    print(f"   {filled_state(name)}")


def cmd_current() -> None:
    active = get_active()
    if not active:
        print("選択されていません")
        sys.exit(1)
    print(active)


def cmd_path() -> None:
    active = get_active()
    if not active:
        sys.exit("プロファイルが選択されていません")
    print(PROFILES / active)


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("list")
    n = sub.add_parser("new"); n.add_argument("name")
    u = sub.add_parser("use"); u.add_argument("name")
    c = sub.add_parser("copy"); c.add_argument("src"); c.add_argument("dest")
    sub.add_parser("current")
    sub.add_parser("path")
    args = p.parse_args()

    PROFILES.mkdir(exist_ok=True)

    if args.cmd == "new":
        cmd_new(args.name)
    elif args.cmd == "use":
        cmd_use(args.name)
    elif args.cmd == "copy":
        cmd_copy(args.src, args.dest)
    elif args.cmd == "current":
        cmd_current()
    elif args.cmd == "path":
        cmd_path()
    else:
        cmd_list()


if __name__ == "__main__":
    main()
