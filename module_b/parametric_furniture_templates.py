#!/usr/bin/env python3
"""Reusable hard-surface templates for common indoor furniture."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import trimesh

from convert_mesh_to_pointcloud import sample_scene, write_binary_ply


Color = tuple[int, int, int, int]
Dimensions = tuple[float, float, float]

WOOD: Color = (184, 145, 102, 255)
WOOD_DARK: Color = (128, 92, 62, 255)
LIGHT_WOOD: Color = (218, 190, 145, 255)
IVORY: Color = (232, 230, 222, 255)
WHITE: Color = (239, 238, 234, 255)
BLACK: Color = (34, 35, 36, 255)
METAL: Color = (92, 96, 101, 255)
UPHOLSTERY: Color = (177, 174, 168, 255)


@dataclass
class FurniturePart:
    name: str
    label: str
    meshes: list[trimesh.Trimesh]


def box(extents: Dimensions, center: Dimensions, color: Color) -> trimesh.Trimesh:
    mesh = trimesh.creation.box(
        extents=extents,
        transform=trimesh.transformations.translation_matrix(center),
    )
    mesh.visual.vertex_colors = color
    return mesh


def cylinder(
    radius: float,
    height: float,
    center: Dimensions,
    color: Color,
    axis: str = "y",
) -> trimesh.Trimesh:
    mesh = trimesh.creation.cylinder(radius=radius, height=height, sections=24)
    if axis == "y":
        mesh.apply_transform(
            trimesh.transformations.rotation_matrix(np.pi / 2, [1, 0, 0])
        )
    elif axis == "x":
        mesh.apply_transform(
            trimesh.transformations.rotation_matrix(np.pi / 2, [0, 1, 0])
        )
    mesh.apply_translation(center)
    mesh.visual.vertex_colors = color
    return mesh


def _validate_dimensions(dimensions: Dimensions) -> Dimensions:
    values = tuple(float(value) for value in dimensions)
    if min(values) <= 0:
        raise ValueError("all furniture dimensions must be positive")
    return values


def _four_legs(
    width: float,
    leg_height: float,
    depth: float,
    leg_size: float,
    color: Color,
) -> list[trimesh.Trimesh]:
    x = width / 2 - leg_size / 2
    z = depth / 2 - leg_size / 2
    return [
        box((leg_size, leg_height, leg_size), (sx * x, leg_height / 2, sz * z), color)
        for sx in (-1, 1)
        for sz in (-1, 1)
    ]


def build_table(dimensions: Dimensions, **_: int) -> list[FurniturePart]:
    width, height, depth = _validate_dimensions(dimensions)
    top_t = min(0.055, max(0.025, height * 0.07))
    leg_size = min(0.075, max(0.035, min(width, depth) * 0.08))
    leg_height = height - top_t
    meshes = [
        box((width, top_t, depth), (0, height - top_t / 2, 0), LIGHT_WOOD),
        *_four_legs(width, leg_height, depth, leg_size, WOOD),
    ]
    return [FurniturePart("table", "table", meshes)]


def build_desk(
    dimensions: Dimensions, drawer_count: int = 2, **_: int
) -> list[FurniturePart]:
    width, height, depth = _validate_dimensions(dimensions)
    drawer_count = max(0, min(int(drawer_count), 4))
    top_t = min(0.05, max(0.025, height * 0.06))
    leg_size = min(0.06, max(0.03, min(width, depth) * 0.07))
    leg_height = height - top_t
    body = [
        box((width, top_t, depth), (0, height - top_t / 2, 0), LIGHT_WOOD),
        *_four_legs(width, leg_height, depth, leg_size, WOOD_DARK),
    ]
    modesty_h = min(0.30, height * 0.38)
    body.append(
        box(
            (width - 2 * leg_size, modesty_h, 0.018),
            (0, height - top_t - modesty_h / 2, -depth / 2 + 0.012),
            WOOD,
        )
    )
    parts = [FurniturePart("desk_body", "desk body", body)]
    if drawer_count:
        drawer_w = min(width * 0.38, 0.48)
        drawer_h = min(0.12, max(0.07, height * 0.12))
        drawer_d = max(0.12, depth - 0.08)
        x = width / 2 - drawer_w / 2 - leg_size
        for index in range(drawer_count):
            y = height - top_t - drawer_h / 2 - index * (drawer_h + 0.008)
            if y - drawer_h / 2 <= 0.28:
                break
            front = box(
                (drawer_w, drawer_h, 0.022),
                (x, y, depth / 2 - 0.011),
                WOOD,
            )
            handle = cylinder(
                0.009, min(0.10, drawer_w * 0.28),
                (x, y, depth / 2 + 0.012), METAL, axis="x",
            )
            drawer_body = box((drawer_w, drawer_h, drawer_d), (x, y, 0), WOOD_DARK)
            parts.append(
                FurniturePart(
                    f"drawer_{index + 1:02d}", f"desk drawer {index + 1}",
                    [drawer_body, front, handle],
                )
            )
    return parts


def build_chair(dimensions: Dimensions, **_: int) -> list[FurniturePart]:
    width, height, depth = _validate_dimensions(dimensions)
    seat_y = min(height * 0.55, 0.48)
    seat_t = min(0.065, max(0.035, height * 0.06))
    leg_size = min(0.05, max(0.025, min(width, depth) * 0.08))
    back_t = min(0.045, max(0.025, depth * 0.08))
    leg_height = seat_y - seat_t / 2
    x = width / 2 - leg_size
    z = depth / 2 - leg_size
    meshes = [
        box((width, seat_t, depth), (0, seat_y, 0), UPHOLSTERY),
        *[
            box(
                (leg_size, leg_height, leg_size),
                (sx * x, leg_height / 2, sz * z), WOOD_DARK,
            )
            for sx in (-1, 1)
            for sz in (-1, 1)
        ],
    ]
    post_h = height - seat_y
    meshes.extend(
        [
            box(
                (leg_size, post_h, leg_size),
                (sx * x, seat_y + post_h / 2, -depth / 2 + leg_size / 2),
                WOOD_DARK,
            )
            for sx in (-1, 1)
        ]
    )
    back_h = max(0.12, post_h * 0.55)
    meshes.append(
        box(
            (width - 2 * leg_size, back_h, back_t),
            (0, height - back_h / 2, -depth / 2 + back_t / 2),
            LIGHT_WOOD,
        )
    )
    return [FurniturePart("chair", "hard-surface chair", meshes)]


def _cabinet_shell(
    width: float, height: float, depth: float, color: Color, include_back: bool = True
) -> list[trimesh.Trimesh]:
    panel = min(0.03, max(0.015, min(width, height, depth) * 0.06))
    meshes = [
        box((panel, height, depth), (-width / 2 + panel / 2, height / 2, 0), color),
        box((panel, height, depth), (width / 2 - panel / 2, height / 2, 0), color),
        box((width - 2 * panel, panel, depth), (0, panel / 2, 0), color),
        box((width - 2 * panel, panel, depth), (0, height - panel / 2, 0), color),
    ]
    if include_back:
        meshes.append(
            box(
                (width - 2 * panel, height - 2 * panel, min(0.012, panel)),
                (0, height / 2, -depth / 2 + min(0.012, panel) / 2), color,
            )
        )
    return meshes


def build_bookshelf(
    dimensions: Dimensions, shelf_count: int = 4, **_: int
) -> list[FurniturePart]:
    width, height, depth = _validate_dimensions(dimensions)
    shelf_count = max(1, min(int(shelf_count), 10))
    panel = min(0.03, max(0.015, width * 0.025))
    meshes = _cabinet_shell(width, height, depth, LIGHT_WOOD, include_back=True)
    for index in range(1, shelf_count):
        y = height * index / shelf_count
        meshes.append(
            box((width - 2 * panel, panel, depth - panel), (0, y, panel / 2), WOOD)
        )
    return [FurniturePart("bookshelf", "bookshelf", meshes)]


def build_open_shelf(
    dimensions: Dimensions, shelf_count: int = 3, **_: int
) -> list[FurniturePart]:
    width, height, depth = _validate_dimensions(dimensions)
    shelf_count = max(2, min(int(shelf_count), 10))
    post = min(0.04, max(0.02, min(width, depth) * 0.08))
    shelf_t = min(0.03, max(0.015, height * 0.025))
    x = width / 2 - post / 2
    z = depth / 2 - post / 2
    meshes = [
        box((post, height, post), (sx * x, height / 2, sz * z), METAL)
        for sx in (-1, 1)
        for sz in (-1, 1)
    ]
    for index in range(shelf_count):
        y = shelf_t / 2 + (height - shelf_t) * index / (shelf_count - 1)
        meshes.append(box((width, shelf_t, depth), (0, y, 0), LIGHT_WOOD))
    return [FurniturePart("open_shelf", "open shelf", meshes)]


def build_drawer_cabinet(
    dimensions: Dimensions, drawer_count: int = 3, **_: int
) -> list[FurniturePart]:
    width, height, depth = _validate_dimensions(dimensions)
    drawer_count = max(1, min(int(drawer_count), 8))
    shell = _cabinet_shell(width, height, depth, IVORY, include_back=True)
    parts = [FurniturePart("cabinet_body", "drawer cabinet body", shell)]
    gap = min(0.012, height * 0.01)
    panel = min(0.025, depth * 0.05)
    usable_h = height - 0.06
    available_h = usable_h - (drawer_count - 1) * gap
    # The common five-drawer office unit has two shallow upper drawers and
    # three deeper lower drawers. Other counts remain evenly distributed.
    height_weights = (
        np.asarray([0.75, 0.75, 1.15, 1.15, 1.15], dtype=float)
        if drawer_count == 5
        else np.ones(drawer_count, dtype=float)
    )
    drawer_heights = available_h * height_weights / height_weights.sum()
    drawer_w = width - 0.06
    drawer_d = max(0.08, depth - 0.07)
    cursor_y = 0.03
    for index, drawer_h in enumerate(drawer_heights):
        y = cursor_y + drawer_h / 2
        body = box((drawer_w, drawer_h, drawer_d), (0, y, 0), (214, 212, 205, 255))
        front = box(
            (drawer_w, drawer_h, panel),
            (0, y, depth / 2 - panel / 2), IVORY,
        )
        handle_h = min(0.032, drawer_h * 0.24)
        handle_w = min(0.16, drawer_w * 0.48)
        handle = box(
            (handle_w, handle_h, 0.004),
            (0, y + drawer_h / 2 - handle_h / 2 - 0.008, depth / 2 - 0.002),
            BLACK,
        )
        parts.append(
            FurniturePart(
                f"drawer_{index + 1:02d}", f"drawer {index + 1}",
                [body, front, handle],
            )
        )
        cursor_y += drawer_h + gap
    return parts


def build_cabinet(
    dimensions: Dimensions,
    door_count: int = 2,
    shelf_count: int = 2,
    **_: int,
) -> list[FurniturePart]:
    width, height, depth = _validate_dimensions(dimensions)
    door_count = max(1, min(int(door_count), 4))
    shelf_count = max(0, min(int(shelf_count), 8))
    panel = min(0.03, max(0.015, width * 0.025))
    shell = _cabinet_shell(width, height, depth, IVORY, include_back=True)
    for index in range(1, shelf_count + 1):
        y = height * index / (shelf_count + 1)
        shell.append(
            box((width - 2 * panel, panel, depth - panel), (0, y, 0), WOOD)
        )
    parts = [FurniturePart("cabinet_body", "cabinet body", shell)]
    gap = min(0.010, width * 0.01)
    door_w = (width - (door_count + 1) * gap) / door_count
    door_h = height - 2 * gap
    door_t = min(0.024, depth * 0.05)
    for index in range(door_count):
        x = -width / 2 + gap + door_w / 2 + index * (door_w + gap)
        door = box((door_w, door_h, door_t), (x, height / 2, depth / 2), IVORY)
        handle_x = x + (door_w * 0.35 if x < 0 else -door_w * 0.35)
        handle = cylinder(
            0.009, min(0.12, door_h * 0.15),
            (handle_x, height / 2, depth / 2 + door_t), METAL, axis="y",
        )
        parts.append(
            FurniturePart(
                f"door_{index + 1:02d}", f"cabinet door {index + 1}",
                [door, handle],
            )
        )
    return parts


def build_tv_stand(
    dimensions: Dimensions, drawer_count: int = 2, shelf_count: int = 1, **_: int
) -> list[FurniturePart]:
    width, height, depth = _validate_dimensions(dimensions)
    drawer_count = max(0, min(int(drawer_count), 4))
    shelf_count = max(0, min(int(shelf_count), 3))
    body = _cabinet_shell(width, height, depth, WOOD_DARK, include_back=True)
    leg_h = min(0.12, height * 0.22)
    leg = min(0.05, width * 0.04)
    body.extend(_four_legs(width - 0.08, leg_h, depth - 0.05, leg, BLACK))
    if shelf_count:
        panel = min(0.025, height * 0.05)
        for index in range(1, shelf_count + 1):
            y = leg_h + (height - leg_h) * index / (shelf_count + 1)
            body.append(box((width - 0.06, panel, depth - 0.04), (0, y, 0), WOOD))
    parts = [FurniturePart("tv_stand_body", "TV stand body", body)]
    if drawer_count:
        drawer_w = (width - 0.06) / drawer_count
        drawer_h = min(0.16, (height - leg_h) * 0.32)
        y = height - drawer_h / 2 - 0.025
        for index in range(drawer_count):
            x = -width / 2 + 0.03 + drawer_w / 2 + index * drawer_w
            front = box((drawer_w - 0.008, drawer_h, 0.022), (x, y, depth / 2), WOOD)
            parts.append(
                FurniturePart(
                    f"drawer_{index + 1:02d}", f"TV stand drawer {index + 1}", [front]
                )
            )
    return parts


def build_nightstand(
    dimensions: Dimensions, drawer_count: int = 1, shelf_count: int = 1, **_: int
) -> list[FurniturePart]:
    width, height, depth = _validate_dimensions(dimensions)
    drawer_count = max(0, min(int(drawer_count), 3))
    shelf_count = max(0, min(int(shelf_count), 2))
    body = _cabinet_shell(width, height, depth, LIGHT_WOOD, include_back=True)
    if shelf_count:
        panel = min(0.025, width * 0.05)
        for index in range(1, shelf_count + 1):
            y = height * index / (shelf_count + 1)
            body.append(box((width - 0.05, panel, depth - 0.04), (0, y, 0), WOOD))
    parts = [FurniturePart("nightstand_body", "nightstand body", body)]
    if drawer_count:
        drawer_h = min(0.14, height * 0.22)
        for index in range(drawer_count):
            y = height - 0.03 - drawer_h / 2 - index * (drawer_h + 0.008)
            front = box((width - 0.05, drawer_h, 0.022), (0, y, depth / 2), WOOD)
            handle = cylinder(0.008, min(0.10, width * 0.25), (0, y, depth / 2 + 0.015), METAL, axis="x")
            parts.append(
                FurniturePart(
                    f"drawer_{index + 1:02d}", f"nightstand drawer {index + 1}",
                    [front, handle],
                )
            )
    return parts


TEMPLATE_BUILDERS = {
    "table": build_table,
    "desk": build_desk,
    "chair": build_chair,
    "bookshelf": build_bookshelf,
    "open_shelf": build_open_shelf,
    "drawer_cabinet": build_drawer_cabinet,
    "cabinet": build_cabinet,
    "tv_stand": build_tv_stand,
    "nightstand": build_nightstand,
}


def _point_allocations(parts: list[FurniturePart], total_points: int) -> list[int]:
    if total_points < len(parts) * 200:
        raise ValueError(f"point budget must be at least {len(parts) * 200}")
    areas = np.asarray(
        [sum(float(mesh.area) for mesh in part.meshes) for part in parts], dtype=float
    )
    weights = areas / max(float(areas.sum()), 1e-9)
    counts = np.maximum(200, np.floor(weights * total_points).astype(int))
    difference = int(total_points - counts.sum())
    if difference > 0:
        counts[int(np.argmax(weights))] += difference
    elif difference < 0:
        for index in np.argsort(-counts):
            removable = min(int(counts[index] - 200), -difference)
            counts[index] -= removable
            difference += removable
            if difference == 0:
                break
    return counts.tolist()


def export_template(
    furniture_type: str,
    image: Path,
    output_dir: Path,
    dimensions: Dimensions,
    total_points: int,
    shelf_count: int,
    drawer_count: int,
    door_count: int,
) -> dict[str, object]:
    try:
        builder = TEMPLATE_BUILDERS[furniture_type]
    except KeyError as exc:
        raise ValueError(f"unsupported library template: {furniture_type}") from exc
    parts = builder(
        dimensions,
        shelf_count=shelf_count,
        drawer_count=drawer_count,
        door_count=door_count,
    )
    counts = _point_allocations(parts, total_points)
    output_dir = output_dir.resolve()
    objects_dir = output_dir / "objects"
    output_dir.mkdir(parents=True, exist_ok=True)

    all_points: list[np.ndarray] = []
    all_normals: list[np.ndarray] = []
    all_colors: list[np.ndarray] = []
    all_ids: list[np.ndarray] = []
    manifest_objects: list[dict[str, object]] = []
    scene_geometry: dict[str, trimesh.Trimesh] = {}
    for index, (part, count) in enumerate(zip(parts, counts, strict=True), start=1):
        part_dir = objects_dir / part.name
        part_dir.mkdir(parents=True, exist_ok=True)
        glb = part_dir / f"{part.name}.glb"
        ply = part_dir / f"{part.name}.ply"
        combined = trimesh.util.concatenate(part.meshes)
        trimesh.Scene({part.name: combined}).export(glb)
        points, normals, colors = sample_scene(part.meshes, count, 500 + index)
        write_binary_ply(
            ply, points, normals, colors, index, "module_b_metric_local", "meter"
        )
        all_points.append(points)
        all_normals.append(normals)
        all_colors.append(colors)
        all_ids.append(np.full(len(points), index, dtype=np.uint32))
        scene_geometry[part.name] = combined
        manifest_objects.append(
            {
                "name": part.name,
                "label": part.label,
                "object_id": index,
                "glb": str(glb.resolve()),
                "ply": str(ply.resolve()),
                "transform": np.eye(4).tolist(),
            }
        )

    points = np.concatenate(all_points)
    normals = np.concatenate(all_normals)
    colors = np.concatenate(all_colors)
    ids = np.concatenate(all_ids)
    complete_ply = output_dir / f"{furniture_type}_complete.ply"
    complete_glb = output_dir / f"{furniture_type}_complete.glb"
    write_binary_ply(
        complete_ply, points, normals, colors, ids,
        "module_b_metric_local", "meter",
    )
    trimesh.Scene(scene_geometry).export(complete_glb)
    metadata = {
        "format_version": 2,
        "source_image": str(image.resolve()),
        "geometry_method": "hard_surface_parametric_library",
        "furniture_type": furniture_type,
        "real_dimensions_xyz_m": list(dimensions),
        "point_count": len(points),
        "coordinate_frame": "module_b_metric_local",
        "up_axis": "y",
        "units": "meter",
        "parameters": {
            "shelf_count": shelf_count,
            "drawer_count": drawer_count,
            "door_count": door_count,
        },
        "aabb_min": points.min(axis=0).tolist(),
        "aabb_max": points.max(axis=0).tolist(),
        "warning": "Hidden construction and part layout are inferred from a generic template.",
    }
    complete_ply.with_suffix(".ply.json").write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    manifest = {
        **metadata,
        "independently_movable": True,
        "complete_scene_ply": str(complete_ply.resolve()),
        "complete_scene_glb": str(complete_glb.resolve()),
        "objects": manifest_objects,
    }
    (output_dir / "scene_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return {
        "ply": str(complete_ply),
        "glb": str(complete_glb),
        "manifest": str(output_dir / "scene_manifest.json"),
        "point_count": len(points),
        "part_count": len(parts),
    }

