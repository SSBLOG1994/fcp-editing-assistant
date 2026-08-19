#!/usr/bin/env python3
"""映像を確認するためのフレーム抽出。

音声だけではカット点は決められないので、判断が必要な箇所のフレームを抜いて
実際に見るためのツール。抜いたJPGは Read ツールで読める。

長尺の全フレームは見られないので、必要な箇所に絞って使うこと。

使い方:
    # カット候補点の前後を確認する(最も使う)
    python3 scripts/extract_frames.py 素材.mov --at 12.5,45.0 --context 1.0

    # 画面が切り替わった点を機械的に拾う(画面収録に有効)
    python3 scripts/extract_frames.py 素材.mov --scenes

    # 一定間隔で全体を俯瞰する
    python3 scripts/extract_frames.py 素材.mov --every 30
"""

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path


def require_ffmpeg() -> None:
    if not shutil.which("ffmpeg"):
        sys.exit("ffmpeg が必要です:  brew install ffmpeg")


def duration_of(video: Path) -> float:
    if not shutil.which("ffprobe"):
        return 0.0
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(video)],
        capture_output=True, text=True,
    )
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def grab(video: Path, t: float, outdir: Path) -> Path | None:
    """指定秒のフレームを1枚抜く。-ss を -i の前に置くと高速"""
    out = outdir / f"t{t:08.2f}.jpg"
    r = subprocess.run(
        ["ffmpeg", "-nostdin", "-ss", f"{t:.3f}", "-i", str(video),
         "-frames:v", "1", "-q:v", "3", "-y", str(out)],
        capture_output=True, text=True,
    )
    return out if out.exists() and out.stat().st_size > 0 else None


def detect_scenes(video: Path, threshold: float) -> list[float]:
    """画が切り替わった時刻を拾う。画面収録では画面遷移の検出に相当する"""
    r = subprocess.run(
        ["ffmpeg", "-nostdin", "-i", str(video),
         "-filter:v", f"select='gt(scene,{threshold})',showinfo",
         "-f", "null", "-"],
        capture_output=True, text=True,
    )
    times = [float(m) for m in re.findall(r"pts_time:([\d.]+)", r.stderr)]
    return sorted(set(times))


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("video", type=Path)
    p.add_argument("--at", help="秒をカンマ区切りで指定 (例: 12.5,45.0)")
    p.add_argument(
        "--context", type=float, default=0.0,
        help="--at の前後も抜く秒数。カット点の妥当性確認に使う",
    )
    p.add_argument("--scenes", action="store_true", help="画面の切り替わりを検出する")
    p.add_argument(
        "--threshold", type=float, default=0.3,
        help="シーン検出の閾値。低いほど敏感(既定0.3)",
    )
    p.add_argument("--every", type=float, help="この秒間隔で全体から抜く")
    p.add_argument("-o", "--outdir", type=Path, default=Path("/tmp/frames"))
    p.add_argument("--max", type=int, default=40, help="抜く枚数の上限(既定40)")
    args = p.parse_args()

    require_ffmpeg()
    if not args.video.exists():
        sys.exit(f"見つかりません: {args.video}")

    times: list[float] = []
    if args.at:
        for chunk in args.at.split(","):
            chunk = chunk.strip()
            if not chunk:
                continue
            t = float(chunk)
            if args.context > 0:
                times += [t - args.context, t, t + args.context]
            else:
                times.append(t)
    if args.scenes:
        found = detect_scenes(args.video, args.threshold)
        print(f"シーン検出: {len(found)}箇所")
        times += found
    if args.every:
        total = duration_of(args.video)
        if not total:
            sys.exit("尺を取得できませんでした。--every は使えません")
        t = 0.0
        while t < total:
            times.append(t)
            t += args.every

    if not times:
        if args.scenes:
            sys.exit(
                "シーンの切り替わりが見つかりませんでした。"
                f"閾値を下げて感度を上げられます(現在 {args.threshold}): --threshold 0.1"
            )
        sys.exit("--at / --scenes / --every のいずれかを指定してください")

    times = sorted({round(t, 2) for t in times if t >= 0})
    if len(times) > args.max:
        print(
            f"⚠️  {len(times)}箇所ありますが上限{args.max}枚に絞ります。"
            f"全部見たい場合は --max を上げてください"
        )
        step = len(times) / args.max
        times = [times[int(i * step)] for i in range(args.max)]

    args.outdir.mkdir(parents=True, exist_ok=True)
    written = [g for t in times if (g := grab(args.video, t, args.outdir))]

    print(f"\n{len(written)}枚を {args.outdir} に書き出しました")
    for f in written:
        print(f"  {f}")
    print("\nRead ツールでこれらのJPGを読んで、映像を確認すること。")


if __name__ == "__main__":
    main()
