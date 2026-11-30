#!/usr/bin/env python3
"""Build an independently movable, metric scene from table/chair prototypes."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
from plyfile import PlyData, PlyElement

from convert_mesh_to_pointcloud import scene_meshes


PROJECT_DIR = Path(__file__).resolve().parent
CONVERTER = PROJECT_DIR / "convert_mesh_to_pointcloud.py"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--table-glb", type=Path, required=True)
    parser.add_argument("--chair-glb", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument(
        "--table-size", type=float, nargs=3, default=(1.40, 0.74, 0.78),
        metavar=("X", "Y", "Z"), help="Real table size in metres",
    )
    parser.add_argument(
        "--chair-size", type=float, nargs=3, default=(0.46, 0.80, 0.51),
        metavar=("X", "Y", "Z"), help="Real chair size in metres",
    )
    parser.add_argument("--points", type=int, default=50_000)
    return parser.parse_args()


def mesh_bounds(path: Path) -> tuple[np.ndarray, np.ndarray]:
    meshes = scene_meshes(path)
    minimum = np.min([mesh.bounds[0] for mesh in meshes], axis=0)
    maximum = np.max([mesh.bounds[1] for mesh in meshes], axis=0)
    return minimum, maximum


def metric_transform(
    minimum: np.ndarray,
    maximum: np.ndarray,
    target_size: tuple[float, float, float],
    position_xz: tuple[float, float],
    yaw: float,
) -> tuple[np.ndarray, np.ndarray]:
    extents = maximum - minimum
    scale = np.asarray(target_size, dtype=float) / extents
    cosine, sine = np.cos(yaw), np.sin(yaw)
    rotation = np.array(
        [[cosine, 0.0, sine], [0.0, 1.0, 0.0], [-sine, 0.0, cosine]]
    )
    matrix = np.eye(4)
    matrix[:3, :3] = rotation @ np.diag(scale)
    matrix[:3, 3] = [position_xz[0], -minimum[1] * scale[1], position_xz[1]]
    return matrix, scale


def convert(
    glb: Path,
    ply: Path,
    transform_path: Path,
    matrix: np.ndarray,
    object_id: int,
    points: int,
) -> None:
    transform_path.write_text(
        json.dumps({"matrix": matrix.tolist()}, indent=2) + "\n", encoding="utf-8"
    )
    subprocess.run(
        [
            sys.executable, str(CONVERTER), str(glb), str(ply),
            "--points", str(points),
            "--object-id", str(object_id),
            "--transform", str(transform_path),
            "--frame", "module_b_metric_scene",
            "--units", "meter",
        ],
        check=True,
    )


def merge_clouds(paths: list[Path], output: Path) -> int:
    arrays = [PlyData.read(path)["vertex"].data for path in paths]
    merged = np.concatenate(arrays)
    output.parent.mkdir(parents=True, exist_ok=True)
    PlyData([PlyElement.describe(merged, "vertex")], text=False).write(output)
    return len(merged)


def main() -> None:
    args = parse_args()
    output_dir = args.output_dir.resolve()
    objects_dir = output_dir / "objects"
    objects_dir.mkdir(parents=True, exist_ok=True)

    table_min, table_max = mesh_bounds(args.table_glb)
    chair_min, chair_max = mesh_bounds(args.chair_glb)
    placements = [
        ("table_01", "table", 1, args.table_glb, table_min, table_max, args.table_size, (0.0, 0.0), 0.0),
        ("chair_01", "chair", 2, args.chair_glb, chair_min, chair_max, args.chair_size, (-1.05, 0.0), -np.pi / 2),
        ("chair_02", "chair", 3, args.chair_glb, chair_min, chair_max, args.chair_size, (1.05, 0.0), np.pi / 2),
        ("chair_03", "chair", 4, args.chair_glb, chair_min, chair_max, args.chair_size, (0.0, -0.85), 0.0),
        ("chair_04", "chair", 5, args.chair_glb, chair_min, chair_max, args.chair_size, (0.0, 0.85), np.pi),
    ]

    objects: list[dict[str, object]] = []
    ply_paths: list[Path] = []
    for name, label, object_id, source, minimum, maximum, size, position, yaw in placements:
        target = objects_dir / name
        target.mkdir(parents=True, exist_ok=True)
        glb = target / f"{name}.glb"
        ply = target / f"{name}.ply"
        transform = target / f"{name}_transform.json"
        shutil.copy2(source, glb)
        matrix, scale = metric_transform(minimum, maximum, size, position, yaw)
        convert(glb, ply, transform, matrix, object_id, args.points)
        objects.append(
            {
                "name": name,
                "label": label,
                "object_id": object_id,
                "glb": str(glb),
                "ply": str(ply),
                "transform_file": str(transform),
                "transform": matrix.tolist(),
                "scale_xyz_normalized_to_meter": scale.tolist(),
                "real_dimensions_xyz_m": list(size),
            }
        )
        ply_paths.append(ply)

    scene_ply = output_dir / "complete_metric_scene.ply"
    point_count = merge_clouds(ply_paths, scene_ply)
    manifest = {
        "format_version": 2,
        "source_product": "IKEA LISABO / LISABO 795.548.27",
        "source_dimensions_url": "https://www.ikea.com/sg/en/p/lisabo-lisabo-table-and-4-chairs-ash-tallmyra-white-black-s79554827/",
        "independently_movable": True,
        "coordinate_frame": "module_b_metric_scene",
        "up_axis": "y",
        "units": "meter",
        "point_count": point_count,
        "complete_scene_ply": str(scene_ply),
        "objects": objects,
    }
    manifest_path = output_dir / "scene_manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (scene_ply.with_suffix(".ply.json")).write_text(
        json.dumps(
            {
                "point_count": point_count,
                "coordinate_frame": "module_b_metric_scene",
                "units": "meter",
                "sources": [str(path) for path in ply_paths],
            },
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote metric scene with {point_count:,} points: {scene_ply}")
    print(f"Manifest: {manifest_path}")


if __name__ == "__main__":
    main()
