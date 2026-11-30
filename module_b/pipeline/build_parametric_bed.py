#!/usr/bin/env python3
"""Build a metric hard-surface storage bed and sample movable PLY parts."""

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
    parser.add_argument("--frame-dimensions-m", type=float, nargs=3, required=True,
                        metavar=("WIDTH", "HEIGHT", "LENGTH"))
    parser.add_argument("--mattress-dimensions-m", type=float, nargs=3, required=True,
                        metavar=("WIDTH", "THICKNESS", "LENGTH"))
    parser.add_argument("--drawer-open-m", type=float, default=0.35)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--frame-points", type=int, default=40_000)
    parser.add_argument("--mattress-points", type=int, default=30_000)
    parser.add_argument("--drawer-points", type=int, default=18_000)
    return parser.parse_args()


def box(extents: tuple[float, float, float], center: tuple[float, float, float],
        color: tuple[int, int, int, int]) -> trimesh.Trimesh:
    mesh = trimesh.creation.box(
        extents=extents,
        transform=trimesh.transformations.translation_matrix(center),
    )
    mesh.visual.vertex_colors = color
    return mesh


def storage_drawer(
    frame_width: float,
    center_z: float,
    opening: float,
    drawer_width: float,
    drawer_height: float,
    drawer_length: float,
) -> list[trimesh.Trimesh]:
    white = (234, 234, 230, 255)
    inner = (210, 210, 205, 255)
    panel = 0.018
    closed_center_x = frame_width / 2 - drawer_width / 2
    center_x = closed_center_x + opening
    bottom_y = 0.075
    center_y = bottom_y + drawer_height / 2
    front_x = center_x + drawer_width / 2
    return [
        box((panel, drawer_height + 0.025, drawer_length + 0.025),
            (front_x - panel / 2, center_y, center_z), white),
        box((panel, drawer_height, drawer_length),
            (center_x - drawer_width / 2 + panel / 2, center_y, center_z), white),
        box((drawer_width, drawer_height, panel),
            (center_x, center_y, center_z - drawer_length / 2 + panel / 2), white),
        box((drawer_width, drawer_height, panel),
            (center_x, center_y, center_z + drawer_length / 2 - panel / 2), white),
        box((drawer_width, panel, drawer_length),
            (center_x, bottom_y + panel / 2, center_z), inner),
    ]


