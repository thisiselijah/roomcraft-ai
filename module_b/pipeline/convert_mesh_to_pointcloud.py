#!/usr/bin/env python3
"""Convert a Module B mesh into a Module A-compatible coloured point cloud.

The mesh is sampled by triangle area instead of exporting only mesh vertices.  An
optional 4x4 transform places the object in Module A's room coordinate frame.

With --mesh-out, the same transform is applied to the mesh itself and written as a
display GLB in the PLY's frame: one node "object_<object_id>" (textures kept), which
the web-ui draws instead of the points.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np

try:
    import trimesh
except ImportError as exc:  # pragma: no cover - gives a useful CLI error
    raise SystemExit(
        "Missing dependency 'trimesh'. Run: "
        "python -m pip install -r module_b/pipeline/requirements.txt"
    ) from exc


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sample a GLB/OBJ mesh into a coloured PLY point cloud."
    )
    parser.add_argument("input", type=Path, help="Input mesh, e.g. Stable Fast 3D .glb")
    parser.add_argument("output", type=Path, help="Output .ply path")
    parser.add_argument(
        "--points", type=int, default=50_000, help="Number of surface points (default: 50000)"
    )
    parser.add_argument(
        "--transform",
        type=Path,
        help="JSON/NPY/TXT 4x4 transform from Module B local frame to Module A room frame",
    )
    parser.add_argument(
        "--dimensions-m",
        type=float,
        nargs=3,
        metavar=("WIDTH", "HEIGHT", "DEPTH"),
        help=(
            "Optional real dimensions in meters, mapped to local X/Y/Z. "
            "The result is centered in X/Z and rests on Y=0."
        ),
    )
    parser.add_argument("--seed", type=int, default=0, help="Sampling seed")
    parser.add_argument(
        "--mesh-out", type=Path,
        help="Also write the transformed mesh as a display GLB (same frame as the PLY)",
    )
    parser.add_argument(
        "--object-id", type=int, default=1, help="Per-point semantic/instance id in the PLY"
    )
    parser.add_argument(
        "--frame",
        help=(
            "Coordinate-frame name stored in metadata (default: module_a_room "
            "with --transform, otherwise module_b_object_local)"
        ),
    )
    parser.add_argument(
        "--units",
        help=(
            "Unit name stored in metadata (default: meter with --transform, "
            "otherwise normalized)"
        ),
    )
    return parser.parse_args()


def _matrix_from_json(value: Any) -> np.ndarray:
    """Accept either a raw 4x4 matrix or {scale, rotation, translation}."""
    if isinstance(value, dict) and "matrix" in value:
        value = value["matrix"]
    if isinstance(value, dict):
        scale = float(value.get("scale", 1.0))
        rotation = np.asarray(value.get("rotation", np.eye(3)), dtype=np.float64)
        translation = np.asarray(value.get("translation", np.zeros(3)), dtype=np.float64)
        if rotation.shape != (3, 3) or translation.shape != (3,):
            raise ValueError("rotation must be 3x3 and translation must have 3 values")
        matrix = np.eye(4, dtype=np.float64)
        matrix[:3, :3] = scale * rotation
        matrix[:3, 3] = translation
        return matrix
    return np.asarray(value, dtype=np.float64)


def load_transform(path: Path | None) -> np.ndarray:
    if path is None:
        return np.eye(4, dtype=np.float64)
    suffix = path.suffix.lower()
    if suffix == ".npy":
        matrix = np.load(path)
    elif suffix == ".json":
        with path.open("r", encoding="utf-8") as handle:
            matrix = _matrix_from_json(json.load(handle))
    else:
        matrix = np.loadtxt(path)
        if matrix.size == 16:
            matrix = matrix.reshape(4, 4)
    matrix = np.asarray(matrix, dtype=np.float64)
    if matrix.shape != (4, 4):
        raise ValueError(f"transform must be 4x4, got {matrix.shape}")
    if not np.isfinite(matrix).all() or not np.allclose(matrix[3], [0, 0, 0, 1]):
        raise ValueError("transform is not a finite affine 4x4 matrix")
    if abs(np.linalg.det(matrix[:3, :3])) < 1e-12:
        raise ValueError("transform is singular")
    return matrix


def scene_meshes(path: Path) -> list[trimesh.Trimesh]:
    loaded = trimesh.load(path, force="scene", process=False)
    if isinstance(loaded, trimesh.Trimesh):
        return [loaded]

    meshes: list[trimesh.Trimesh] = []
    # Iterate scene nodes so GLB node transforms and instancing are preserved.
    for node_name in loaded.graph.nodes_geometry:
        node_transform, geometry_name = loaded.graph[node_name]
        geometry = loaded.geometry[geometry_name]
        if not isinstance(geometry, trimesh.Trimesh) or len(geometry.faces) == 0:
            continue
        mesh = geometry.copy()
        mesh.apply_transform(node_transform)
        meshes.append(mesh)
    if not meshes:
        raise ValueError(f"no triangle mesh found in {path}")
    return meshes


def allocate_counts(areas: np.ndarray, total: int) -> np.ndarray:
    if total <= 0:
        raise ValueError("--points must be positive")
    if not np.isfinite(areas).all() or areas.sum() <= 0:
        raise ValueError("mesh has no positive surface area")
    exact = areas / areas.sum() * total
    counts = np.floor(exact).astype(np.int64)
    remainder = total - int(counts.sum())
    if remainder:
        order = np.argsort(-(exact - counts))
        counts[order[:remainder]] += 1
    return counts


def sample_colors(mesh: trimesh.Trimesh, points: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """Return RGBA. Texture visuals are sampled at vertices then interpolated."""
    try:
        visual = mesh.visual.to_color()
        vertex_colors = np.asarray(visual.vertex_colors)
        if len(vertex_colors) == len(mesh.vertices):
            triangles = np.asarray(mesh.triangles)[faces]
            bary = trimesh.triangles.points_to_barycentric(triangles, points)
            corner_colors = vertex_colors[np.asarray(mesh.faces)[faces]]
            colors = np.einsum("ni,nij->nj", bary, corner_colors)
            return np.clip(np.rint(colors), 0, 255).astype(np.uint8)
    except (AttributeError, ValueError, IndexError):
        pass

    try:
        face_colors = np.asarray(mesh.visual.face_colors)
        if len(face_colors) == len(mesh.faces):
            return face_colors[faces].astype(np.uint8)
    except (AttributeError, ValueError, IndexError):
        pass
    return np.tile(np.array([180, 180, 180, 255], dtype=np.uint8), (len(points), 1))


def sample_scene(
    meshes: list[trimesh.Trimesh], count: int, seed: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    counts = allocate_counts(np.asarray([mesh.area for mesh in meshes]), count)
    rng = np.random.default_rng(seed)
    all_points: list[np.ndarray] = []
    all_normals: list[np.ndarray] = []
    all_colors: list[np.ndarray] = []
    for mesh, mesh_count in zip(meshes, counts, strict=True):
        if mesh_count == 0:
            continue
        # Supplying a per-mesh seed avoids identical samples across submeshes.
        sample_seed = int(rng.integers(0, np.iinfo(np.int32).max))
        try:
            points, face_ids = trimesh.sample.sample_surface(mesh, int(mesh_count), seed=sample_seed)
        except TypeError:  # trimesh < 4.4 has no seed keyword
            np.random.seed(sample_seed)
            points, face_ids = trimesh.sample.sample_surface(mesh, int(mesh_count))
        normals = np.asarray(mesh.face_normals)[face_ids]
        colors = sample_colors(mesh, points, face_ids)
        all_points.append(points)
        all_normals.append(normals)
        all_colors.append(colors)
    return (
        np.concatenate(all_points),
        np.concatenate(all_normals),
        np.concatenate(all_colors),
    )


def apply_transform(
    points: np.ndarray, normals: np.ndarray, matrix: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    points_out = points @ matrix[:3, :3].T + matrix[:3, 3]
    normal_matrix = np.linalg.inv(matrix[:3, :3]).T
    normals_out = normals @ normal_matrix.T
    lengths = np.linalg.norm(normals_out, axis=1, keepdims=True)
    normals_out /= np.maximum(lengths, 1e-12)
    return points_out, normals_out


def dimension_transform(
    meshes: list[trimesh.Trimesh], dimensions_m: list[float] | None
) -> tuple[np.ndarray, dict[str, Any]]:
    """Scale mesh AABB to optional width/height/depth in meters."""
    matrix = np.eye(4, dtype=np.float64)
    if dimensions_m is None:
        return matrix, {}

    target = np.asarray(dimensions_m, dtype=np.float64)
    if target.shape != (3,) or not np.isfinite(target).all() or np.any(target <= 0):
        raise ValueError("--dimensions-m values must be finite and greater than zero")
    minimum = np.min(np.asarray([mesh.bounds[0] for mesh in meshes]), axis=0)
    maximum = np.max(np.asarray([mesh.bounds[1] for mesh in meshes]), axis=0)
    extents = maximum - minimum
    if np.any(extents <= 1e-12):
        raise ValueError("mesh bounds are degenerate; cannot apply real dimensions")

    scale = target / extents
    matrix[:3, :3] = np.diag(scale)
    matrix[:3, 3] = [
        -0.5 * (minimum[0] + maximum[0]) * scale[0],
        -minimum[1] * scale[1],
        -0.5 * (minimum[2] + maximum[2]) * scale[2],
    ]
    details = {
        "requested_dimensions_xyz_m": target.tolist(),
        "dimensions_semantics": {"x": "width", "y": "height", "z": "depth"},
        "source_mesh_aabb_min": minimum.tolist(),
        "source_mesh_aabb_max": maximum.tolist(),
        "dimension_scale_xyz": scale.tolist(),
        "dimension_transform": matrix.tolist(),
    }
    return matrix, details


def write_binary_ply(
    path: Path,
    points: np.ndarray,
    normals: np.ndarray,
    rgba: np.ndarray,
    object_id: int | np.ndarray,
    frame: str,
    units: str,
) -> None:
    if path.suffix.lower() != ".ply":
        raise ValueError("output filename must end in .ply")
    object_ids = np.asarray(object_id)
    if object_ids.ndim == 0:
        object_ids = np.full(len(points), object_ids, dtype=np.int64)
    if object_ids.shape != (len(points),):
        raise ValueError("object_id must be a scalar or one value per point")
    if object_ids.size and (
        object_ids.min() < 0 or object_ids.max() > np.iinfo(np.uint32).max
    ):
        raise ValueError("object_id values must fit in uint32")
    path.parent.mkdir(parents=True, exist_ok=True)
    dtype = np.dtype(
        [
            ("x", "<f4"), ("y", "<f4"), ("z", "<f4"),
            ("nx", "<f4"), ("ny", "<f4"), ("nz", "<f4"),
            ("red", "u1"), ("green", "u1"), ("blue", "u1"), ("alpha", "u1"),
            ("object_id", "<u4"),
        ]
    )
    data = np.empty(len(points), dtype=dtype)
    for index, name in enumerate(("x", "y", "z")):
        data[name] = points[:, index]
    for index, name in enumerate(("nx", "ny", "nz")):
        data[name] = normals[:, index]
    for index, name in enumerate(("red", "green", "blue", "alpha")):
        data[name] = rgba[:, index]
    data["object_id"] = object_ids.astype(np.uint32)

    safe_frame = frame.replace("\n", " ").replace("\r", " ")
    safe_units = units.replace("\n", " ").replace("\r", " ")
    header = "\n".join(
        [
            "ply", "format binary_little_endian 1.0",
            f"comment coordinate_frame {safe_frame}", f"comment units {safe_units}",
            f"element vertex {len(data)}",
            "property float x", "property float y", "property float z",
            "property float nx", "property float ny", "property float nz",
            "property uchar red", "property uchar green", "property uchar blue",
            "property uchar alpha", "property uint object_id", "end_header", "",
        ]
    ).encode("ascii", errors="replace")
    with path.open("wb") as handle:
        handle.write(header)
        data.tofile(handle)


def display_scene(groups: dict[int, list[trimesh.Trimesh]]) -> trimesh.Scene:
    """A display GLB scene: one node "object_<id>" per object_id, its meshes as children."""
    scene = trimesh.Scene()
    for object_id, meshes in groups.items():
        node = f"object_{int(object_id)}"
        scene.graph.update(frame_from=scene.graph.base_frame, frame_to=node)
        for index, mesh in enumerate(meshes):
            name = f"{node}_{index}"
            scene.add_geometry(mesh, node_name=name, geom_name=name, parent_node_name=node)
    return scene


def write_display_glb(groups: dict[int, list[trimesh.Trimesh]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(display_scene(groups).export(file_type="glb", include_normals=True))


def transformed(meshes: list[trimesh.Trimesh], matrix: np.ndarray) -> list[trimesh.Trimesh]:
    return [mesh.copy().apply_transform(matrix) for mesh in meshes]


def merge_display_glbs(sources: list[tuple[Path, int, np.ndarray]], target: Path) -> None:
    """Combine display GLBs (path, object_id, 4x4 placement) into one, object_ids kept."""
    write_display_glb(
        {object_id: transformed(scene_meshes(path), matrix) for path, object_id, matrix in sources},
        target,
    )


def write_metadata(
    output: Path,
    source: Path,
    points: np.ndarray,
    matrix: np.ndarray,
    args: argparse.Namespace,
    dimension_details: dict[str, Any] | None = None,
) -> None:
    metadata = {
        "format_version": 1,
        "source_mesh": str(source),
        "point_cloud": str(output),
        "point_count": len(points),
        "coordinate_frame": args.frame,
        "units": args.units,
        "object_id": args.object_id,
        "aabb_min": points.min(axis=0).tolist(),
        "aabb_max": points.max(axis=0).tolist(),
        "transform_b_to_a": matrix.tolist(),
        "transform_convention": "p_A = T_B_to_A @ [p_B.x, p_B.y, p_B.z, 1]",
    }
    if dimension_details:
        metadata.update(dimension_details)
    sidecar = output.with_suffix(output.suffix + ".json")
    with sidecar.open("w", encoding="utf-8") as handle:
        json.dump(metadata, handle, indent=2, ensure_ascii=False)
        handle.write("\n")


def main() -> None:
    args = parse_args()
    if not args.input.is_file():
        raise SystemExit(f"input mesh does not exist: {args.input}")
    try:
        meshes = scene_meshes(args.input)
        metric_matrix, dimension_details = dimension_transform(meshes, args.dimensions_m)
        placement_matrix = load_transform(args.transform)
        matrix = placement_matrix @ metric_matrix
        args.frame = args.frame or (
            "module_a_room"
            if args.transform
            else ("module_b_metric_local" if args.dimensions_m else "module_b_object_local")
        )
        args.units = args.units or (
            "meter" if args.transform or args.dimensions_m else "normalized"
        )
        points, normals, colors = sample_scene(meshes, args.points, args.seed)
        points, normals = apply_transform(points, normals, matrix)
        write_binary_ply(
            args.output, points, normals, colors, args.object_id, args.frame, args.units
        )
        write_metadata(
            args.output, args.input, points, matrix, args, dimension_details
        )
        if args.mesh_out:
            write_display_glb({args.object_id: transformed(meshes, matrix)}, args.mesh_out)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"conversion failed: {exc}") from exc
    print(f"Wrote {len(points):,} points to {args.output}")
    print(f"Metadata: {args.output.with_suffix(args.output.suffix + '.json')}")
    if args.mesh_out:
        print(f"Display mesh: {args.mesh_out}")


if __name__ == "__main__":
    main()
