#!/usr/bin/env python3
"""Build a metric hard-surface three-tier trolley and sample a coloured PLY."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import trimesh

from convert_mesh_to_pointcloud import sample_scene, write_binary_ply


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--dimensions-m", type=float, nargs=3, required=True,
                        metavar=("WIDTH", "HEIGHT", "DEPTH"))
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--points", type=int, default=60_000)
    return parser.parse_args()


def colored_box(extents: tuple[float, float, float], center: tuple[float, float, float],
                color: tuple[int, int, int, int]) -> trimesh.Trimesh:
    mesh = trimesh.creation.box(
        extents=extents,
        transform=trimesh.transformations.translation_matrix(center),
    )
    mesh.visual.vertex_colors = color
    return mesh


def tray(width: float, depth: float, base_y: float) -> list[trimesh.Trimesh]:
    black = (30, 31, 32, 255)
    edge = (42, 43, 44, 255)
    floor_t = 0.012
    wall_t = 0.014
    wall_h = 0.055
    return [
        colored_box((width, floor_t, depth), (0, base_y - floor_t / 2, 0), black),
        colored_box((width, wall_h, wall_t),
                    (0, base_y + wall_h / 2, -depth / 2 + wall_t / 2), edge),
        colored_box((width, wall_h, wall_t),
                    (0, base_y + wall_h / 2, depth / 2 - wall_t / 2), edge),
        colored_box((wall_t, wall_h, depth - 2 * wall_t),
                    (-width / 2 + wall_t / 2, base_y + wall_h / 2, 0), edge),
        colored_box((wall_t, wall_h, depth - 2 * wall_t),
                    (width / 2 - wall_t / 2, base_y + wall_h / 2, 0), edge),
    ]


def wheel(center: tuple[float, float, float], radius: float, depth: float) -> trimesh.Trimesh:
    mesh = trimesh.creation.cylinder(radius=radius, height=depth, sections=32)
    mesh.apply_translation(center)
    mesh.visual.vertex_colors = (24, 25, 26, 255)
    return mesh


def main() -> None:
    args = parse_args()
    if not args.image.is_file():
        raise SystemExit(f"input image does not exist: {args.image}")
    width, height, depth = np.asarray(args.dimensions_m, dtype=float)
    if min(width, height, depth) <= 0 or args.points <= 0:
        raise SystemExit("dimensions and point count must be positive")

    wheel_radius = min(0.025, height * 0.04)
    wheel_depth = min(0.030, depth * 0.20)
    post_size = min(0.026, width * 0.05, depth * 0.16)
    x_post = width / 2 - post_size / 2
    z_post = depth / 2 - post_size / 2
    x_wheel = width / 2 - wheel_radius
    z_wheel = depth / 2 - wheel_depth / 2
    bottom_y = max(0.10, wheel_radius * 2 + 0.04)
    top_y = height - 0.055
    middle_y = (bottom_y + top_y) / 2
    black = (31, 32, 33, 255)

    meshes: list[trimesh.Trimesh] = []
    for level in (bottom_y, middle_y, top_y):
        meshes.extend(tray(width, depth, level))

    post_bottom = wheel_radius * 2
    post_top = height
    post_height = post_top - post_bottom
    for x_index, x in enumerate((-x_post, x_post)):
        for z_index, z in enumerate((-z_post, z_post)):
            meshes.append(
                colored_box(
                    (post_size, post_height, post_size),
                    (x, post_bottom + post_height / 2, z),
                    black,
                )
            )
            wheel_x = (-x_wheel, x_wheel)[x_index]
            wheel_z = (-z_wheel, z_wheel)[z_index]
            meshes.append(wheel((wheel_x, wheel_radius, wheel_z), wheel_radius, wheel_depth))

    target = args.output_dir.resolve()
    target.mkdir(parents=True, exist_ok=True)
    glb = target / "shelf_complete.glb"
    ply = target / "shelf_complete.ply"
    trimesh.Scene(meshes).export(glb)
    points, normals, colors = sample_scene(meshes, args.points, 301)
    write_binary_ply(
        ply, points, normals, colors, 1,
        "module_b_metric_local", "meter",
    )
    metadata = {
        "format_version": 1,
        "source_image": str(args.image.resolve()),
        "product": "IKEA VESKEN trolley",
        "geometry_method": "hard_surface_parametric",
        "real_dimensions_xyz_m": [width, height, depth],
        "point_count": len(points),
        "object_id": 1,
        "coordinate_frame": "module_b_metric_local",
        "units": "meter",
        "aabb_min": points.min(axis=0).tolist(),
        "aabb_max": points.max(axis=0).tolist(),
        "parts": "three trays, four posts, four castor wheels",
        "warning": "Fine ribs, drain holes, and hidden joints are simplified.",
    }
    ply.with_suffix(".ply.json").write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    manifest = {
        "format_version": 2,
        "source_image": str(args.image.resolve()),
        "geometry_method": "hard_surface_parametric",
        "coordinate_frame": "module_b_metric_local",
        "up_axis": "y",
        "units": "meter",
        "point_count": len(points),
        "objects": [{
            "name": "vesken_trolley",
            "label": "three-tier trolley",
            "object_id": 1,
            "glb": str(glb.resolve()),
            "ply": str(ply.resolve()),
            "transform": np.eye(4).tolist(),
        }],
    }
    (target / "scene_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"Wrote {len(points):,} points: {ply}")
    print(f"Manifest: {target / 'scene_manifest.json'}")


if __name__ == "__main__":
    main()
