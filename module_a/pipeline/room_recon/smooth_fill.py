"""Close the holes still left in what is shown, with a smooth surface (Poisson reconstruction).

After fuse (small holes), plane_fill (floor, walls) and box_fill, some holes remain: on furniture,
at the foot of a partition, in a corner. They are closed for display with Poisson surface
reconstruction (Kazhdan et al. 2006), a standard method: one smooth surface is fitted through
all the points and their normals, and its parts lying inside a hole are kept. It is an
approximation that reads as a continuous surface, not a measurement, and is flagged as such.

How it works:
  - points: the fused surface (vertices and normals) and the floor / wall / furniture patches
    (their normals turned to agree with the fused surface beside them);
  - Poisson on a grid of camera height / 50 (~3 cm), solved with FFTs: the normals are spread
    onto the grid, and the indicator function whose gradient best matches them is found;
    its level at the points is the surface (marching cubes);
  - kept: only its faces inside a hole of what is shown. Each must be
      * off the shown surface (more than ~0.7 cm from it), and beside it rather than above or
        below it (the smooth surface runs a little off the measured one everywhere);
      * surrounded: in at least 6 of 8 directions along the face, the shown surface is met
        within 1 m (the open top of a wall, a room's edge are not holes: Poisson would close
        them with a lip);
      * part of a piece of at least 30 faces;
  - colour: the median of the nearest shown points;
  - last, gaps still seen through from above (a few cm beside a chair's or table's foot, where
    the smooth surface is pulled up by the furniture) and enclosed by shown surface, up to
    0.25 m2, are closed flat at the height and colour of the lowest surface around them; so is
    the floor under furniture whose side was not filmed (it shows through the open side): gaps
    in the floor layer enclosed (but for openings up to 10 cm) by floor, walls' and furniture's
    feet, up to 3 m2.

Output: holes/smooth_fill.ply (a coloured mesh, shown with the fused surface; yellow in 補上並標顏色),
and its surface sampled as points into holes/room_filled.ply (for SpatialLM) with `inferred` = 2,
so they can be told from measured points (0) and flat patches (1). The measured files are not changed.

Usage:
    python -m room_recon.smooth_fill --run D
"""
import argparse
import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import trimesh
from scipy import fft, ndimage
from scipy.spatial import cKDTree

GRID_REL = 1 / 50  # Poisson grid, in camera heights
REACH_M = 1.0  # a hole is closed when surface is met within this distance around it
MIN_DIRECTIONS = 6  # of 8
MIN_FACES = 30
SAMPLE_BLOCK = 1_000_000  # points sampled at a time (the sampler needs ~200 bytes for each)
RAY_BLOCK = 4096  # faces checked at a time for surrounding surface
TOP_GAP_M2 = 0.25  # gaps seen from above up to this size are closed flat (see top_gaps)
FLOOR_BAND_M = 0.04  # the floor layer: surface this close to z = 0
UNDER_M2 = 3.0  # floor gaps up to this size (under a bed) are closed
OUT = "smooth_fill.ply"
NONE = ".none"  # written beside OUT when there was nothing to close


