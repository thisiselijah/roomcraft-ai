"""Patch holes on the floor and walls with flat, coloured squares.

Floors and walls are flat, so a hole there can be closed by extending the plane: this is
inferred from the room's structure, not invented. Holes on furniture are left alone (only
filming can fill those; see fill_holes).

How it works (input: clean_walls output and a fill_holes analysis of it):
  - every hole voxel on the floor layer becomes a square at z = 0;
  - the walls are completed along the room's outline, from the floor up to one height
    (wall_fill: wall bases behind furniture, ragged tops, holes);
  - each square takes the median colour of the nearest points seen on the same plane, fading
    to the plane's overall colour further from them.

Outputs (in D/holes/):
  planes.npz                 the squares (corners, colours, surface names), drawn as a mesh in the GUI
  room_filled.ply            room_clean.ply plus the squares sampled as points (as dense as it), in
                             one cloud for SpatialLM; field `inferred`: 0 = measured, 1 = plane fill
                             (and closed small holes), 2 = smooth fill (added by smooth_fill)
The measured cloud (clean/room_clean.ply) is never changed, so other modules can still tell
real data from inferred data. A door or window that was never filmed is
patched as wall: check the red/orange markers in the 3D view when that matters.

Usage:
    python -m room_recon.plane_fill --run D      # needs D/clean/clean.npz; writes D/holes/planes.npz, room_filled.ply
"""
import argparse
import os

import numpy as np
import trimesh
from scipy.spatial import cKDTree

from room_recon.fill_holes import SIDES, analyse

DEFAULT_COLOUR = np.array([170, 170, 170], np.uint8)


def _plane_colours(points, colours, on_plane, query_uv, axes, voxel, k=12):
    """Colour per query (u, v): the median of the nearest seen points on the plane, fading to
    the plane's overall median colour with distance.

    Copying the nearest colour far into a hole smears whatever lies at its edge (a rug, a
    poster) across it; far from seen points the plane's typical colour is the safer guess.
    """
    if on_plane.sum() < k:
        return np.repeat(DEFAULT_COLOUR[None], len(query_uv), 0)
    seen = colours[on_plane].astype(np.float64)
    dist, idx = cKDTree(points[on_plane][:, axes]).query(query_uv, k=k)
    near = np.median(seen[idx], axis=1)
    overall = np.median(seen, axis=0)
    w = np.clip((dist.mean(axis=1) - 1.5 * voxel) / (3.0 * voxel), 0.0, 1.0)[:, None]
    return ((1 - w) * near + w * overall).round().astype(np.uint8)


def _framed(hole2d, measured2d, min_share=0.3, min_width=1):
    """Keep the connected pieces of hole2d whose border is at least min_share measured surface
    on the same plane (measured2d). A hole in a wall or floor is framed by that surface; a piece
    with nothing measured around it lies where the plane was assumed but the room is not (the
    box between the walls is not the room's shape), and patching it left squares in mid-air."""
    from scipy import ndimage

    labels, n = ndimage.label(hole2d, structure=np.ones((3, 3), bool))
    if not n:
        return hole2d
    ring_all = ndimage.binary_dilation(hole2d, structure=np.ones((3, 3), bool)) & ~hole2d
    keep = np.zeros(n + 1, bool)
    near = ndimage.maximum_filter(labels, size=3)  # each border cell's piece (pieces do not touch)
    border = np.bincount(near[ring_all], minlength=n + 1)
    framed = np.bincount(near[ring_all & measured2d], minlength=n + 1)
    keep[1:] = framed[1:] >= min_share * np.maximum(border[1:], 1)
    if min_width > 1:  # a sliver one cell wide along the first axis: where a wall ends, not a hole
        for k, sl in enumerate(ndimage.find_objects(labels), start=1):
            if sl is not None and sl[0].stop - sl[0].start < min_width:
                keep[k] = False
    return keep[labels] & hole2d


