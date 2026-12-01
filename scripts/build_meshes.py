#!/usr/bin/env python3
"""Display meshes for the web-ui, rebuilt from the point clouds.

Writes a GLB next to each point cloud, in exactly the PLY's frame and units:

  scene/<id>/<id>.ply        -> scene/<id>/<id>.mesh.glb
      nodes "measured" and "inferred" (faces on Module A's hole-filling points)
  object/<dir>/pointcloud.ply -> object/<dir>/mesh.glb
      one node "object_<id>" per object_id (parts move independently)

Rooms and objects (per object_id) are meshed with screened Poisson, then kept
only where the web-ui's Disc mode draws discs (each point's Voronoi coverage
radius, computed by web-ui/src/lib/pointFeatures.ts through
scripts/point_features.mjs), so the mesh covers what the discs cover. Ball
pivoting is the fallback (thin panels, or when PoissonRecon fails). Needs Node
>= 23.6. Vertex
colors are the inverse-distance average of the 3 nearest points; COLOR_0 holds
sRGB bytes like the PLYs (the web-ui decodes them).

Placement, collisions and Module C keep using the point clouds; these meshes
are for display only.

    module_c/.venv/bin/python scripts/build_meshes.py --all
    module_c/.venv/bin/python scripts/build_meshes.py --scene module_c_demo --object 03_dog
"""

from __future__ import annotations

import argparse
import multiprocessing as mp
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import open3d as o3d
import trimesh
from plyfile import PlyData
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parents[1]
SCENE_DIR = ROOT / "scene"
OBJECT_DIR = ROOT / "object"


def read_ply(path: Path) -> dict[str, np.ndarray]:
    v = PlyData.read(str(path))["vertex"].data
    names = v.dtype.names
    out = {
        "points": np.column_stack([v["x"], v["y"], v["z"]]).astype(np.float64),
        "colors": np.column_stack([v["red"], v["green"], v["blue"]]).astype(np.uint8),
    }
    if "nx" in names:
        out["normals"] = np.column_stack([v["nx"], v["ny"], v["nz"]]).astype(np.float64)
    for key in ("inferred", "object_id"):
        if key in names:
            out[key] = np.asarray(v[key])
    return out


def median_spacing(points: np.ndarray, sample: int = 20_000) -> float:
    rng = np.random.default_rng(0)
    idx = rng.choice(len(points), min(sample, len(points)), replace=False)
    d, _ = cKDTree(points).query(points[idx], k=2)
    return float(np.median(d[:, 1]))


def vertex_colors(vertices: np.ndarray, points: np.ndarray, colors: np.ndarray, tree: cKDTree) -> np.ndarray:
    """Inverse-distance average of the 3 nearest points, in linear light, back to sRGB bytes."""
    d, ind = tree.query(vertices, k=3)
    eps = max(float(np.median(d[:, 0])), 1e-6)
    w = 1.0 / (d + eps) ** 2
    lin = srgb_to_linear(colors[ind] / 255.0)
    mixed = (lin * w[:, :, None]).sum(1) / w.sum(1)[:, None]
    return np.round(linear_to_srgb(mixed) * 255).clip(0, 255).astype(np.uint8)


def bbox_drift(a: np.ndarray, b: np.ndarray) -> float:
    return float(max(np.abs(a.min(0) - b.min(0)).max(), np.abs(a.max(0) - b.max(0)).max()))


def srgb_to_linear(c: np.ndarray) -> np.ndarray:
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(c: np.ndarray) -> np.ndarray:
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(np.clip(c, 0, None), 1 / 2.4) - 0.055)


def to_trimesh(mesh: o3d.geometry.TriangleMesh, colors: np.ndarray) -> trimesh.Trimesh:
    rgba = np.column_stack([colors, np.full(len(colors), 255, np.uint8)])
    return trimesh.Trimesh(
        vertices=np.asarray(mesh.vertices),
        faces=np.asarray(mesh.triangles),
        vertex_normals=np.asarray(mesh.vertex_normals),
        vertex_colors=rgba,
        process=False,
    )


def clean(mesh: o3d.geometry.TriangleMesh) -> o3d.geometry.TriangleMesh:
    mesh.remove_duplicated_triangles()
    mesh.remove_degenerate_triangles()
    mesh.remove_unreferenced_vertices()
    mesh.compute_vertex_normals()
    return mesh


