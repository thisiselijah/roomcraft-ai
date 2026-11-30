"""Small shared I/O and geometry helpers, without model imports."""
import json
import sys
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def vector(value, name, *, positive=False):
    result = np.asarray(value, dtype=float)
    if result.shape != (3,) or not np.isfinite(result).all():
        raise ValueError(f"{name} must contain three finite numbers")
    if positive and (result <= 0).any():
        raise ValueError(f"{name} must be positive")
    return result


def rotation_matrix(rotation):
    # Same convention as GALA utils.spatial_utils: Rz @ Ry @ Rx.
    return Rotation.from_euler("xyz", vector(rotation, "rotation"), degrees=True).as_matrix()


def boundary_polygon(boundary):
    from shapely.geometry import Polygon
    coords = np.asarray(boundary, dtype=float)
    if coords.ndim != 2 or coords.shape[1] != 2 or len(coords) < 3 or not np.isfinite(coords).all():
        raise ValueError("Boundary must contain at least three finite XY vertices")
    polygon = Polygon(coords)
    if not polygon.is_valid or polygon.is_empty or polygon.area <= 0:
        raise ValueError("Boundary must be a valid, nonzero-area simple polygon")
    return polygon


def use_gala(repo):
    repo = Path(repo).resolve()
    if not (repo / "utils/scene_types.py").is_file():
        raise FileNotFoundError(f"Not a GALA repository: {repo}")
    # Namespaced Integrate.config avoids shadowing GALA's config package.
    sys.path.insert(0, str(repo))


def check_scene(scene):
    if not scene.get("scene_id"):
        raise ValueError("scene_id is required")
    boundary = np.asarray(scene.get("boundary"), dtype=float)
    if boundary.ndim != 2 or boundary.shape[1] != 2 or len(boundary) < 3 or not np.isfinite(boundary).all():
        raise ValueError("Scene boundary requires at least three finite XY vertices")
    height = scene.get("scene_height", 0)
    if not np.isfinite(height) or height <= 0:
        raise ValueError("scene_height must be finite and positive")
    ids = []
    for obj in scene["existing_objects"]:
        ids.append(obj["id"])
        if not isinstance(obj["id"], int) or not obj.get("category") or not obj.get("short_desc"):
            raise ValueError("Each object needs an integer ID, category and short_desc")
        vector(obj["center"], "center")
        vector(obj["rotation"], "rotation")
        vector(obj["size"], "size", positive=True)
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate object IDs")
