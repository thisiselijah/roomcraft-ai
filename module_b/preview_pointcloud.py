#!/usr/bin/env python3
"""Render a coloured PLY point cloud to a headless PNG preview."""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from plyfile import PlyData


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Input coloured PLY point cloud")
    parser.add_argument("output", type=Path, nargs="?", help="Output PNG path")
    parser.add_argument("--width", type=int, default=1200)
    parser.add_argument("--height", type=int, default=900)
    parser.add_argument("--title", default="Module B point cloud preview")
    parser.add_argument(
        "--background-rgb", type=int, nargs=3, default=(248, 249, 250),
        metavar=("R", "G", "B"),
        help="Preview background RGB (default: 248 249 250)",
    )
    parser.add_argument(
        "--text-rgb", type=int, nargs=3, default=(30, 30, 30),
        metavar=("R", "G", "B"),
        help="Title text RGB (default: 30 30 30)",
    )
    parser.add_argument(
        "--up-axis", choices=("x", "y", "z"), default="z",
        help="Vertical axis used by the point cloud (SF3D uses y)",
    )
    return parser.parse_args()


def load_cloud(path: Path) -> tuple[np.ndarray, np.ndarray]:
    vertex = PlyData.read(path)["vertex"].data
    points = np.column_stack([vertex["x"], vertex["y"], vertex["z"]]).astype(float)
    names = set(vertex.dtype.names or ())
    if {"red", "green", "blue"}.issubset(names):
        colors = np.column_stack(
            [vertex["red"], vertex["green"], vertex["blue"]]
        ).astype(np.uint8)
    else:
        colors = np.full((len(points), 3), (60, 130, 210), dtype=np.uint8)
    if len(points) == 0 or not np.isfinite(points).all():
        raise ValueError("point cloud is empty or contains non-finite coordinates")
    return points, colors


def render(
    points: np.ndarray,
    colors: np.ndarray,
    output: Path,
    width: int,
    height: int,
    title: str,
    up_axis: str,
    background_rgb: tuple[int, int, int],
    text_rgb: tuple[int, int, int],
) -> None:
    axes = {
        "x": np.array([1.0, 0.0, 0.0]),
        "y": np.array([0.0, 1.0, 0.0]),
        "z": np.array([0.0, 0.0, 1.0]),
    }
    world_up = axes[up_axis]
    if up_axis == "y":
        view = np.array([1.0, 0.45, 1.0])
    elif up_axis == "x":
        view = np.array([0.45, 1.0, 1.0])
    else:
        view = np.array([1.0, -1.0, 0.75])
    view /= np.linalg.norm(view)
    right = np.cross(world_up, view)
    right /= np.linalg.norm(right)
    up = np.cross(view, right)
    screen = np.column_stack([points @ right, points @ up])
    depth = points @ view

    margin = 60
    minimum, maximum = screen.min(axis=0), screen.max(axis=0)
    span = np.maximum(maximum - minimum, 1e-9)
    scale = min((width - 2 * margin) / span[0], (height - 2 * margin) / span[1])
    xy = (screen - minimum) * scale
    xy[:, 0] += (width - span[0] * scale) / 2
    xy[:, 1] += (height - span[1] * scale) / 2
    xy[:, 1] = height - xy[:, 1]

    image = Image.new("RGB", (width, height), background_rgb)
    draw = ImageDraw.Draw(image)
    radius = max(1.0, min(width, height) / 700.0)
    for index in np.argsort(depth):
        x, y = xy[index]
        color = tuple(int(value) for value in colors[index])
        draw.ellipse(
            (x - radius, y - radius, x + radius, y + radius), fill=color
        )
    draw.text((20, 20), title, fill=text_rgb)
    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output)


def main() -> None:
    args = parse_args()
    if args.width < 128 or args.height < 128:
        raise SystemExit("width and height must both be at least 128 pixels")
    if any(value < 0 or value > 255 for value in (*args.background_rgb, *args.text_rgb)):
        raise SystemExit("RGB values must be between 0 and 255")
    output = args.output or args.input.with_name(f"{args.input.stem}_preview.png")
    points, colors = load_cloud(args.input)
    render(
        points,
        colors,
        output,
        args.width,
        args.height,
        args.title,
        args.up_axis,
        tuple(args.background_rgb),
        tuple(args.text_rgb),
    )
    print(f"Wrote preview for {len(points):,} points: {output.resolve()}")


if __name__ == "__main__":
    main()