MAX_ROOM_FACES = 600_000
MAX_ROOM_POISSON_POINTS = 600_000
MAX_PART_FACES = 80_000
# Poisson surfaces are kept where the Disc mode's discs reach: within a point's
# disc radius of it (tangentially), plus this many median disc radii off the
# surface for scan noise and Poisson smoothing.
TRIM_NORMAL_TOLERANCE = 0.75
# Floors for both, so very dense scans (tiny discs) aren't cut into pinholes.
TRIM_MIN_RADIUS_M = 0.015
TRIM_MIN_TOLERANCE_M = 0.01
# --fill-holes: close holes up to this size (m) in room meshes.
ROOM_HOLE_M = 0.2
POINT_FEATURES = Path(__file__).resolve().with_name("point_features.mjs")


def disc_radius(points: np.ndarray) -> np.ndarray:
    """Per-point disc radius exactly as the web-ui's Disc mode computes it
    (web-ui/src/lib/pointFeatures.ts, run by Node: Voronoi coverage radius)."""
    node = shutil.which("node")
    if not node:
        raise RuntimeError("node (>= 23.6) is needed for the disc radii")
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp) / "positions.f32", Path(tmp) / "radius.f32"
        points.astype("<f4").tofile(src)
        run = subprocess.run([node, "--no-warnings", str(POINT_FEATURES), str(src), str(dst)],
                             capture_output=True, text=True)
        if run.returncode != 0:
            raise RuntimeError(f"point_features.mjs failed: {run.stderr.strip()[-500:]}")
        return np.fromfile(dst, "<f4").astype(np.float64)


def trim_to_discs(mesh: o3d.geometry.TriangleMesh, tree: cKDTree, radius: np.ndarray) -> o3d.geometry.TriangleMesh:
    """Drops mesh vertices no disc covers: farther from their nearest point
    (the point whose Voronoi cell they fall in) than its disc radius."""
    near, nearest = tree.query(np.asarray(mesh.vertices))
    tolerance = max(TRIM_NORMAL_TOLERANCE * float(np.median(radius)), TRIM_MIN_TOLERANCE_M)
    reach = np.maximum(radius[nearest], TRIM_MIN_RADIUS_M)
    mesh.remove_vertices_by_mask(near > np.sqrt(reach**2 + tolerance**2))
    return clean(mesh)

# --- Rooms -----------------------------------------------------------------------------


def ball_pivot(cloud: o3d.geometry.PointCloud, spacing: float) -> o3d.geometry.TriangleMesh:
    radii = o3d.utility.DoubleVector([spacing * r for r in (1.8, 2.8, 3.6, 4.8)])
    mesh = clean(o3d.geometry.TriangleMesh.create_from_point_cloud_ball_pivoting(cloud, radii))
    if not len(mesh.triangles):
        raise RuntimeError("ball pivoting produced no faces")
    return mesh


def room_mesh(data: dict[str, np.ndarray], voxel: float, fill_holes: bool = False,
              layout: Path | None = None) -> dict[str, trimesh.Trimesh]:
    points, colors = data["points"], data["colors"]
    inferred = data.get("inferred")
    cloud = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(points))
    # All points (finer surfaces, fewer misses) unless the scan is very dense.
    if len(points) > MAX_ROOM_POISSON_POINTS:
        cloud = cloud.voxel_down_sample(voxel * 0.8)
    cloud.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=voxel * 5, max_nn=48))
    # Normals consistent along the surface (pointing them all at the room's
    # center flips the ones on surfaces facing away, e.g. the sides of a bed or
    # a blanket's folds, and Poisson then misses those surfaces), with the
    # overall sign chosen so most face the room's center (seen from inside).
    center = points.mean(0)
    cloud.orient_normals_towards_camera_location(center)
    cloud.orient_normals_consistent_tangent_plane(15)
    normals, cloud_points = np.asarray(cloud.normals), np.asarray(cloud.points)
    if (((center - cloud_points) * normals).sum(1) > 0).mean() < 0.5:
        cloud.normals = o3d.utility.Vector3dVector(-normals)
    tree = cKDTree(points)
    # Screened Poisson gives a continuous surface (ball pivoting leaves many
    # small gaps between faces); cut it back to what the Disc mode covers.
    extent = float(np.ptp(points, axis=0).max())
    depth = int(np.clip(np.ceil(np.log2(extent / voxel)), 7, 10))
    result = poisson(np.asarray(cloud.points), np.asarray(cloud.normals), depth)
    if result is not None:
        mesh = trim_to_discs(result[0], tree, disc_radius(points))
    if result is None or not len(mesh.triangles):
        mesh = ball_pivot(cloud, voxel)
    if fill_holes:
        mesh = clean(o3d.t.geometry.TriangleMesh.from_legacy(mesh).fill_holes(hole_size=ROOM_HOLE_M).to_legacy())
    if len(mesh.triangles) > MAX_ROOM_FACES:
        mesh = clean(mesh.simplify_quadric_decimation(MAX_ROOM_FACES))
    walls = None
    if layout is not None:
        walls, planes, outline = layout_walls(data, layout)
        mesh = clear_for_walls(mesh, planes, outline)

    vertices = np.asarray(mesh.vertices)
    faces = np.asarray(mesh.triangles)
    rgb = vertex_colors(vertices, points, colors, tree)
    if inferred is None:
        groups = {"measured": to_trimesh(mesh, rgb)}
        if walls is not None:
            groups["walls"] = walls
        return groups

    _, nearest = tree.query(vertices)
    vertex_inferred = inferred[nearest] != 0
    face_inferred = vertex_inferred[faces].sum(1) >= 2
    full = to_trimesh(mesh, rgb)
    groups = {}
    for name, mask in (("measured", ~face_inferred), ("inferred", face_inferred)):
        if mask.any():
            part = full.submesh([np.flatnonzero(mask)], append=True, repair=False)
            groups[name] = part
    if walls is not None:
        groups["walls"] = walls
    return groups


