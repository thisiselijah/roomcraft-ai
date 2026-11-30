#!/usr/bin/env python3
"""Clean a generated transparent product image for SF3D input."""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
from PIL import Image


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--alpha-floor", type=int, default=32)
    parser.add_argument("--margin", type=float, default=0.08)
    args = parser.parse_args()

    rgba = np.asarray(Image.open(args.input).convert("RGBA")).copy()
    alpha = rgba[..., 3].astype(np.float32)
    floor = float(args.alpha_floor)
    alpha = np.where(
        alpha < floor,
        0,
        np.clip((alpha - floor) * 255.0 / max(254.0 - floor, 1.0), 0, 255),
    ).astype(np.uint8)
    rgba[..., 3] = alpha
    rgba[alpha == 0, :3] = 255

    ys, xs = np.nonzero(alpha)
    if len(xs) == 0:
        raise SystemExit("no foreground remains after alpha cleanup")
    width = int(xs.max() - xs.min() + 1)
    height = int(ys.max() - ys.min() + 1)
    padding = max(int(max(width, height) * args.margin), 8)
    left = max(int(xs.min()) - padding, 0)
    top = max(int(ys.min()) - padding, 0)
    right = min(int(xs.max()) + padding + 1, rgba.shape[1])
    bottom = min(int(ys.max()) + padding + 1, rgba.shape[0])
    crop = Image.fromarray(rgba, mode="RGBA").crop((left, top, right, bottom))

    side = max(crop.size)
    canvas = Image.new("RGBA", (side, side), (255, 255, 255, 0))
    canvas.alpha_composite(crop, ((side - crop.width) // 2, (side - crop.height) // 2))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(args.output)
    print(f"Prepared {args.input} -> {args.output} ({side}x{side})")


if __name__ == "__main__":
    main()
