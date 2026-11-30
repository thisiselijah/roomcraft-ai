#!/usr/bin/env python3
"""Build a metric hard-surface wardrobe and sample it into movable PLY parts."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import trimesh

from convert_mesh_to_pointcloud import sample_scene, write_binary_ply


PROJECT_DIR = Path(__file__).resolve().parent


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--dimensions-m", type=float, nargs=3, required=True,
                        metavar=("WIDTH", "HEIGHT", "DEPTH"))
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--body-points", type=int, default=40_000)
    parser.add_argument("--door-points", type=int, default=25_000)
    return parser.parse_args()


def colored_box(extents: tuple[float, float, float], center: tuple[float, float, float],
                color: tuple[int, int, int, int]) -> trimesh.Trimesh:
    mesh = trimesh.creation.box(
        extents=extents,
        transform=trimesh.transformations.translation_matrix(center),
    )
    mesh.visual.vertex_colors = color
    return mesh


def colored_sphere(center: tuple[float, float, float], radius: float,
                   color: tuple[int, int, int, int]) -> trimesh.Trimesh:
    mesh = trimesh.creation.icosphere(subdivisions=2, radius=radius)
    mesh.apply_translation(center)
    mesh.visual.vertex_colors = color
    return mesh


def door_part(
    center_x: float,
    door_width: float,
    door_height: float,
    bottom_y: float,
    front_z: float,
    handle_x: float,
) -> list[trimesh.Trimesh]:
    ivory = (232, 230, 222, 255)
    trim = (214, 212, 203, 255)
    handle = (65, 65, 62, 255)
    thickness = 0.024
    meshes = [
        colored_box(
            (door_width, door_height, thickness),
            (center_x, bottom_y + door_height / 2, front_z),
            ivory,
        )
    ]

    # Two shallow rectangular frames echo the panel layout visible in the photo.
    frame_width = door_width * 0.72
    rail = 0.012
    protrusion = 0.006
    for panel_center_y, panel_height in (
        (bottom_y + door_height * 0.72, door_height * 0.34),
        (bottom_y + door_height * 0.30, door_height * 0.34),
    ):
        side_x = frame_width / 2
        meshes.extend(
            [
                colored_box((rail, panel_height, protrusion),
                            (center_x - side_x, panel_center_y, front_z + thickness / 2), trim),
                colored_box((rail, panel_height, protrusion),
                            (center_x + side_x, panel_center_y, front_z + thickness / 2), trim),
                colored_box((frame_width, rail, protrusion),
                            (center_x, panel_center_y - panel_height / 2, front_z + thickness / 2), trim),
                colored_box((frame_width, rail, protrusion),
                            (center_x, panel_center_y + panel_height / 2, front_z + thickness / 2), trim),
            ]
        )
    meshes.append(
        colored_sphere(
            (handle_x, bottom_y + door_height * 0.50, front_z + thickness),
            0.012,
            handle,
        )
    )
    return meshes


def export_part(
    meshes: list[trimesh.Trimesh], target: Path, name: str, object_id: int,
    point_count: int, seed: int, image: Path,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    target.mkdir(parents=True, exist_ok=True)
    glb = target / f"{name}.glb"
    ply = target / f"{name}.ply"
    trimesh.Scene(meshes).export(glb)
    points, normals, colors = sample_scene(meshes, point_count, seed)
    write_binary_ply(
        ply, points, normals, colors, object_id,
        "module_b_metric_local", "meter",
    )
    metadata = {
        "format_version": 1,
        "source_image": str(image.resolve()),
        "geometry_method": "hard_surface_parametric",
        "name": name,
        "object_id": object_id,
        "point_count": len(points),
        "coordinate_frame": "module_b_metric_local",
        "units": "meter",
        "aabb_min": points.min(axis=0).tolist(),
        "aabb_max": points.max(axis=0).tolist(),
        "hidden_surface_policy": "cabinet back and occluded faces are inferred",
    }
    ply.with_suffix(".ply.json").write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return points, normals, colors


def main() -> None:
    args = parse_args()
    width, height, depth = np.asarray(args.dimensions_m, dtype=float)
    if not args.image.is_file():
        raise SystemExit(f"input image does not exist: {args.image}")
    if min(width, height, depth) <= 0:
        raise SystemExit("all dimensions must be greater than zero")

    target = args.output_dir.resolve()
    objects_dir = target / "objects"
    side = min(0.028, width * 0.025)
    top = min(0.035, height * 0.025)
    bottom = min(0.055, height * 0.035)
    back = min(0.012, depth * 0.03)
    ivory = (236, 234, 226, 255)
    shadow = (205, 203, 195, 255)

    body = [
        colored_box((side, height, depth), (-width / 2 + side / 2, height / 2, 0), ivory),
        colored_box((side, height, depth), (width / 2 - side / 2, height / 2, 0), ivory),
        colored_box((width - 2 * side, top, depth), (0, height - top / 2, 0), ivory),
        colored_box((width - 2 * side, bottom, depth), (0, bottom / 2, 0), ivory),
        colored_box((width - 2 * side, height - top - bottom, back),
                    (0, bottom + (height - top - bottom) / 2, -depth / 2 + back / 2), ivory),
        colored_box((width - 2 * side, 0.065, 0.035),
                    (0, 0.075, depth / 2 - 0.0175), shadow),
    ]

    door_gap = 0.010
    outer_gap = 0.012
    door_width = (width - 2 * outer_gap - door_gap) / 2
    door_bottom = max(bottom + 0.025, 0.11)
    door_top = height - top - 0.025
    door_height = door_top - door_bottom
    offset = (door_width + door_gap) / 2
    # Product depth is treated as the complete outside depth, including doors
    # and handles, so the handle front remains on z=+depth/2.
    front_z = depth / 2 - 0.036
    left = door_part(-offset, door_width, door_height, door_bottom, front_z,
                     -offset - door_width * 0.43)
    right = door_part(offset, door_width, door_height, door_bottom, front_z,
                      offset + door_width * 0.43)

    specifications = [
        ("cabinet_body", "cabinet body", 1, body, args.body_points, 101),
        ("left_door", "left door", 2, left, args.door_points, 102),
        ("right_door", "right door", 3, right, args.door_points, 103),
    ]
    all_points: list[np.ndarray] = []
    all_normals: list[np.ndarray] = []
    all_colors: list[np.ndarray] = []
    all_ids: list[np.ndarray] = []
    manifest_objects = []
    for name, label, object_id, meshes, count, seed in specifications:
        object_dir = objects_dir / name
        points, normals, colors = export_part(
            meshes, object_dir, name, object_id, count, seed, args.image
        )
        all_points.append(points)
        all_normals.append(normals)
        all_colors.append(colors)
        all_ids.append(np.full(len(points), object_id, dtype=np.uint32))
        manifest_objects.append(
            {
                "name": name,
                "label": label,
                "object_id": object_id,
                "glb": str((object_dir / f"{name}.glb").resolve()),
                "ply": str((object_dir / f"{name}.ply").resolve()),
                "transform": np.eye(4).tolist(),
            }
        )

    points = np.concatenate(all_points)
    normals = np.concatenate(all_normals)
    colors = np.concatenate(all_colors)
    object_ids = np.concatenate(all_ids)
    complete_ply = target / "wardrobe_complete.ply"
    write_binary_ply(
        complete_ply, points, normals, colors, object_ids,
        "module_b_metric_local", "meter",
    )
    complete_metadata = {
        "format_version": 1,
        "source_image": str(args.image.resolve()),
        "geometry_method": "hard_surface_parametric",
        "real_dimensions_xyz_m": [width, height, depth],
        "point_count": len(points),
        "coordinate_frame": "module_b_metric_local",
        "units": "meter",
        "part_object_ids": {item[0]: item[2] for item in specifications},
        "aabb_min": points.min(axis=0).tolist(),
        "aabb_max": points.max(axis=0).tolist(),
        "warning": "Unseen surfaces and panel construction are inferred from a single image.",
    }
    complete_ply.with_suffix(".ply.json").write_text(
        json.dumps(complete_metadata, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    manifest = {
        "format_version": 2,
        "source_image": str(args.image.resolve()),
        "geometry_method": "hard_surface_parametric",
        "independently_movable": True,
        "coordinate_frame": "module_b_metric_local",
        "up_axis": "y",
        "units": "meter",
        "real_dimensions_xyz_m": [width, height, depth],
        "point_count": len(points),
        "complete_scene_ply": str(complete_ply.resolve()),
        "objects": manifest_objects,
    }
    (target / "scene_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    trimesh.Scene({
        "cabinet_body": trimesh.util.concatenate(body),
        "left_door": trimesh.util.concatenate(left),
        "right_door": trimesh.util.concatenate(right),
    }).export(target / "wardrobe_complete.glb")
    print(f"Wrote {len(points):,} points: {complete_ply}")
    print(f"Manifest: {target / 'scene_manifest.json'}")


if __name__ == "__main__":
    main()