def _measured(pts, axes, lo, v, shape):
    """2D occupancy (cells of the grid on the plane's axes) of measured points."""
    out = np.zeros(shape, bool)
    ij = np.floor((pts[:, axes] - lo[axes]) / v).astype(int)
    ok = np.all((ij >= 0) & (ij < np.array(shape)), axis=1)
    out[tuple(ij[ok].T)] = True
    return out


def patches(clean, analysis, surface=None):
    """Squares for the floor and wall holes: corners (n, 4, 3), colours (n, 3), surface names (n,).

    surface: points of the surface shown to the user (fused), see wall_fill.patches."""
    grid, v = analysis["grid"], analysis["voxel"]
    room_hole = analysis["room_hole"]
    pts = clean["world_points"].astype(np.float64)
    cols = clean["colors"]
    tol = 0.25 * v  # tight, so wall bases and furniture feet do not count as floor (and vice versa)
    near_wall = np.zeros(len(pts), bool)
    for name, axis, _ in SIDES:
        if analysis["walls"][name] is not None:
            near_wall |= np.abs(pts[:, axis] - analysis["walls"][name]) < v
    corners, colours, names = [], [], []

    # Floor: hole voxels in the bottom layer, squares at z = 0.
    on_floor = (np.abs(pts[:, 2]) < 0.5 * v)
    floor_hole = room_hole[:, :, 0].copy()
    if "footprint" in analysis:
        occ, free = analysis["occupied"], analysis["free"]
        bottom = ~occ[:, :, 0] & ~free[:, :, 0]
        # The floor runs on under furniture, inside the room's outline: where a camera saw into
        # the space just above the floor (under a table or chair), and one cell (about 7 cm) in
        # from the floor seen around furniture, so a bed or sofa meets the floor without a gap
        # at its foot (seen from above, the gap reads as a hole). Deeper under a sofa or bed
        # nothing can be seen; patching there only adds points.
        from scipy import ndimage

        edge = 1
        open_below = free[:, :, 1:4].any(axis=2)
        floor_seen = occ[:, :, 0] | open_below | room_hole[:, :, 0]
        near_seen = ndimage.binary_dilation(floor_seen, structure=np.ones((3, 3), bool), iterations=edge)
        floor_hole |= analysis["footprint"] & bottom & (open_below | near_seen)
    for name, axis, high in SIDES:  # the outer cells on a wall's side are the wall, not floor
        if analysis["walls"][name] is not None:
            edge = [slice(None)] * 2
            edge[axis] = -1 if high else 0
            floor_hole[tuple(edge)] = False
    floor2d = _framed(floor_hole, _measured(pts[on_floor], [0, 1], grid.lo, v, grid.shape[:2])
                      | analysis["occupied"][:, :, 1:].any(axis=2))  # furniture standing on it frames it too
    ij = np.argwhere(floor2d)
    if len(ij):
        x0 = grid.lo[0] + ij[:, 0] * v
        y0 = grid.lo[1] + ij[:, 1] * v
        z = np.zeros(len(ij))
        c = np.stack([np.stack([x0, y0, z], 1), np.stack([x0 + v, y0, z], 1),
                      np.stack([x0 + v, y0 + v, z], 1), np.stack([x0, y0 + v, z], 1)], 1)
        uv = np.stack([x0 + v / 2, y0 + v / 2], 1)
        corners.append(c)
        # Floor colour only from floor points with nothing standing on them: the foot of a sofa
        # lies at z = 0 too, and coloured the floor under its edge like the sofa.
        on_floor_col = (np.abs(pts[:, 2]) < tol) & ~near_wall
        cell = np.floor((pts[:, :2] - grid.lo[:2]) / v).astype(int)
        inb = np.all((cell >= 0) & (cell < np.array(grid.shape[:2])), axis=1)
        standing = np.zeros(len(pts), bool)
        standing[inb] = analysis["occupied"][:, :, 1:3].any(axis=2)[cell[inb, 0], cell[inb, 1]]
        if (on_floor_col & ~standing).sum() >= 12:
            on_floor_col &= ~standing
        colours.append(_plane_colours(pts, cols, on_floor_col, uv, [0, 1], v))
        names += ["floor"] * len(ij)

    # Walls: completed along the room's outline, from the floor up to one height (wall_fill).
    from room_recon import wall_fill

    wc, wcol, wn = wall_fill.patches(clean, analysis, surface)
    if len(wc):
        corners.append(wc)
        colours.append(wcol)
        names += list(wn)

    if not corners:
        return np.zeros((0, 4, 3)), np.zeros((0, 3), np.uint8), np.array([], str)
    return np.vstack(corners), np.vstack(colours), np.array(names)


