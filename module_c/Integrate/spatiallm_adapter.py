"""Use the official Layout parser once; retain world metres and raw OBBs."""
from dataclasses import asdict
from pathlib import Path
import copy
import math
import sys

import numpy as np

from Integrate.common import boundary_polygon, check_scene, vector, write_json


def wall_boundary(walls, thresholds):
    """Snap near-coincident endpoints, then require one simple closed wall cycle."""
    nodes, edges = [], []
    for wall in walls:
        pair = []
        for endpoint in ([wall.ax, wall.ay], [wall.bx, wall.by]):
            point = np.asarray(endpoint)
            matches = [i for i, node in enumerate(nodes) if np.linalg.norm(point - node) <= thresholds.wall_snap]
            if len(matches) > 1:
                raise ValueError("Ambiguous wall endpoints; provide --boundary-json")
            if not matches:
                nodes.append(point)
                matches = [len(nodes) - 1]
            pair.append(matches[0])
        if pair[0] == pair[1] or tuple(sorted(pair)) in edges:
            raise ValueError("Degenerate or duplicate wall; provide --boundary-json")
        edges.append(tuple(sorted(pair)))
    adjacency = {i: [] for i in range(len(nodes))}
    for a, b in edges:
        adjacency[a].append(b)
        adjacency[b].append(a)
    if len(nodes) < 3 or any(len(v) != 2 for v in adjacency.values()):
        raise ValueError("Walls do not form a closed polygon; provide --boundary-json")
    order, previous, current = [], None, 0
    while current not in order:
        order.append(current)
        following = [v for v in adjacency[current] if v != previous][0]
        previous, current = current, following
    if current != 0 or len(order) != len(nodes):
        raise ValueError("Walls form multiple loops; provide a single-room --boundary-json")
    boundary = [nodes[i].tolist() for i in order]
    boundary_polygon(boundary)
    return boundary


def apply_scene_origin(world_scene, mode):
    """Match GALA's dataset XY origin while preserving geometry and precision.

    See dataset_pipeline/utils.py::translate_scene_to_nonnegative_xy. Unlike
    dataset serialization, do not round coordinates before point-cloud exchange.
    """
    scene = copy.deepcopy(world_scene)
    if mode == "gala_nonnegative_xy":
        offset = np.r_[-np.min(np.asarray(scene["boundary"], dtype=float), axis=0), 0.0]
    elif mode == "scan_world":
        offset = np.zeros(3)
    else:
        raise ValueError(f"Unsupported scene origin: {mode}")
    scene["boundary"] = (np.asarray(scene["boundary"], dtype=float) + offset[:2]).tolist()
    for obj in scene["existing_objects"]:
        obj["center"] = (vector(obj["center"], "center") + offset).tolist()
    return scene, offset