# --- Walls from the SpatialLM layout ------------------------------------------------------

WALL_TEXEL_M = 0.01       # wall image resolution
WALL_GRID_M = 0.05        # wall mesh spacing (per-vertex baked lighting)
WALL_SNAP_M = 0.10        # the scanned wall may sit this far from SpatialLM's line
WALL_PAINT_M = 0.05       # points within this of the wall plane color it
WALL_CLEAR_M = 0.06       # Poisson surface this close to a wall plane is replaced by it
WALL_OVERLAP_M = 0.03     # walls run on past their ends, closing the corners
OUTSIDE_M = 0.03          # surface farther than this outside the walls is dropped
WALL_COLOR_ABOVE_M = 1.3  # the wall plane is located from points this high (above furniture)


def find_layout(scene_id: str) -> Path | None:
    """scene/<id>/layout.txt, or the layout next to a Module C example the PLY links to."""
    own = SCENE_DIR / scene_id / "layout.txt"
    if own.is_file():
        return own
    linked = (SCENE_DIR / scene_id / f"{scene_id}.ply").resolve()
    candidate = linked.parent.parent / "layout.txt"
    return candidate if candidate.is_file() else None


def read_walls(layout: Path) -> list[tuple[np.ndarray, np.ndarray]]:
    """SpatialLM layout.txt walls as (start xy, end xy); their heights are ignored."""
    import re

    walls = []
    for match in re.finditer(r"^wall_\d+=Wall\(([^)]*)\)", layout.read_text(encoding="utf-8"), re.M):
        ax, ay, _, bx, by, *_ = (float(v) for v in match.group(1).split(","))
        walls.append((np.array([ax, ay]), np.array([bx, by])))
    return walls


def inpaint(image: np.ndarray, known: np.ndarray) -> np.ndarray:
    """Fills unknown pixels by multi-scale normalized convolution (Gaussian
    averages of the known pixels around them, ever wider until all are set),
    then smooths the whole image lightly."""
    from scipy import ndimage

    out = np.where(known[..., None], image, 0.0)
    have = known.copy()
    sigma = 1.0
    while not have.all() and sigma < max(image.shape):
        weight = ndimage.gaussian_filter(have.astype(np.float64), sigma)
        blurred = np.stack([ndimage.gaussian_filter(np.where(have, out[..., c], 0.0), sigma)
                            for c in range(out.shape[-1])], -1) / np.maximum(weight, 1e-12)[..., None]
        new = ~have & (weight > 1e-4)
        out[new] = blurred[new]
        have |= new
        sigma *= 2
    return np.stack([ndimage.gaussian_filter(out[..., c], 1.0) for c in range(out.shape[-1])], -1)


