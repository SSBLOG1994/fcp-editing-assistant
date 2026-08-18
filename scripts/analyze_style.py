#!/usr/bin/env python3
"""完成済みFCPXMLから編集のクセを統計的に抽出する。

自己申告では出てこない無意識の手癖(カット尺の癖、テロップの表示時間、
使うトランジション、音量の下げ幅など)を数値として取り出すのが目的。

使い方:
    python3 scripts/analyze_style.py 過去作1.fcpxml 過去作2.fcpxml ...
    python3 scripts/analyze_style.py projects/*.fcpxml -o docs/style-metrics.md
"""

import argparse
import json
import math
import statistics as st
import xml.etree.ElementTree as ET
from collections import Counter
from fractions import Fraction
from pathlib import Path


def parse_time(value: str | None) -> float | None:
    """FCPXMLの時間表記を秒に変換する。'1001/30000s' や '5s' の形式"""
    if not value or not value.endswith("s"):
        return None
    body = value[:-1]
    try:
        return float(Fraction(body)) if "/" in body else float(body)
    except (ValueError, ZeroDivisionError):
        return None


def summarize(values: list[float], unit: str = "秒") -> str:
    """分布を要約する。中央値を主役にする(平均は外れ値に引きずられるため)"""
    if not values:
        return "データなし"
    vs = sorted(values)
    q1 = vs[len(vs) // 4]
    q3 = vs[len(vs) * 3 // 4]
    return (
        f"中央値 {st.median(vs):.2f}{unit} / "
        f"平均 {st.mean(vs):.2f}{unit} / "
        f"中央50%域 {q1:.2f}〜{q3:.2f}{unit} / "
        f"最短 {min(vs):.2f} 最長 {max(vs):.2f}{unit} / "
        f"n={len(vs)}"
    )


def collect_capcut(
    d: dict,
    clip_durations: list, audio_durations: list, title_durations: list,
    fonts: Counter, font_sizes: Counter, font_colors: Counter,
    stroke_widths: Counter, volume_adjustments: list, title_texts: list,
) -> None:
    """CapCutのdraft_info.jsonから、FCPXMLと同じ指標を取り出す。

    CapCutは時間をマイクロ秒、音量を倍率(1.0=変更なし)で持つので、
    FCPXML側(秒・dB)に合わせて変換してから同じ器に入れる。
    """

    for track in d.get("tracks", []):
        ttype = track.get("type")
        for seg in track.get("segments", []):
            dur = seg.get("target_timerange", {}).get("duration", 0) / 1e6
            if not dur:
                continue
            if ttype == "video":
                clip_durations.append(dur)
            elif ttype == "audio":
                audio_durations.append(dur)
            elif ttype == "text":
                title_durations.append(dur)

            vol = seg.get("volume")
            if vol is not None and vol > 0 and abs(vol - 1.0) > 1e-6:
                volume_adjustments.append(20 * math.log10(vol))

    for t in d.get("materials", {}).get("texts", []):
        if t.get("text_color"):
            font_colors[t["text_color"]] += 1
        if t.get("border_width") is not None:
            stroke_widths[f"{t['border_width']:.2f}"] += 1
        if t.get("font_size") is not None:
            font_sizes[f"{t['font_size']:.1f}"] += 1
        # フォント名はcontent(JSON文字列)の中のfont.pathに入っている
        raw = t.get("content")
        if raw:
            try:
                styles = json.loads(raw).get("styles", [])
            except (json.JSONDecodeError, AttributeError):
                styles = []
            for s in styles:
                path_ = (s.get("font") or {}).get("path")
                if path_:
                    fonts[Path(path_).stem] += 1
        if t.get("base_content"):
            title_texts.append(t["base_content"])


def analyze(paths: list[Path]) -> dict:
    clip_durations: list[float] = []
    audio_durations: list[float] = []
    title_durations: list[float] = []
    gaps: list[float] = []
    fonts: Counter = Counter()
    font_sizes: Counter = Counter()
    font_colors: Counter = Counter()
    stroke_widths: Counter = Counter()
    positions: Counter = Counter()
    transitions: Counter = Counter()
    effects: Counter = Counter()
    roles: Counter = Counter()
    lanes: Counter = Counter()
    volume_adjustments: list[float] = []
    title_texts: list[str] = []
    projects = 0
    total_duration = 0.0

    # クリップとして数える要素。FCPXMLは種類ごとにタグが分かれている
    CLIP_TAGS = {"asset-clip", "clip", "ref-clip", "sync-clip", "mc-clip", "video", "audio"}

    for path in paths:
        # CapCutのプロジェクト(draft_info.json)はFCPXMLと同じ情報を持つので同じ指標に流す
        if path.suffix == ".json":
            try:
                d = json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as e:
                print(f"⚠️  {path.name}: JSONパース失敗 ({e})")
                continue
            projects += 1
            collect_capcut(
                d,
                clip_durations, audio_durations, title_durations,
                fonts, font_sizes, font_colors, stroke_widths,
                volume_adjustments, title_texts,
            )
            total_duration += d.get("duration", 0) / 1e6
            continue

        try:
            root = ET.parse(path).getroot()
        except ET.ParseError as e:
            print(f"⚠️  {path.name}: パース失敗 ({e})")
            continue
        projects += 1

        for seq in root.iter("sequence"):
            d = parse_time(seq.get("duration"))
            if d:
                total_duration += d

        for el in root.iter():
            tag = el.tag
            dur = parse_time(el.get("duration"))

            if tag in CLIP_TAGS and dur:
                lane = el.get("lane")
                if lane:
                    lanes[lane] += 1
                # 負のレーンは音声(BGM等)。長尺なのでカットのリズム分析から除外する
                if lane and lane.startswith("-"):
                    audio_durations.append(dur)
                else:
                    clip_durations.append(dur)
                if el.get("role"):
                    roles[el.get("role")] += 1

            elif tag == "title":
                if dur:
                    title_durations.append(dur)
                if el.get("role"):
                    roles[el.get("role")] += 1
                # 本文テキストを集める(言い回しの癖を見るため)
                for ts in el.iter("text-style"):
                    if ts.text and ts.text.strip():
                        title_texts.append(ts.text.strip())
                # Position パラメータ
                for p in el.findall("param"):
                    if p.get("name") == "Position" and p.get("value"):
                        positions[p.get("value")] += 1

            elif tag == "gap" and dur:
                gaps.append(dur)

            elif tag == "transition":
                name = el.get("name") or "(無名)"
                transitions[name] += 1
                if dur:
                    transitions[f"{name} [{dur:.2f}秒]"] += 0  # 尺は別集計せず名前に含めない

            elif tag == "effect":
                effects[el.get("name") or "(無名)"] += 1

            elif tag == "text-style":
                if el.get("font"):
                    fonts[el.get("font")] += 1
                if el.get("fontSize"):
                    font_sizes[el.get("fontSize")] += 1
                if el.get("fontColor"):
                    font_colors[el.get("fontColor")] += 1
                if el.get("strokeWidth"):
                    stroke_widths[el.get("strokeWidth")] += 1

            elif tag == "adjust-volume":
                amount = el.get("amount", "")
                if amount.endswith("dB"):
                    try:
                        volume_adjustments.append(float(amount[:-2]))
                    except ValueError:
                        pass

    return {
        "projects": projects,
        "total_duration": total_duration,
        "clip_durations": clip_durations,
        "audio_durations": audio_durations,
        "title_durations": title_durations,
        "gaps": gaps,
        "fonts": fonts,
        "font_sizes": font_sizes,
        "font_colors": font_colors,
        "stroke_widths": stroke_widths,
        "positions": positions,
        "transitions": transitions,
        "effects": effects,
        "roles": roles,
        "lanes": lanes,
        "volume_adjustments": volume_adjustments,
        "title_texts": title_texts,
    }


def top_lines(counter: Counter, n: int = 8, indent: str = "- ") -> str:
    if not counter:
        return f"{indent}データなし"
    total = sum(counter.values())
    lines = []
    for key, count in counter.most_common(n):
        pct = count / total * 100
        lines.append(f"{indent}`{key}` — {count}回 ({pct:.0f}%)")
    return "\n".join(lines)


def render(data: dict) -> str:
    cd = data["clip_durations"]
    td = data["title_durations"]
    out = [
        "# 編集スタイル分析",
        "",
        f"対象プロジェクト数: {data['projects']} / "
        f"総尺: {data['total_duration'] / 60:.1f}分",
        "",
        "## カットのリズム",
        "",
        f"映像クリップ尺: {summarize(cd)}",
        "",
        f"音声クリップ尺: {summarize(data['audio_durations'])}",
        "",
    ]

    if cd:
        short = sum(1 for d in cd if d < 2)
        mid = sum(1 for d in cd if 2 <= d < 5)
        long = sum(1 for d in cd if d >= 5)
        n = len(cd)
        out += [
            f"- 2秒未満の短いカット: {short}本 ({short / n * 100:.0f}%)",
            f"- 2〜5秒: {mid}本 ({mid / n * 100:.0f}%)",
            f"- 5秒以上: {long}本 ({long / n * 100:.0f}%)",
            "",
            "→ テンポの速さの指標。短カット比率が高いほどリズム重視の編集。",
            "",
        ]

    out += [
        "## テロップ",
        "",
        f"表示時間: {summarize(td)}",
        "",
        "### フォント",
        top_lines(data["fonts"]),
        "",
        "### サイズ",
        top_lines(data["font_sizes"]),
        "",
        "### 色 (RGBA)",
        top_lines(data["font_colors"]),
        "",
        "### 縁取り幅",
        top_lines(data["stroke_widths"]),
        "",
        "### 表示位置",
        top_lines(data["positions"]),
        "",
    ]

    if td and data["title_texts"]:
        lengths = [len(t) for t in data["title_texts"]]
        out += [
            f"文字数: 中央値 {st.median(lengths):.0f}字 / "
            f"最長 {max(lengths)}字 (n={len(lengths)})",
            "",
        ]
        # 1秒あたり何文字表示しているか = 読ませる速度の癖
        if len(td) == len(lengths):
            rates = [c / d for c, d in zip(lengths, td) if d > 0]
            if rates:
                out += [f"表示速度: 中央値 {st.median(rates):.1f} 文字/秒", ""]

    out += [
        "## トランジション",
        "",
        top_lines(data["transitions"], n=10),
        "",
        "## 使用エフェクト",
        "",
        top_lines(data["effects"], n=10),
        "",
        "## ロール構成",
        "",
        top_lines(data["roles"], n=10),
        "",
        "## レーン使用",
        "",
        top_lines(data["lanes"]),
        "",
    ]

    va = data["volume_adjustments"]
    if va:
        out += [
            "## 音量調整",
            "",
            f"調整幅: {summarize(va, 'dB')}",
            f"- 下げた回数: {sum(1 for v in va if v < 0)}",
            f"- 上げた回数: {sum(1 for v in va if v > 0)}",
            "",
        ]

    g = data["gaps"]
    if g:
        out += ["## 間(ギャップ)", "", f"ギャップ尺: {summarize(g)}", ""]

    out += [
        "---",
        "",
        "この数値をもとに `.claude/skills/` のスタイルガイドを更新すること。",
        "数値そのものより「なぜその値になるのか」の解釈を書き添えると再現性が上がる。",
    ]
    return "\n".join(out)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("inputs", nargs="+", type=Path, help="完成済みFCPXML")
    p.add_argument("-o", "--output", type=Path, help="出力先(省略時は標準出力)")
    args = p.parse_args()

    paths = [f for f in args.inputs if f.exists()]
    if not paths:
        raise SystemExit("FCPXMLが見つかりません")

    report = render(analyze(paths))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report, encoding="utf-8")
        print(f"{args.output} に書き出しました")
    else:
        print(report)


if __name__ == "__main__":
    main()