def poisson(points, normals, h, pad=12):
    """Poisson surface (vertices, faces) of oriented points on a grid of spacing h."""
    from skimage.measure import marching_cubes

    lo = points.min(axis=0) - pad * h
    shape = np.ceil((points.max(axis=0) + pad * h - lo) / h).astype(int) + 1
    g = (points - lo) / h
    i0 = np.floor(g).astype(int)
    f = g - i0
    size = int(np.prod(shape))
    corners = []  # trilinear splat: each point's 8 grid cells and their weights
    for dx in (0, 1):
        for dy in (0, 1):
            for dz in (0, 1):
                w = (f[:, 0] if dx else 1 - f[:, 0]) * (f[:, 1] if dy else 1 - f[:, 1]) * (f[:, 2] if dz else 1 - f[:, 2])
                corners.append((np.ravel_multi_index((i0[:, 0] + dx, i0[:, 1] + dy, i0[:, 2] + dz), shape), w))
    # Single precision, real FFTs and one component at a time: a large room has some 40 million
    # cells, and whole grids in double precision took more memory than the host has.
    k = [np.fft.fftfreq(n).astype(np.float32) * np.float32(2 * np.pi) for n in shape[:2]]
    k.append(np.fft.rfftfreq(shape[2]).astype(np.float32) * np.float32(2 * np.pi))
    k = np.ix_(*k)
    chi = np.zeros((shape[0], shape[1], shape[2] // 2 + 1), np.complex64)
    for c in range(3):
        field = np.zeros(size, np.float32)
        for idx, w in corners:
            field += np.bincount(idx, w * normals[:, c], minlength=size)
        field = ndimage.gaussian_filter(field.reshape(shape), 1.0)
        part = fft.rfftn(field, workers=-1)
        del field
        part *= 1j * k[c]
        chi -= part
        del part
    del corners
    k2 = k[0] ** 2 + k[1] ** 2 + k[2] ** 2
    k2[0, 0, 0] = 1.0
    chi /= k2
    del k2
    chi = fft.irfftn(chi, s=tuple(shape), workers=-1, overwrite_x=True)
    iso = float(np.median(ndimage.map_coordinates(chi, g.T, order=1)))
    verts, faces, _, _ = marching_cubes(chi, iso)
    return verts * h + lo, faces, lo, shape


def sampled(mesh, spacing, seed):
    """Random points on mesh, one per spacing^2 on average, in blocks of (points, face indices)."""
    left = max(1, int(mesh.area / spacing ** 2))
    rng = np.random.default_rng(seed)
    while left:
        n = min(left, SAMPLE_BLOCK)
        p, fi = trimesh.sample.sample_surface(mesh, n, seed=int(rng.integers(2 ** 31)))
        yield p.astype(np.float32), fi
        left -= n


def lowest_per_cell(points, lo, r):
    """Of the points in each cell of a grid seen from above (origin lo, cells of size r), the index
    of the lowest."""
    ij = np.floor((points[:, :2] - lo) / r).astype(int)
    flat = np.ravel_multi_index(ij.T, tuple(ij.max(axis=0) + 1))
    order = np.lexsort((points[:, 2], flat))
    flat = flat[order]
    return order[np.r_[True, flat[1:] != flat[:-1]]]


def fill(mesh, patch_points, patch_normals, patch_colours, cam_h, top=None):
    """Faces of a Poisson surface that close holes in mesh + patches: a coloured trimesh or None."""
    per_m = cam_h / 1.4
    h = cam_h * GRID_REL
    P = np.asarray(mesh.vertices, np.float64)
    N = np.asarray(mesh.vertex_normals, np.float64)
    if len(patch_points):
        _, ii = cKDTree(P).query(patch_points, k=8)  # patches face the same way as the surface beside them
        flip = (patch_normals * N[ii].mean(axis=1)).sum(axis=1) < 0
        patch_normals = np.where(flip[:, None], -patch_normals, patch_normals)
    X = np.vstack([P, patch_points])
    verts, faces, lo, shape = poisson(X, np.vstack([N, patch_normals]), h)

    # What is shown, densely: a few points per cm2 of the fused surface, plus the patches.
    vcol = np.asarray(mesh.visual.vertex_colors)[:, :3]
    shown = np.vstack([*(p for p, _ in sampled(mesh, cam_h / 250, 0)), patch_points.astype(np.float32)])
    cols = np.vstack([vcol, patch_colours])
    cen = verts[faces].mean(axis=1)
    fn = np.cross(verts[faces[:, 1]] - verts[faces[:, 0]], verts[faces[:, 2]] - verts[faces[:, 0]])
    fl = np.linalg.norm(fn, axis=1)
    fn /= np.maximum(fl, 1e-12)[:, None]
    reach = REACH_M * per_m
    # Only faces within reach / 2 of the shown surface are used, so the search stops there: finding
    # the nearest of millions of points for the far ones took minutes. Beyond it: dist = inf.
    dist, near = cKDTree(shown).query(cen, distance_upper_bound=reach / 2, workers=-1)
    near[np.isinf(dist)] = 0  # no neighbour (index out of range); dist already rules these out
    top = np.percentile(X[:, 2], 99) if top is None else top
    cand = (fl > 0) & (dist > cam_h / 200) & (dist < reach / 2) & (cen[:, 2] < top) & (cen[:, 2] > -h)
    off = shown[near] - cen
    cand &= np.abs((off * fn).sum(axis=1)) < 0.6 * np.maximum(dist, 1e-12)  # beside, not over or under

    # Surrounded by shown surface along the face.
    occ = np.zeros(tuple(shape), bool)
    ij = np.floor((shown - lo) / h).astype(int)
    ok = np.all((ij >= 0) & (ij < shape), axis=1)
    occ[tuple(ij[ok].T)] = True
    occ = ndimage.binary_dilation(occ)
    idx = np.flatnonzero(cand)
    a = np.where(np.abs(fn[idx, 2:3]) < 0.9, [[0, 0, 1.0]], [[1.0, 0, 0]])
    t1 = np.cross(fn[idx], a)
    tl = np.linalg.norm(t1, axis=1)
    idx, t1 = idx[tl > 1e-6], t1[tl > 1e-6] / tl[tl > 1e-6, None]  # degenerate faces have no normal
    c, n = cen[idx], fn[idx]
    t2 = np.cross(n, t1)
    steps = np.arange(1.5, reach / h, 0.7) * h

    def directions_met(s):
        met = np.zeros(len(c[s]), int)
        for k in range(8):
            th = k * np.pi / 4
            d = np.cos(th) * t1[s] + np.sin(th) * t2[s]
            q = np.floor((c[s][:, None, :] + d[:, None, :] * steps[None, :, None] - lo) / h).astype(int)
            inside = np.all((q >= 0) & (q < shape), axis=2)
            q = np.clip(q, 0, shape - 1)
            met += (occ[q[..., 0], q[..., 1], q[..., 2]] & inside).any(axis=1)
        return met

    # In small blocks on all cores: numpy releases the GIL, and the blocks keep memory low.
    blocks = [slice(i, i + RAY_BLOCK) for i in range(0, len(idx), RAY_BLOCK)]
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        hits = np.concatenate([np.zeros(0, int), *pool.map(directions_met, blocks)])
    keep = np.zeros(len(faces), bool)
    keep[idx[hits >= MIN_DIRECTIONS]] = True
    out = None
    kept = np.flatnonzero(keep)
    if len(kept):
        sub = trimesh.Trimesh(verts, faces[kept], process=False)
        labels = trimesh.graph.connected_component_labels(sub.face_adjacency, len(sub.faces))
        big = np.bincount(labels)[labels] >= MIN_FACES
        if big.any():
            out = trimesh.Trimesh(verts, faces[kept[big]], process=False)
            out.remove_unreferenced_vertices()
            _, ii = cKDTree(np.vstack([P, patch_points])).query(out.vertices, k=8)
            col = np.median(cols[ii], axis=1).round().astype(np.uint8)
            out.visual.vertex_colors = np.column_stack([col, np.full(len(col), 255, np.uint8)])

    # Last, what still lets the background through seen from above: small gaps enclosed by
    # shown surface (beside a chair's or table's foot, where the smooth surface is pulled up by
    # the furniture) are closed flat at the height of the surface around them.
    # Sampled densely (8 points per cm2): sparser, cells of a covered surface came out empty by chance.
    # Only the lowest point of each cell is kept: a large room takes tens of millions of them.
    edge = np.vstack([P, patch_points, *([out.vertices] if out is not None else [])])[:, :2].min(axis=0)
    grid = edge - 2 * cam_h / 140, cam_h / 140  # 1 cm
    pts_top, cols_top = [patch_points], [patch_colours]

    def add_from_above(m, seed):
        face_cols = np.asarray(m.visual.vertex_colors)[:, :3][m.faces].mean(axis=1).round().astype(np.uint8)
        for p, fi in sampled(m, cam_h / 400, seed):
            first = lowest_per_cell(p, *grid)
            pts_top.append(p[first])
            cols_top.append(face_cols[fi[first]])

    del shown
    for m in [mesh] + ([out] if out is not None else []):
        add_from_above(m, 0)
    parts = [m for m in (out, top_gaps(np.vstack(pts_top), np.vstack(cols_top), cam_h, lo=grid[0])) if m is not None]
    # And the floor under furniture whose side was not filmed (a bed's, a cabinet's): seen
    # from above it is covered, but it shows through the open side. The floor runs on under it:
    # gaps in the floor layer (surface within 4 cm of z = 0, the gaps just closed included)
    # enclosed by floor, walls' feet and furniture's feet.
    for m in parts:
        add_from_above(m, 1)
    pts_top, cols_top = np.vstack(pts_top), np.vstack(cols_top)
    low = pts_top[:, 2] < FLOOR_BAND_M * per_m
    under = top_gaps(pts_top[low], cols_top[low], cam_h, max_area_m2=UNDER_M2, bridge_cm=10, lo=grid[0])
    if under is not None:
        parts.append(under)
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else trimesh.util.concatenate(parts)


def top_gaps(points, colours, cam_h, max_area_m2=TOP_GAP_M2, bridge_cm=0, lo=None):
    """Flat squares (a coloured trimesh, or None) over the gaps seen from above, on a 1 cm grid:
    cells with no point, enclosed by cells with points, in pieces up to max_area_m2; each at the
    height and colour of the lowest surface around it."""
    r = cam_h / 140  # 1 cm
    lo = points[:, :2].min(axis=0) - 2 * r if lo is None else lo  # below every point by 2 cells
    ij = np.floor((points[:, :2] - lo) / r).astype(int)
    shape = tuple(ij.max(axis=0) + 3)
    flat = np.ravel_multi_index(ij.T, shape)
    first = lowest_per_cell(points, lo, r)
    covered = np.zeros(shape, bool)
    low_z = np.zeros(shape)
    low_col = np.zeros(shape + (3,))
    cells = np.unravel_index(flat[first], shape)
    covered[cells] = True
    low_z[cells] = points[first, 2]
    low_col[cells] = colours[first]
    closed = covered
    if bridge_cm:  # enclosed but for openings up to this wide (a wall's foot with a few gaps)
        pad = bridge_cm + 1
        closed = ndimage.binary_closing(np.pad(covered, pad), structure=np.ones((3, 3), bool),
                                        iterations=bridge_cm // 2)[pad:-pad, pad:-pad] | covered
    gaps = ndimage.binary_fill_holes(closed) & ~covered
    labels, n = ndimage.label(gaps)
    if not n:
        return None
    sizes = np.bincount(labels.ravel())
    quads, qcol = [], []
    for k, sl in enumerate(ndimage.find_objects(labels), start=1):
        if sizes[k] < 3 or sizes[k] * r * r > max_area_m2 * (cam_h / 1.4) ** 2:  # 1-2 cm2: not visible
            continue
        sl = tuple(slice(max(a.start - 2, 0), a.stop + 2) for a in sl)
        blob = labels[sl] == k
        ring = ndimage.binary_dilation(blob, iterations=2) & covered[sl]
        if not ring.any():
            continue
        z = float(np.median(low_z[sl][ring]))
        col = np.median(low_col[sl][ring], axis=0)
        cells = np.argwhere(blob) + np.array([sl[0].start, sl[1].start])
        x0, y0 = lo[0] + cells[:, 0] * r, lo[1] + cells[:, 1] * r
        zz = np.full(len(cells), z)
        quads.append(np.stack([np.stack([x0, y0, zz], 1), np.stack([x0 + r, y0, zz], 1),
                               np.stack([x0 + r, y0 + r, zz], 1), np.stack([x0, y0 + r, zz], 1)], 1))
        qcol.append(np.repeat(col[None], len(cells), 0))
    if not quads:
        return None
    quads = np.vstack(quads)
    base = 4 * np.arange(len(quads))[:, None]
    faces = (base[:, None, :] + np.array([[0, 1, 2], [0, 2, 3]])[None]).reshape(-1, 3)  # facing up
    vc = np.repeat(np.vstack(qcol).round().astype(np.uint8), 4, axis=0)
    return trimesh.Trimesh(quads.reshape(-1, 3), faces, vertex_colors=np.column_stack([vc, np.full(len(vc), 255, np.uint8)]),
                           process=False)


def run(run_dir, cam_h, log=print):
    """Close the holes left in run_dir's fused surface + patches; writes holes/smooth_fill.ply.
    Returns the number of faces added."""
    from room_recon import fuse
    from room_recon.plane_fill import to_points

    path = os.path.join(run_dir, "holes", OUT)
    for old in (path, path + NONE):
        if os.path.exists(old):
            os.remove(old)
    mesh = fuse.load_mesh(run_dir)
    if mesh is None or not len(mesh.faces):
        open(path + NONE, "w").close()
        return 0
    planes = os.path.join(run_dir, "holes", "planes.npz")
    pp, pn, pc = np.zeros((0, 3)), np.zeros((0, 3)), np.zeros((0, 3), np.uint8)
    if os.path.exists(planes):
        d = np.load(planes)
        if len(d["corners"]):
            cor = d["corners"]
            pp, pc = to_points(cor, d["colours"], cam_h / 70)
            nrm = np.cross(cor[:, 1] - cor[:, 0], cor[:, 3] - cor[:, 0])
            nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12)
            pn = np.repeat(nrm, len(pp) // len(cor), axis=0)
    out = fill(mesh, pp, pn, pc, cam_h)
    _to_filled_cloud(run_dir, out, cam_h / 70)
    if out is None:
        open(path + NONE, "w").close()  # done, nothing to add
        log("Smooth fill: no holes left to close")
        return 0
    out.export(path)
    log(f"Smooth fill: {len(out.faces):,} faces close the remaining holes -> holes/{OUT}")
    return int(len(out.faces))


def _to_filled_cloud(run_dir, out, spacing):
    """Replace the smooth-fill points of holes/room_filled.ply with points sampled on out (or none)."""
    from room_recon.plane_fill import SMOOTH, read_ply, write_ply

    path = os.path.join(run_dir, "holes", "room_filled.ply")
    if not os.path.exists(path):
        return
    pts, cols, flag = read_ply(path, raw=True)
    keep = flag != SMOOTH  # from an earlier run of this step
    pts, cols, flag = pts[keep], cols[keep], flag[keep]
    if out is not None:
        n = max(1, int(out.area / spacing ** 2))  # as dense as the patches
        sp, fi = trimesh.sample.sample_surface(out, n, seed=0)
        sc = np.asarray(out.visual.vertex_colors)[:, :3][out.faces[fi]].mean(axis=1).round().astype(np.uint8)
        pts, cols = np.vstack([pts, sp.astype(np.float32)]), np.vstack([cols, sc])
        flag = np.r_[flag, np.full(len(sp), SMOOTH, np.uint8)]
    write_ply(path, pts, cols, flag)


def cam_height(clean):
    """Camera height as fill_holes.analyse takes it: from the original video's frames."""
    from room_recon.fill_holes import camera_centers, is_video_frame

    z = camera_centers(clean["extrinsic"].astype(np.float64))[:, 2]
    orig = np.array([is_video_frame(os.path.basename(str(p))) for p in clean["image_paths"]], bool) \
        if "image_paths" in clean else np.ones(len(z), bool)
    return float(np.median(z[orig] if orig.any() else z))


def done(run_dir):
    path = os.path.join(run_dir, "holes", OUT)
    return os.path.exists(path) or os.path.exists(path + NONE)


def load_mesh(run_dir):
    path = os.path.join(run_dir, "holes", OUT)
    return trimesh.load(path, process=False) if os.path.exists(path) else None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True, help="Run folder (fused/ and holes/planes.npz)")
    args = ap.parse_args()
    from room_recon.fill_holes import load_clean

    from room_recon.export import refresh_filled

    clean = load_clean(args.run)
    run(args.run, cam_height(clean))
    refresh_filled(args.run, zips=True)  # the hand-off files of a run exported before


if __name__ == "__main__":
    main()