def wall_mesh(a: np.ndarray, b: np.ndarray, points: np.ndarray, colors: np.ndarray,
              floor: float, ceiling: float, room) -> tuple[trimesh.Trimesh, np.ndarray, float]:
    """One flat wall, floor to ceiling, textured by its scanned colors (inpainted).

    Returns the mesh, its inward unit normal and its plane offset from a→b.
    `room`: the layout's floor polygon (shapely), which tells the inside."""
    from PIL import Image
    from shapely.geometry import Point

    along = b - a
    length = float(np.linalg.norm(along))
    t = along / length
    normal = np.array([-t[1], t[0]])
    # Inward: toward the inside of the room polygon.
    middle = a + along / 2
    if room is not None and not room.contains(Point(*(middle + 0.05 * normal))):
        normal = -normal
    xy = points[:, :2] - a
    u, d = xy @ t, xy @ normal
    high = (points[:, 2] > floor + WALL_COLOR_ABOVE_M) & (u > 0) & (u < length) & (np.abs(d) < WALL_SNAP_M * 2)
    offset = float(np.clip(np.median(d[high]), -WALL_SNAP_M, WALL_SNAP_M)) if high.sum() > 50 else 0.0

    start, end = -WALL_OVERLAP_M, length + WALL_OVERLAP_M
    height = ceiling - floor
    nu, nv = int(np.ceil((end - start) / WALL_TEXEL_M)), int(np.ceil(height / WALL_TEXEL_M))
    paint = (np.abs(d - offset) < WALL_PAINT_M) & (u >= start) & (u < end) \
        & (points[:, 2] >= floor) & (points[:, 2] < ceiling)
    iu = np.clip(((u[paint] - start) / WALL_TEXEL_M).astype(int), 0, nu - 1)
    iv = np.clip(((points[paint, 2] - floor) / WALL_TEXEL_M).astype(int), 0, nv - 1)
    flat = iv * nu + iu
    count = np.bincount(flat, minlength=nu * nv).reshape(nv, nu)
    image = np.stack([np.bincount(flat, colors[paint, c].astype(np.float64), nu * nv) for c in range(3)], -1)
    image = image.reshape(nv, nu, 3) / np.maximum(count, 1)[..., None]
    if count.sum():
        image = inpaint(image, count > 0)
    else:
        image[:] = np.median(colors, axis=0)
    # Rows bottom-up here; images are top-down.
    texture = Image.fromarray(np.clip(np.round(image[::-1]), 0, 255).astype(np.uint8))

    gu, gv = int(np.ceil((end - start) / WALL_GRID_M)) + 1, int(np.ceil(height / WALL_GRID_M)) + 1
    us, vs = np.linspace(start, end, gu), np.linspace(0, height, gv)
    uu, vv = np.meshgrid(us, vs)
    base = a + normal * offset
    vertices = np.column_stack([base[0] + uu.ravel() * t[0], base[1] + uu.ravel() * t[1], floor + vv.ravel()])
    uv = np.column_stack([(uu.ravel() - start) / (end - start), vv.ravel() / height])
    index = np.arange(gu * gv).reshape(gv, gu)
    quads = np.stack([index[:-1, :-1], index[:-1, 1:], index[1:, 1:], index[1:, :-1]], -1).reshape(-1, 4)
    faces = np.concatenate([quads[:, [0, 1, 2]], quads[:, [0, 2, 3]]])
    material = trimesh.visual.material.PBRMaterial(baseColorTexture=texture, metallicFactor=0.0, roughnessFactor=0.9)
    mesh = trimesh.Trimesh(vertices, faces, visual=trimesh.visual.TextureVisuals(uv=uv, material=material),
                           process=False)
    return mesh, normal, offset


def layout_walls(data: dict[str, np.ndarray], layout: Path) -> tuple[trimesh.Trimesh, list, object]:
    """Flat, textured walls along the layout's wall lines, all from floor to ceiling
    (a box), plus what to clear from the scan's own mesh: the wall planes and the
    room's outline polygon."""
    from shapely.geometry import LineString
    from shapely.ops import polygonize, unary_union

    points, colors = data["points"], data["colors"]
    z = points[:, 2]
    floor, ceiling = float(np.percentile(z, 1)), float(np.percentile(z, 99))
    walls = read_walls(layout)
    # The layout's own lines meet at the corners: they outline the room.
    polygons = list(polygonize(unary_union([LineString([a, b]) for a, b in walls])))
    room = max(polygons, key=lambda p: p.area) if polygons else None
    meshes, planes = [], []
    for a, b in walls:
        mesh, normal, offset = wall_mesh(a, b, points, colors, floor, ceiling, room)
        meshes.append(mesh)
        planes.append((a, b, normal, offset))
    # The scanned walls may sit a little off the layout's lines.
    reach = max((abs(o) for *_, o in planes), default=0.0)
    outline = room.buffer(reach) if room is not None else None
    return trimesh.util.concatenate(meshes), planes, outline