def export_part(
    meshes: list[trimesh.Trimesh], directory: Path, name: str, label: str,
    object_id: int, count: int, seed: int, image: Path, assumptions: dict,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    directory.mkdir(parents=True, exist_ok=True)
    glb = directory / f"{name}.glb"
    ply = directory / f"{name}.ply"
    trimesh.Scene(meshes).export(glb)
    points, normals, colors = sample_scene(meshes, count, seed)
    write_binary_ply(
        ply, points, normals, colors, object_id,
        "module_b_metric_local", "meter",
    )
    metadata = {
        "format_version": 1,
        "source_image": str(image.resolve()),
        "geometry_method": "hard_surface_parametric",
        "name": name,
        "label": label,
        "object_id": object_id,
        "point_count": len(points),
        "coordinate_frame": "module_b_metric_local",
        "units": "meter",
        "aabb_min": points.min(axis=0).tolist(),
        "aabb_max": points.max(axis=0).tolist(),
        "test_assumptions": assumptions,
        "warning": "Occluded faces and drawer construction are inferred from one image.",
    }
    ply.with_suffix(".ply.json").write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return points, normals, colors


def main() -> None:
    args = parse_args()
    if not args.image.is_file():
        raise SystemExit(f"input image does not exist: {args.image}")
    frame_width, frame_height, frame_length = np.asarray(
        args.frame_dimensions_m, dtype=float
    )
    mattress_width, mattress_thickness, mattress_length = np.asarray(
        args.mattress_dimensions_m, dtype=float
    )
    values = [frame_width, frame_height, frame_length,
              mattress_width, mattress_thickness, mattress_length]
    if min(values) <= 0 or args.drawer_open_m < 0:
        raise SystemExit("dimensions must be positive and drawer opening non-negative")
    if mattress_width >= frame_width or mattress_length >= frame_length:
        raise SystemExit("mattress must be smaller than the frame width and length")

    target = args.output_dir.resolve()
    objects_dir = target / "objects"
    white = (237, 237, 234, 255)
    edge = (215, 215, 211, 255)
    mattress_color = (246, 245, 240, 255)
    side_t = 0.045
    end_t = 0.045
    rail_bottom = 0.085
    rail_top = min(0.36, frame_height * 0.55)
    rail_height = rail_top - rail_bottom

    frame = [
        box((side_t, rail_height, frame_length - 2 * end_t),
            (-frame_width / 2 + side_t / 2, rail_bottom + rail_height / 2, 0), white),
        box((side_t, rail_height, frame_length - 2 * end_t),
            (frame_width / 2 - side_t / 2, rail_bottom + rail_height / 2, 0), white),
        box((frame_width, frame_height, end_t),
            (0, frame_height / 2, -frame_length / 2 + end_t / 2), white),
        box((frame_width, rail_top, end_t),
            (0, rail_top / 2, frame_length / 2 - end_t / 2), white),
        box((frame_width - 2 * side_t, 0.025, frame_length - 2 * end_t),
            (0, rail_top - 0.015, 0), edge),
    ]
    mattress_bottom = rail_top - 0.005
    mattress = [
        box(
            (mattress_width, mattress_thickness, mattress_length),
            (0, mattress_bottom + mattress_thickness / 2, 0),
            mattress_color,
        )
    ]

    drawer_width = min(0.58, frame_width * 0.38)
    drawer_height = min(0.20, rail_height * 0.75)
    drawer_length = min(0.82, frame_length * 0.40)
    drawer_z = frame_length * 0.24
    drawer_closed = storage_drawer(
        frame_width, -drawer_z, 0.0,
        drawer_width, drawer_height, drawer_length,
    )
    drawer_open = storage_drawer(
        frame_width, drawer_z, args.drawer_open_m,
        drawer_width, drawer_height, drawer_length,
    )

    assumptions = {
        "frame_dimensions_xyz_m": [frame_width, frame_height, frame_length],
        "mattress_dimensions_xyz_m": [
            mattress_width, mattress_thickness, mattress_length
        ],
        "drawer_open_m": args.drawer_open_m,
        "dimension_status": "test assumption; exact product was not uniquely identified",
    }
    specifications = [
        ("bed_frame", "bed frame", 1, frame, args.frame_points, 201),
        ("mattress", "mattress", 2, mattress, args.mattress_points, 202),
        ("drawer_closed", "right drawer closed", 3,
         drawer_closed, args.drawer_points, 203),
        ("drawer_open", "right drawer open", 4,
         drawer_open, args.drawer_points, 204),
    ]
    point_sets: list[np.ndarray] = []
    normal_sets: list[np.ndarray] = []
    color_sets: list[np.ndarray] = []
    id_sets: list[np.ndarray] = []
    manifest_objects = []
    for name, label, object_id, meshes, count, seed in specifications:
        directory = objects_dir / name
        points, normals, colors = export_part(
            meshes, directory, name, label, object_id, count, seed,
            args.image, assumptions,
        )
        point_sets.append(points)
        normal_sets.append(normals)
        color_sets.append(colors)
        id_sets.append(np.full(len(points), object_id, dtype=np.uint32))
        manifest_objects.append(
            {
                "name": name,
                "label": label,
                "object_id": object_id,
                "glb": str((directory / f"{name}.glb").resolve()),
                "ply": str((directory / f"{name}.ply").resolve()),
                "transform": np.eye(4).tolist(),
            }
        )

    points = np.concatenate(point_sets)
    normals = np.concatenate(normal_sets)
    colors = np.concatenate(color_sets)
    object_ids = np.concatenate(id_sets)
    complete_ply = target / "bed_complete.ply"
    write_binary_ply(
        complete_ply, points, normals, colors, object_ids,
        "module_b_metric_local", "meter",
    )
    complete_metadata = {
        "format_version": 1,
        "source_image": str(args.image.resolve()),
        "geometry_method": "hard_surface_parametric",
        "point_count": len(points),
        "coordinate_frame": "module_b_metric_local",
        "units": "meter",
        "test_assumptions": assumptions,
        "part_object_ids": {item[0]: item[2] for item in specifications},
        "aabb_min": points.min(axis=0).tolist(),
        "aabb_max": points.max(axis=0).tolist(),
        "warning": "Frame dimensions and hidden construction are test assumptions.",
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
        "point_count": len(points),
        "test_assumptions": assumptions,
        "complete_scene_ply": str(complete_ply.resolve()),
        "objects": manifest_objects,
    }
    (target / "scene_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    trimesh.Scene({
        "bed_frame": trimesh.util.concatenate(frame),
        "mattress": trimesh.util.concatenate(mattress),
        "drawer_closed": trimesh.util.concatenate(drawer_closed),
        "drawer_open": trimesh.util.concatenate(drawer_open),
    }).export(target / "bed_complete.glb")
    print(f"Wrote {len(points):,} points: {complete_ply}")
    print(f"Manifest: {target / 'scene_manifest.json'}")


if __name__ == "__main__":
    main()