def to_mesh(corners, colours):
    """Two-sided triangle mesh of the squares, coloured per square."""
    if not len(corners):
        return None
    n = len(corners)
    verts = corners.reshape(-1, 3)
    base = 4 * np.arange(n)[:, None]
    quad = np.array([[0, 1, 2], [0, 2, 3], [2, 1, 0], [3, 2, 0]])  # front and back faces
    faces = (base[:, None, :] + quad[None]).reshape(-1, 3)
    face_cols = np.repeat(np.column_stack([colours, np.full(n, 255, np.uint8)]), 4, axis=0)
    return trimesh.Trimesh(verts, faces, face_colors=face_cols, process=False)


def to_points(corners, colours, spacing):
    """Sample each square on a regular grid with about `spacing` between points (cell centres)."""
    if not len(corners):
        return np.zeros((0, 3)), np.zeros((0, 3), np.uint8)
    side = np.linalg.norm(corners[0, 1] - corners[0, 0])
    m = max(1, int(np.ceil(side / spacing - 1e-6)))  # never sparser than the measured cloud
    a = (np.arange(m) + 0.5) / m
    u, w = [g.ravel() for g in np.meshgrid(a, a, indexing="ij")]  # (m*m,)
    o, e1, e2 = corners[:, 0], corners[:, 1] - corners[:, 0], corners[:, 3] - corners[:, 0]
    pts = o[:, None] + u[None, :, None] * e1[:, None] + w[None, :, None] * e2[:, None]
    return pts.reshape(-1, 3), np.repeat(colours, m * m, axis=0)


PLY_DTYPE = [("x", "<f4"), ("y", "<f4"), ("z", "<f4"), ("red", "u1"), ("green", "u1"), ("blue", "u1"),
             ("inferred", "u1")]


def write_ply(path, points, colours, inferred):
    """Binary PLY with x y z, red green blue and an `inferred` flag per point."""
    n = len(points)
    rec = np.empty(n, dtype=PLY_DTYPE)
    rec["x"], rec["y"], rec["z"] = points.T.astype(np.float32)
    rec["red"], rec["green"], rec["blue"] = colours.T
    rec["inferred"] = inferred
    header = ("ply\nformat binary_little_endian 1.0\n"
              f"element vertex {n}\n"
              "property float x\nproperty float y\nproperty float z\n"
              "property uchar red\nproperty uchar green\nproperty uchar blue\n"
              "property uchar inferred\nend_header\n")
    with open(path, "wb") as f:
        f.write(header.encode())
        f.write(rec.tobytes())


