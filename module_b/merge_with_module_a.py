#!/usr/bin/env python3
"""Merge Module A's room PLY with one or more transformed Module B PLY files."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

try:
    from plyfile import PlyData
except ImportError as exc:  # pragma: no cover
    raise SystemExit(
        "Missing dependency 'plyfile'. Run: "
        "python -m pip install -r module_b_pointcloud/requirements.txt"
    ) from exc

from convert_mesh_to_pointcloud import write_binary_ply


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Merge a Module A room point cloud and Module B object point clouds."
    )
    parser.add_argument("--room", required=True, type=Path, help="Module A room .ply")
    parser.add_argument(
        "--objects", required=True, nargs="+", type=Path,
        help="One or more transformed Module B .ply files",
    )
    parser.add_argument("--output", required=True, type=Path, help="Merged scene .ply")
    parser.add_argument(
        "--voxel-size", type=float, default=0.0,
        help="Optional per-cloud voxel downsampling size in meters",
    )
    parser.add_argument("--frame", default="module_a_room")
    parser.add_argument("--units", default="meter")
    return parser.parse_args()


def _properties(vertex: np.ndarray) -> set[str]:
    return set(vertex.dtype.names or ())


def read_point_cloud(
    path: Path,
    default_color: tuple[int, int, int, int],
    default_id: int,
    preserve_object_id: bool = True,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    if not path.is_file():
        raise ValueError(f"point cloud does not exist: {path}")
    ply = PlyData.read(path)
    try:
        vertex = ply["vertex"].data
    except KeyError as exc:
        raise ValueError(f"PLY has no vertex element: {path}") from exc
    names = _properties(vertex)
    if not {"x", "y", "z"}.issubset(names):
        raise ValueError(f"PLY must contain x/y/z: {path}")

    points = np.column_stack([vertex["x"], vertex["y"], vertex["z"]]).astype(np.float64)
    if not np.isfinite(points).all():
        raise ValueError(f"PLY contains NaN or infinite coordinates: {path}")

    if {"nx", "ny", "nz"}.issubset(names):
        normals = np.column_stack([vertex["nx"], vertex["ny"], vertex["nz"]]).astype(
            np.float64
        )
        normals[~np.isfinite(normals)] = 0
    else:
        normals = np.zeros_like(points)

    if {"red", "green", "blue"}.issubset(names):
        alpha = vertex["alpha"] if "alpha" in names else np.full(len(points), 255)
        colors = np.column_stack(
            [vertex["red"], vertex["green"], vertex["blue"], alpha]
        ).astype(np.uint8)
    else:
        colors = np.tile(np.asarray(default_color, dtype=np.uint8), (len(points), 1))

    if preserve_object_id and "object_id" in names:
        object_ids = np.asarray(vertex["object_id"], dtype=np.uint32)
    else:
        object_ids = np.full(len(points), default_id, dtype=np.uint32)
    return points, normals, colors, object_ids


def voxel_downsample(
    cloud: tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray], voxel_size: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    if voxel_size <= 0 or len(cloud[0]) == 0:
        return cloud
    points = cloud[0]
    keys = np.floor(points / voxel_size).astype(np.int64)
    _, indices = np.unique(keys, axis=0, return_index=True)
    indices.sort()
    return tuple(values[indices] for values in cloud)  # type: ignore[return-value]


def main() -> None:
    args = parse_args()
    if args.voxel_size < 0:
        raise SystemExit("--voxel-size cannot be negative")
    try:
        sources = [args.room, *args.objects]
        # Reserve object_id=0 for the room/background, avoiding collisions with
        # any unrelated IDs that may already exist in Module A's PLY.
        clouds = [
            read_point_cloud(
                args.room, (150, 150, 150, 255), 0, preserve_object_id=False
            )
        ]
        clouds.extend(
            read_point_cloud(path, (180, 180, 180, 255), index)
            for index, path in enumerate(args.objects, start=1)
        )
        clouds = [voxel_downsample(cloud, args.voxel_size) for cloud in clouds]
        points = np.concatenate([cloud[0] for cloud in clouds])
        normals = np.concatenate([cloud[1] for cloud in clouds])
        colors = np.concatenate([cloud[2] for cloud in clouds])
        object_ids = np.concatenate([cloud[3] for cloud in clouds])
        write_binary_ply(
            args.output, points, normals, colors, object_ids, args.frame, args.units
        )
        metadata = {
            "format_version": 1,
            "point_cloud": str(args.output),
            "point_count": len(points),
            "coordinate_frame": args.frame,
            "units": args.units,
            "voxel_size": args.voxel_size,
            "sources": [
                {"path": str(path), "point_count": len(cloud[0])}
                for path, cloud in zip(sources, clouds, strict=True)
            ],
            "aabb_min": points.min(axis=0).tolist(),
            "aabb_max": points.max(axis=0).tolist(),
        }
        sidecar = args.output.with_suffix(args.output.suffix + ".json")
        with sidecar.open("w", encoding="utf-8") as handle:
            json.dump(metadata, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
    except (OSError, ValueError) as exc:
        raise SystemExit(f"merge failed: {exc}") from exc
    print(f"Wrote {len(points):,} points to {args.output}")
    print(f"Metadata: {sidecar}")


if __name__ == "__main__":
    main()