def clear_for_walls(mesh: o3d.geometry.TriangleMesh, planes: list, outline) -> o3d.geometry.TriangleMesh:
    """Removes the scan mesh's own wall surfaces (replaced by the layout walls)
    and everything outside the room."""
    import shapely

    v = np.asarray(mesh.vertices)
    drop = np.zeros(len(v), bool)
    for a, b, normal, offset in planes:
        along = b - a
        length = float(np.linalg.norm(along))
        u = (v[:, :2] - a) @ (along / length)
        d = (v[:, :2] - a) @ normal
        drop |= (np.abs(d - offset) < WALL_CLEAR_M) & (u > -WALL_CLEAR_M) & (u < length + WALL_CLEAR_M)
    if outline is not None:
        drop |= ~shapely.contains_xy(outline.buffer(OUTSIDE_M), v[:, 0], v[:, 1])
    mesh.remove_vertices_by_mask(drop)
    return clean(mesh)


# --- Objects ---------------------------------------------------------------------------


def _poisson_worker(points, normals, depth, out):
    cloud = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(points))
    cloud.normals = o3d.utility.Vector3dVector(normals)
    mesh, density = o3d.geometry.TriangleMesh.create_from_point_cloud_poisson(cloud, depth=depth, n_threads=4)
    np.savez(out, vertices=np.asarray(mesh.vertices), triangles=np.asarray(mesh.triangles),
             density=np.asarray(density))


def poisson(points: np.ndarray, normals: np.ndarray, depth: int) -> tuple[o3d.geometry.TriangleMesh, np.ndarray] | None:
    """Screened Poisson in a child process (PoissonRecon calls exit() on some inputs); None if it fails."""
    ctx = mp.get_context("spawn")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "mesh.npz"
        for d in (depth, depth - 1):
            proc = ctx.Process(target=_poisson_worker, args=(points, normals, d, str(out)))
            proc.start()
            proc.join()
            if proc.exitcode == 0 and out.is_file():
                r = np.load(out)
                mesh = o3d.geometry.TriangleMesh(o3d.utility.Vector3dVector(r["vertices"]),
                                                 o3d.utility.Vector3iVector(r["triangles"]))
                return mesh, r["density"]
    return None


def object_part_mesh(points: np.ndarray, normals: np.ndarray | None, colors: np.ndarray) -> trimesh.Trimesh:
    spacing = median_spacing(points)
    if normals is None:
        cloud = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(points))
        cloud.estimate_normals(o3d.geometry.KDTreeSearchParamHybrid(radius=spacing * 6, max_nn=40))
        cloud.orient_normals_consistent_tangent_plane(18)
        normals = np.asarray(cloud.normals)
    normals = normals / np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    extent = float(np.ptp(points, axis=0).max())
    # About one cell per 3 point spacings, within Poisson depth 6..9.
    depth = int(np.clip(np.ceil(np.log2(extent / (spacing * 3))), 6, 9))
    tree = cKDTree(points)
    mesh = None
    result = poisson(points, normals, depth)
    if result is not None:
        mesh, density = result
        mesh.remove_vertices_by_mask(density < np.quantile(density, 0.015))
        mesh = trim_to_discs(mesh, tree, disc_radius(points))
        # Thin panels (hard-surface doors, slats) lose their extent at coarse depths.
        if not len(mesh.triangles) or bbox_drift(np.asarray(mesh.vertices), points) > max(0.01, spacing * 3):
            mesh = None
    if mesh is None:
        # Planar, evenly sampled parts: connect the points directly.
        cloud = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(points))
        cloud.normals = o3d.utility.Vector3dVector(normals)
        mesh = ball_pivot(cloud, spacing)
    if len(mesh.triangles) > MAX_PART_FACES:
        mesh = clean(mesh.simplify_quadric_decimation(MAX_PART_FACES))
    if not len(mesh.triangles):
        raise RuntimeError("Poisson reconstruction produced no faces")
    return to_trimesh(mesh, vertex_colors(np.asarray(mesh.vertices), points, colors, tree))


