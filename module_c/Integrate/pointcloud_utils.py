"""Observed point clouds only: OBB crops and observed floor extraction."""
from pathlib import Path

import numpy as np
import open3d as o3d

from Integrate.common import boundary_polygon, rotation_matrix, vector


def validate_cloud(cloud, *, name="point cloud", minimum=1):
    points = np.asarray(cloud.points)
    if len(points) < minimum:
        raise ValueError(f"{name}: only {len(points)} points; requires at least {minimum}")
    for attr in ("points", "colors", "normals"):
        values = np.asarray(getattr(cloud, attr))
        if values.size and (len(values) != len(points) or not np.isfinite(values).all()):
            raise ValueError(f"{name}: invalid/non-finite {attr}")
    return cloud


def load_cloud(path, *, estimate_normals=False, thresholds=None):
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    if path.suffix.lower() not in {".ply", ".pcd"}:
        raise ValueError("Point clouds must be PLY or PCD")
    cloud = validate_cloud(o3d.io.read_point_cloud(str(path)), name=str(path))
    if estimate_normals and not cloud.has_normals():
        cloud.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(
            radius=thresholds.normal_radius, max_nn=thresholds.normal_neighbors))
        validate_cloud(cloud, name=str(path))
    return cloud


def save_cloud(path, cloud):
    validate_cloud(cloud)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not o3d.io.write_point_cloud(str(path), cloud):
        raise OSError(f"Could not write point cloud: {path}")
    return str(path.resolve())


def crop_object(cloud, obj, thresholds):
    # World points are tested in the rotated box's own frame, never in its AABB.
    points = np.asarray(cloud.points)
    local = (points - vector(obj["center"], "center")) @ rotation_matrix(obj["rotation"])
    mask = (np.abs(local) <= vector(obj["size"], "size", positive=True) / 2 + thresholds.crop_margin).all(1)
    result = cloud.select_by_index(np.flatnonzero(mask))
    return validate_cloud(result, name=f"Object {obj['id']} OBB crop", minimum=thresholds.min_object_points)


def extract_floor(cloud, boundary, floor_z, thresholds):
    from shapely import intersects_xy
    points = np.asarray(cloud.points)
    if not cloud.has_normals():
        raise ValueError("Floor extraction requires normals (enable estimation)")
    normals = np.asarray(cloud.normals)
    mask = ((np.abs(points[:, 2] - floor_z) <= thresholds.floor_band)
            & (np.abs(normals[:, 2]) >= thresholds.floor_normal_z)
            & intersects_xy(boundary_polygon(boundary), points[:, 0], points[:, 1]))
    floor = cloud.select_by_index(np.flatnonzero(mask))
    validate_cloud(floor, name="Observed floor", minimum=thresholds.min_floor_points)
    return floor
