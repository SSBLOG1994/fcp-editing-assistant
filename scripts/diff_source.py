#!/usr/bin/env python3
"""完成プロジェクトから「元素材のどこを使い、どこを切ったか」を割り出す。

完成プロジェクトには素材内の使用開始位置が記録されている
(FCPXMLなら asset-clip の start、CapCutなら source_timerange)。
素材の全長との差分が「切った部分」になる。ここに取捨選択のクセが出る。

使い方:
    python3 scripts/diff_source.py 完成版.fcpxml
    python3 scripts/diff_source.py ~/Movies/CapCut/.../draft_info.json
    python3 scripts/diff_source.py 完成版.fcpxml --json   # 機械処理用
"""

import argparse
import json
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path
from urllib.parse import unquote


def parse_time(value: str | None) -> float | None:
    if not value or not value.endswith("s"):
        return None
    body = value[:-1]
    try:
        return float(Fraction(body)) if "/" in body else float(body)
    except (ValueError, ZeroDivisionError):
        return None


def merge(spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """重なる区間をまとめる"""
    if not spans:
        return []
    merged = [list(s) for s in sorted(spans)]
    out = [merged[0]]
    for start, end in merged[1:]:
        if start <= out[-1][1] + 1e-6:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return [(a, b) for a, b in out]


def invert(spans: list[tuple[float, float]], total: float) -> list[tuple[float, float]]:
    """採用区間の補集合 = 切った区間"""
    gaps, cursor = [], 0.0
    for start, end in spans:
        if start > cursor + 1e-6:
            gaps.append((cursor, start))
        cursor = max(cursor, end)
    if total and cursor < total - 1e-6:
        gaps.append((cursor, total))
    return gaps


def from_fcpxml(path: Path) -> dict:
    root = ET.parse(path).getroot()
    assets: dict[str, dict] = {}
    for a in root.iter("asset"):
        aid = a.get("id")
        if not aid:
            continue
        src = a.get("src")
        if not src:
            rep = a.find("media-rep")
            src = rep.get("src") if rep is not None else None
        assets[aid] = {
            "name": a.get("name") or aid,
            "path": unquote(src.replace("file://", "")) if src else "(不明)",
            "total": parse_time(a.get("duration")) or 0.0,
            "spans": [],
        }

    # asset-clip のほか、素材を直接参照する video / audio 要素も使用区間として数える
    for tag in ("asset-clip", "video", "audio"):
        for clip in root.iter(tag):
            ref = clip.get("ref")
            if ref not in assets:
                continue
            start = parse_time(clip.get("start")) or 0.0
            dur = parse_time(clip.get("duration"))
            if dur:
                assets[ref]["spans"].append((start, start + dur))

    # マルチカムはアングル内の素材使用と、タイムライン上で選ばれた範囲が別物なので
    # 正確な採用区間を出せない。黙って間違った結果を出すより、明示して止まる方が安全
    mc = sum(1 for _ in root.iter("mc-clip"))
    if mc:
        print(
            f"⚠️  マルチカムクリップ(mc-clip)が {mc}箇所あります。\n"
            "    このツールはマルチカムの採用区間を正確に算出できません。\n"
            "    以下の結果には信頼できない区間が含まれます。学習の根拠に使わないでください。"
        )
    return assets


def from_capcut(path: Path) -> dict:
    d = json.loads(path.read_text(encoding="utf-8"))
    assets: dict[str, dict] = {}
    for kind in ("videos", "audios"):
        for v in d.get("materials", {}).get(kind, []):
            vid = v.get("id")
            if not vid:
                continue
            p = v.get("path") or "(不明)"
            assets[vid] = {
                "name": v.get("material_name") or Path(p).name,
                "path": p,
                "total": v.get("duration", 0) / 1e6,
                "spans": [],
            }

    for track in d.get("tracks", []):
        for seg in track.get("segments", []):
            mid = seg.get("material_id")
            if mid not in assets:
                continue
            src = seg.get("source_timerange") or {}
            start = src.get("start", 0) / 1e6
            dur = src.get("duration", 0) / 1e6
            if dur:
                assets[mid]["spans"].append((start, start + dur))
    return assets


def consolidate(assets: dict) -> dict:
    """同一ファイルを1つにまとめる。

    CapCutもFCPXMLも、同じファイルを複数回使うと別IDで登録されることがある。
    素材単位で「どこを使ってどこを切ったか」を見たいので、パスで集約する。
    """
    by_path: dict[str, dict] = {}
    for a in assets.values():
        key = a["path"]
        if key in by_path:
            by_path[key]["spans"].extend(a["spans"])
            by_path[key]["total"] = max(by_path[key]["total"], a["total"])
        else:
            by_path[key] = {**a, "spans": list(a["spans"])}
    return by_path


def fmt(sec: float) -> str:
    m, s = divmod(sec, 60)
    return f"{int(m):02d}:{s:05.2f}"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("input", type=Path)
    p.add_argument("--json", action="store_true", help="JSONで出力する")
    p.add_argument(
        "--min-gap", type=float, default=1.0,
        help="これより短い不採用区間は表示しない(既定1.0秒)",
    )
    args = p.parse_args()

    if not args.input.exists():
        raise SystemExit(f"見つかりません: {args.input}")

    assets = (
        from_capcut(args.input)
        if args.input.suffix == ".json"
        else from_fcpxml(args.input)
    )
    assets = consolidate({k: v for k, v in assets.items() if v["spans"]})
    if not assets:
        raise SystemExit("素材の使用情報が見つかりませんでした")

    result = []
    for a in assets.values():
        used = merge(a["spans"])
        cut = [g for g in invert(used, a["total"]) if g[1] - g[0] >= args.min_gap]
        used_total = sum(e - s for s, e in used)
        result.append({**a, "used": used, "cut": cut, "used_total": used_total})

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=list))
        return

    for r in result:
        ratio = (r["used_total"] / r["total"] * 100) if r["total"] else 0
        print(f"\n■ {r['name']}")
        print(f"  {r['path']}")
        print(
            f"  全長 {fmt(r['total'])} / 採用 {fmt(r['used_total'])} ({ratio:.0f}%) "
            f"/ 採用区間 {len(r['used'])}箇所"
        )
        print("  ── 採用 ──")
        for s, e in r["used"]:
            print(f"    {fmt(s)} 〜 {fmt(e)}  ({e - s:.1f}秒)")
        if r["cut"]:
            print(f"  ── 不採用({args.min_gap}秒以上) ──")
            for s, e in r["cut"]:
                print(f"    {fmt(s)} 〜 {fmt(e)}  ({e - s:.1f}秒)")

    print(
        "\nヒント: 不採用区間のフレームを見るには\n"
        "  ffmpeg -ss <秒> -i <素材> -frames:v 1 -q:v 3 /tmp/frame.jpg"
    )


if __name__ == "__main__":
    main()