def convert_layout(layout_path, output_dir, config, *, boundary_override=None, scene_height=None,
                   floor_z=None, orientation_offsets=None):
    sys.path.insert(0, config.spatiallm_repo)
    from spatiallm import Layout

    text = Path(layout_path).read_text(encoding="utf-8")
    lines = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    layout = Layout("\n".join(lines))
    entities = layout.walls + layout.doors + layout.windows + layout.bboxes
    # Official parser silently skips malformed lines; do not allow silent loss.
    if len(entities) != len(lines) or not entities:
        raise ValueError("Official Layout parser skipped one or more entities, or layout is empty")
    for entity in entities:
        for key, value in asdict(entity).items():
            if isinstance(value, (int, float)) and not math.isfinite(value):
                raise ValueError(f"Non-finite {entity.entity_label}_{entity.id}.{key}")
    for wall in layout.walls:
        if wall.height <= 0 or wall.thickness < 0:
            raise ValueError("Wall height must be positive and thickness nonnegative")
    for opening in layout.doors + layout.windows:
        if opening.width <= 0 or opening.height <= 0:
            raise ValueError("Door/window dimensions must be positive")
    t = config.thresholds
    bases = np.array([z for w in layout.walls for z in (w.az, w.bz)])
    if floor_z is None:
        if not len(bases) or np.ptp(bases) > t.wall_level_tolerance:
            raise ValueError("Cannot infer a level floor from walls; supply --floor-z")
        floor_z = float(np.median(bases))
        floor_source = "median_wall_base"
    else:
        floor_source = "explicit_floor_z"
    if not np.isfinite(floor_z):
        raise ValueError("floor_z must be finite")
    if scene_height is None:
        tops = np.array([z + w.height for w in layout.walls for z in (w.az, w.bz)])
        if not len(tops) or np.ptp(tops) > t.height_spread:
            raise ValueError("Cannot infer consistent ceiling height; supply --scene-height")
        scene_height = float(np.median(tops) - floor_z)
        height_source = "median_wall_top_minus_floor"
    else:
        height_source = "explicit_scene_height"
    if not 0 < scene_height <= t.max_room_height:
        raise ValueError("Scene height is not plausible in metres")
    if isinstance(boundary_override, dict):
        boundary_override = boundary_override["boundary"]
    boundary = boundary_override if boundary_override is not None else wall_boundary(layout.walls, t)
    boundary_polygon(boundary)
    if np.abs(boundary).max() > t.max_coordinate or abs(floor_z) > t.max_coordinate:
        raise ValueError("Boundary coordinates exceed configured metre limits")
    orientation_offsets = orientation_offsets or {}
    objects, raw_boxes = [], []
    for box in layout.bboxes:
        center = [box.position_x, box.position_y, box.position_z]
        size = [box.scale_x, box.scale_y, box.scale_z]
        vector(size, "bbox size", positive=True)
        if np.abs(center).max() > t.max_coordinate or max(size) > t.max_coordinate:
            raise ValueError(f"bbox_{box.id} coordinates/sizes are not plausible in metres")
        offset = float(orientation_offsets.get(str(box.id), orientation_offsets.get(box.class_name, 0)))
        if not math.isfinite(offset) or not math.isclose(offset / 90, round(offset / 90)):
            raise ValueError("Orientation yaw offsets must be multiples of 90 degrees to preserve the OBB")
        corrected_size = list(size)
        if round(offset / 90) % 2:
            corrected_size[0], corrected_size[1] = size[1], size[0]
        objects.append({"id": box.id, "short_desc": box.class_name, "category": box.class_name,
                        "center": center, "rotation": [0, 0, (math.degrees(box.angle_z) + offset) % 360],
                        "size": corrected_size})
        raw_boxes.append({**asdict(box), "center": center, "size": size,
                          "rotation": [0, 0, math.degrees(box.angle_z)],
                          "semantic_front": "user_offset" if str(box.id) in orientation_offsets or box.class_name in orientation_offsets else "unverified",
                          "yaw_offset_degrees": offset})
    scene = {"scene_id": Path(layout_path).stem, "scene_description": "Indoor room detected by SpatialLM",
             "boundary": boundary, "scene_height": scene_height, "existing_objects": objects}
    world_scene = copy.deepcopy(scene)
    scene, offset = apply_scene_origin(world_scene, config.scene_origin)
    check_scene(scene)
    scene_frame = "gala_scene" if config.scene_origin == "gala_nonnegative_xy" else "scan_world"
    metadata = {"layout_path": str(Path(layout_path).resolve()), "units": "metres", "frame": scene_frame,
                "world_frame": "scan_world", "scene_frame": scene_frame,
                "scene_origin": config.scene_origin, "world_boundary": world_scene["boundary"],
                "world_to_scene_translation": offset.tolist(), "scene_to_world_translation": (-offset).tolist(),
                "origin_source": "GALA dataset_pipeline.utils.translate_scene_to_nonnegative_xy" if config.scene_origin == "gala_nonnegative_xy" else "original_scan",
                "layout_state": "official_inference_world_metres_no_renormalization", "floor_z": floor_z,
                "floor_z_source": floor_source, "scene_height_source": height_source,
                "boundary_source": "explicit" if boundary_override is not None else "snapped_wall_cycle",
                "walls": [asdict(w) for w in layout.walls], "doors": [asdict(w) for w in layout.doors],
                "windows": [asdict(w) for w in layout.windows], "bboxes": raw_boxes,
                "warnings": ["OBB yaw defines geometry; semantic furniture fronts remain unverified unless explicitly supplied."]}
    output = Path(output_dir)
    write_json(output / "scene.json", scene)
    write_json(output / "scene_world.json", world_scene)
    write_json(output / "spatiallm_metadata.json", metadata)
    return scene, metadata
