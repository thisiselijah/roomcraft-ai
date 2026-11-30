#!/usr/bin/env python3
"""Generate persistent demo inputs, point clouds, merged scene, and PNG preview."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import trimesh
from PIL import Image, ImageDraw
from plyfile import PlyData


PROJECT_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = PROJECT_DIR / "demo_output"
CONVERT = PROJECT_DIR / "convert_mesh_to_pointcloud.py"
MERGE = PROJECT_DIR / "merge_with_module_a.py"


def colored_box(
    extents: tuple[float, float, float],
    center: tuple[float, float, float],
    color: tuple[int, int, int, int],
) -> trimesh.Trimesh:
    mesh = trimesh.creation.box(extents=extents)
    mesh.apply_translation(center)
    mesh.visual.vertex_colors = color
    return mesh


def create_chair() -> trimesh.Trimesh:
    wood = (165, 93, 48, 255)
    cushion = (43, 112, 170, 255)
    parts = [
        colored_box((0.68, 0.68, 0.10), (0.0, 0.0, 0.52), cushion),
        colored_box((0.68, 0.10, 0.72), (0.0, 0.29, 0.91), cushion),
    ]
    for x in (-0.27, 0.27):
        for y in (-0.27, 0.27):
            parts.append(colored_box((0.09, 0.09, 0.52), (x, y, 0.26), wood))
    return trimesh.util.concatenate(parts)


def create_room() -> trimesh.Trimesh:
    floor = (198, 204, 210, 255)
    wall = (225, 229, 232, 255)
    return trimesh.util.concatenate(
        [
            colored_box((4.0, 4.0, 0.05), (0.0, 0.0, -0.025), floor),
            colored_box((4.0, 0.05, 2.8), (0.0, 1.975, 1.4), wall),
            colored_box((0.05, 4.0, 2.8), (-1.975, 0.0, 1.4), wall),
        ]
    )


def run(*arguments: str) -> None:
    subprocess.run([sys.executable, *arguments], check=True)


def render_preview(ply_path: Path, output_path: Path) -> None:
    vertex = PlyData.read(ply_path)["vertex"].data
    points = np.column_stack([vertex["x"], vertex["y"], vertex["z"]]).astype(float)
    colors = np.column_stack([vertex["red"], vertex["green"], vertex["blue"]])

    view = np.array([1.0, -1.0, 0.8])
    view /= np.linalg.norm(view)
    right = np.cross(np.array([0.0, 0.0, 1.0]), view)
    right /= np.linalg.norm(right)
    up = np.cross(view, right)
    screen = np.column_stack([points @ right, points @ up])
    depth = points @ view

    width, height, margin = 1200, 900, 60
    minimum, maximum = screen.min(axis=0), screen.max(axis=0)
    span = np.maximum(maximum - minimum, 1e-9)
    scale = min((width - 2 * margin) / span[0], (height - 2 * margin) / span[1])
    xy = (screen - minimum) * scale
    xy[:, 0] += (width - span[0] * scale) / 2
    xy[:, 1] += (height - span[1] * scale) / 2
    xy[:, 1] = height - xy[:, 1]

    image = Image.new("RGB", (width, height), (248, 249, 250))
    draw = ImageDraw.Draw(image)
    # Draw far points first so the furniture remains visible over the room.
    for index in np.argsort(depth):
        x, y = xy[index]
        color = tuple(int(value) for value in colors[index])
        draw.ellipse((x - 1.3, y - 1.3, x + 1.3, y + 1.3), fill=color)
    draw.text((20, 20), "Module A room + Module B furniture point cloud", fill=(30, 30, 30))
    image.save(output_path)


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    room_glb = OUTPUT_DIR / "module_a_demo_room.glb"
    chair_glb = OUTPUT_DIR / "module_b_demo_chair.glb"
    transform_json = OUTPUT_DIR / "chair_transform.json"
    room_ply = OUTPUT_DIR / "module_a_demo_room.ply"
    chair_ply = OUTPUT_DIR / "module_b_demo_chair.ply"
    scene_ply = OUTPUT_DIR / "complete_scene.ply"
    preview_png = OUTPUT_DIR / "complete_scene_preview.png"

    create_room().export(room_glb)
    create_chair().export(chair_glb)
    angle = np.deg2rad(25.0)
    transform = {
        "scale": 1.0,
        "rotation": [
            [float(np.cos(angle)), float(-np.sin(angle)), 0.0],
            [float(np.sin(angle)), float(np.cos(angle)), 0.0],
            [0.0, 0.0, 1.0],
        ],
        "translation": [0.45, 0.15, 0.0],
    }
    transform_json.write_text(json.dumps(transform, indent=2) + "\n", encoding="utf-8")

    run(str(CONVERT), str(room_glb), str(room_ply), "--points", "30000", "--object-id", "0")
    run(
        str(CONVERT), str(chair_glb), str(chair_ply),
        "--points", "20000", "--transform", str(transform_json), "--object-id", "1",
    )
    run(
        str(MERGE), "--room", str(room_ply), "--objects", str(chair_ply),
        "--output", str(scene_ply),
    )
    render_preview(scene_ply, preview_png)
    print(f"Demo output: {OUTPUT_DIR}")
    print(f"Preview: {preview_png}")


if __name__ == "__main__":
    main()