def object_mesh(data: dict[str, np.ndarray]) -> dict[str, trimesh.Trimesh]:
    ids = data.get("object_id")
    if ids is None:
        ids = np.ones(len(data["points"]), np.uint32)
    groups = {}
    for oid in np.unique(ids):
        mask = ids == oid
        if mask.sum() < 50:
            continue
        normals = data["normals"][mask] if "normals" in data else None
        groups[f"object_{int(oid)}"] = object_part_mesh(data["points"][mask], normals, data["colors"][mask])
    return groups


# --- Output ----------------------------------------------------------------------------


def write_glb(groups: dict[str, trimesh.Trimesh], target: Path) -> None:
    scene = trimesh.Scene()
    for name, mesh in groups.items():
        scene.add_geometry(mesh, node_name=name, geom_name=name)
    target.write_bytes(scene.export(file_type="glb", include_normals=True))


def report(name: str, source: Path, target: Path, groups: dict[str, trimesh.Trimesh], start: float) -> None:
    verts = sum(len(m.vertices) for m in groups.values())
    faces = sum(len(m.faces) for m in groups.values())
    drift = bbox_drift(np.concatenate([m.vertices for m in groups.values()]), read_ply(source)["points"])
    print(f"{name:32s} {verts:>9,} verts {faces:>9,} faces  {target.stat().st_size / 1e6:6.1f} MB"
          f"  bbox drift {drift * 100:5.2f}  {', '.join(groups)}  ({time.time() - start:.1f} s)", flush=True)


def build_scene(scene_id: str, voxel: float | None, fill_holes: bool = False, walls: bool = True) -> None:
    source = SCENE_DIR / scene_id / f"{scene_id}.ply"
    target = SCENE_DIR / scene_id / f"{scene_id}.mesh.glb"
    start = time.time()
    data = read_ply(source)
    layout = find_layout(scene_id) if walls else None
    if walls and layout is None:
        print(f"{scene_id}: no SpatialLM layout.txt, walls stay as scanned", flush=True)
    # ~1 cm cells (Poisson depth 9 for a room-sized scan).
    voxel = voxel or 0.01
    groups = room_mesh(data, voxel, fill_holes, layout)
    write_glb(groups, target)
    report(scene_id, source, target, groups, start)


def build_object(dirname: str) -> None:
    source = OBJECT_DIR / dirname / "pointcloud.ply"
    target = OBJECT_DIR / dirname / "mesh.glb"
    start = time.time()
    groups = object_mesh(read_ply(source))
    write_glb(groups, target)
    report(dirname, source, target, groups, start)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scene", nargs="*", default=[], help="scene ids (scene/<id>/<id>.ply)")
    parser.add_argument("--object", nargs="*", default=[], help="object folders (object/<dir>/pointcloud.ply)")
    parser.add_argument("--all", action="store_true", help="every scene and object with a point cloud")
    parser.add_argument("--voxel", type=float, help="room voxel size in meters (default: 1 cm)")
    parser.add_argument("--no-layout-walls", action="store_true",
                        help="keep the scanned walls instead of flat walls along the SpatialLM layout")
    parser.add_argument("--fill-holes", action="store_true",
                        help=f"close holes up to {ROOM_HOLE_M * 100:.0f} cm in room meshes")
    args = parser.parse_args()

    scenes, objects = list(args.scene), list(args.object)
    if args.all:
        # Symlinked scenes (module_c_demo) resolve to their own PLY and are meshed like the others.
        scenes += sorted(p.name for p in SCENE_DIR.iterdir() if (p / f"{p.name}.ply").exists())
        objects += sorted(p.name for p in OBJECT_DIR.iterdir() if (p / "pointcloud.ply").is_file())
    if not scenes and not objects:
        parser.error("name a --scene or --object, or pass --all")

    failed = []
    for sid in dict.fromkeys(scenes):
        try:
            build_scene(sid, args.voxel, args.fill_holes, not args.no_layout_walls)
        except Exception as exc:  # keep going; report at the end
            failed.append(sid)
            print(f"{sid}: {exc}", file=sys.stderr)
    for name in dict.fromkeys(objects):
        try:
            build_object(name)
        except Exception as exc:
            failed.append(name)
            print(f"{name}: {exc}", file=sys.stderr)
    if failed:
        sys.exit(f"failed: {', '.join(failed)}")


if __name__ == "__main__":
    main()