def run(run_dir, log=print, clean=None, analysis=None):
    """Patch floor and wall holes of a run; writes run_dir/holes/planes.npz and room_filled.ply.

    clean and analysis can be passed in (from fill_holes.inspect) to skip recomputing them.
    """
    if clean is None:
        from room_recon.clean_walls import load

        clean = load(os.path.join(run_dir, "clean", "clean.npz"))
    if analysis is None:
        analysis = analyse(clean)
    # Measured points: the fused surface (one layer per surface, see fuse.py) when there is one,
    # else the downsampled cleaned cloud. Patches are sampled at camera height / 50.
    fused = os.path.join(run_dir, "fused", "room_fused.ply")
    if os.path.exists(fused):
        real_pts, real_cols, real_inferred = read_ply(fused)  # small closed holes are already flagged
        real_pts = real_pts.astype(np.float64)
    else:
        real = trimesh.load(os.path.join(run_dir, "clean", "room_clean.ply"))
        real_pts = np.asarray(real.vertices, np.float64)
        real_cols = np.asarray(real.colors)[:, :3].astype(np.uint8)
        real_inferred = np.zeros(len(real_pts), bool)
    corners, colours, names = patches(clean, analysis, real_pts if os.path.exists(fused) else None)
    from room_recon import box_fill

    bc, bcol, bn = box_fill.patches(clean, analysis)
    if len(bc):
        corners, colours, names = np.vstack([corners, bc]), np.vstack([colours, bcol]), np.r_[names, bn]
    out = os.path.join(run_dir, "holes")
    os.makedirs(out, exist_ok=True)
    np.savez(os.path.join(out, "planes.npz"), corners=corners, colours=colours, names=names)
    fill_pts, fill_cols = to_points(corners, colours, spacing=analysis["cam_h"] / 70)
    all_pts = np.vstack([real_pts, fill_pts])
    all_cols = np.vstack([real_cols, fill_cols])
    inferred = np.r_[real_inferred.astype(np.uint8), np.ones(len(fill_pts), np.uint8)]
    write_ply(os.path.join(out, "room_filled.ply"), all_pts, all_cols, inferred)
    log(f"Plane points: {len(fill_pts):,} added to {len(real_pts):,} measured -> holes/room_filled.ply")
    kind = np.array([n if not n.startswith("furniture") else "furniture" for n in names])
    counts = {n: int((kind == n).sum()) for n in np.unique(kind)} if len(kind) else {}
    log(f"Plane patches: {len(corners)} squares ({counts or 'none'})")
    return {"patches": len(corners), "by_surface": counts, "walls_found": analysis["walls_found"],
            "points_added": int(len(fill_pts)), "points_measured": int(len(real_pts))}


# Values of the `inferred` field.
MEASURED, PATCH, SMOOTH = 0, 1, 2  # measured; plane patch or hole closed from its rim; Poisson approximation


def read_ply(path, raw=False):
    """Read a PLY written by write_ply: points (n, 3), colours (n, 3), inferred (n,) bool
    (with raw, the field's values: MEASURED, PATCH or SMOOTH)."""
    with open(path, "rb") as f:
        n = None
        while True:
            line = f.readline().decode().strip()
            if line.startswith("element vertex"):
                n = int(line.split()[-1])
            if line == "end_header":
                break
        rec = np.frombuffer(f.read(), dtype=PLY_DTYPE, count=n)
    pts = np.stack([rec["x"], rec["y"], rec["z"]], 1)
    cols = np.stack([rec["red"], rec["green"], rec["blue"]], 1)
    return pts, cols, (rec["inferred"].copy() if raw else rec["inferred"].astype(bool))


def load_points(run_dir):
    """Inferred points of a run (read back from room_filled.ply) as (points, colours, on_plane),
    or None. on_plane tells the floor/wall patches (written after the fused surface's points)
    from the fused surface's closed small holes."""
    path = os.path.join(run_dir, "holes", "room_filled.ply")
    if not os.path.exists(path):
        return None
    pts, cols, flag = read_ply(path, raw=True)
    inferred = flag != MEASURED
    fused = os.path.join(run_dir, "fused", "room_fused.ply")
    n_real = _vertex_count(fused) if os.path.exists(fused) else int((~inferred).sum())
    on_plane = (np.arange(len(pts)) >= n_real) & (flag == PATCH)  # smooth fill: like closed holes
    return pts[inferred], cols[inferred], on_plane[inferred]


def _vertex_count(path):
    with open(path, "rb") as f:
        for line in f:
            if line.startswith(b"element vertex"):
                return int(line.split()[-1])
    return 0


def load_mesh(run_dir):
    path = os.path.join(run_dir, "holes", "planes.npz")
    if not os.path.exists(path):
        return None
    d = np.load(path)
    return to_mesh(d["corners"], d["colours"])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True, help="Folder with clean/clean.npz")
    run(ap.parse_args().run)


if __name__ == "__main__":
    main()
