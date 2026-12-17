"""Close small holes in the fused surface (a few cm to a few tens of cm across), so a desk top or
a cabinet side does not look torn. No model is involved: the hole's rim is known, so it is
closed towards its centre and coloured with the rim's colours, as scanning software does.

Holes at most `max_size` across (the largest distance between two rim points; about 25 cm by
default) are closed, and flat ones (floor, wall, desk top: the rim lies on a plane) up to
`max_flat_size` (about 1.2 m). The rim's length is no measure: it follows triangle edges in a
staircase and comes out 30-40 % longer than the hole. Larger or uneven openings, and the open
border of the room or of a piece of surface, are left alone: something may really be missing there (a chair that was never filmed), which is for
re-filming, not guessing.

The new vertices are flagged (`inferred`), like the floor/wall patches of plane_fill, so other
modules can tell them from measured points.
"""
import numpy as np
import trimesh


def boundary_loops(faces):
    """Closed loops of boundary edges, each as an array of vertex ids in the faces' winding.

    Every boundary edge is used once. Where a rim passes through a vertex twice (two holes
    touching at a corner), the walk is cut into simple loops; skipping such rims left 40 % of
    the boundary of a real fused room untraced."""
    directed = faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
    und = np.sort(directed, axis=1)
    _, inv, counts = np.unique(und, axis=0, return_inverse=True, return_counts=True)
    b = directed[counts[inv.ravel()] == 1]  # edges with one face: the boundary, as the face runs it
    out = {}
    for a, c in b.tolist():
        out.setdefault(a, []).append(c)
    loops = []
    for start in list(out):
        while out.get(start):
            path, pos, v = [start], {start: 0}, start
            while out.get(v):
                w = out[v].pop()
                if w in pos:  # back on the walk: cut off the loop it closes
                    i = pos[w]
                    if len(path) - i >= 3:
                        loops.append(np.array(path[i:]))
                    for x in path[i + 1:]:
                        del pos[x]
                    path, v = path[:i + 1], w
                    if len(path) == 1 and not out.get(v):
                        break
                else:
                    pos[w] = len(path)
                    path.append(w)
                    v = w
    return loops


def _faces_by_vertex(F, n_vertices):
    """(order, start): the faces using vertex v are order[start[v]:start[v + 1]]. Built once, so
    that a rim's faces are looked up instead of searching all faces for every rim."""
    corners = F.ravel()
    start = np.r_[0, np.cumsum(np.bincount(corners, minlength=n_vertices))]
    return np.argsort(corners, kind="stable") // 3, start


def _is_hole(V, F, loop, by_vertex):
    """A rim runs against the winding of the surface around it for a hole, with it for the
    outer edge of a piece of surface (which must not be capped)."""
    P = V[loop]
    area = np.cross(P - P.mean(0), np.roll(P, -1, axis=0) - P.mean(0)).sum(axis=0)
    order, start = by_vertex
    on_rim = np.unique(np.concatenate([order[start[v]:start[v + 1]] for v in loop]))
    tri = V[F[on_rim]]
    normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]).sum(axis=0)
    return float(area @ normal) < 0


def _flatness(P):
    """RMS distance of rim points from their best plane."""
    q = P - P.mean(axis=0)
    return float(np.linalg.svd(q, compute_uv=False)[2] / np.sqrt(len(P)))


def _covered(P, tree, V, layer, side, min_share=0.2):
    """True when a surface already lies over or under the cap of the rim P: at least min_share of
    points across the cap have a vertex within `layer` along the cap's normal (more than `side`
    from the cap's plane, so not the rim itself) and within `side` sideways. Such an opening is
    a step between two layers, not a hole, and a cap would be a third layer."""
    centre = P.mean(axis=0)
    normal = np.linalg.svd(P - centre, full_matrices=False)[2][2]
    probe = np.vstack([centre + f * (P[:: max(1, len(P) // 24)] - centre) for f in (0.0, 0.35, 0.7)])
    hits = 0
    for p, ix in zip(probe, tree.query_ball_point(probe, r=np.hypot(layer, side))):
        if not ix:
            continue
        diff = V[ix] - p
        off = diff @ normal
        lat = np.linalg.norm(diff - off[:, None] * normal, axis=1)
        hits += bool(np.any((np.abs(off) > side) & (np.abs(off) < layer) & (lat < side)))
    return hits >= min_share * len(probe)


def _mirrored_colours(pts, rim, tree, C, fallback, reach):
    """Colours for cap points continued from the surface around the hole: each point takes the
    colour of the measured surface at its mirror image across the nearest rim point (as images
    are padded by reflection at their border), so a floor's grain or a rug's pattern runs on
    into the hole instead of fading to one flat average. Points whose mirror image falls on no
    measured surface keep `fallback`. Frames that did film the spot override this later
    (fuse.colour_from_best_view)."""
    from scipy.spatial import cKDTree

    _, j = cKDTree(rim).query(pts)
    src = 2 * rim[j] - pts
    d, i = tree.query(src, distance_upper_bound=max(0.25 * reach, 1e-9))
    ok = np.isfinite(d)
    out = fallback.copy()
    out[ok] = C[i[ok]]
    return out


def _stitch(outer, t_out, inner, t_in):
    """Triangles between two closed rings of different point counts, both in the rim's order
    (t = position along it, 0..1): walk both rings, each step advancing the one whose next point
    comes first. Winding as the faces next to the rim (against its direction)."""
    na, nb = len(outer), len(inner)
    ta, tb = np.r_[t_out, 1.0], np.r_[t_in, 1.0]
    i = j = 0
    tris = []
    while i < na or j < nb:
        if j >= nb or (i < na and ta[i + 1] <= tb[j + 1]):
            tris.append((outer[(i + 1) % na], outer[i], inner[j % nb]))
            i += 1
        else:
            tris.append((outer[i % na], inner[j], inner[(j + 1) % nb]))
            j += 1
    return np.array(tris)


def _best_shift(rim, tree, V, C, reach, n_dir=16):
    """The shift in the hole's plane that best copies the surface around the hole onto itself:
    the band of measured points around the rim, moved by it, must land on measured points of the
    same colour (shift-map texture filling, as image editors fill a hole from a shifted copy of
    its surroundings). For tiles or stripes this finds a whole number of periods, so the pattern
    runs on in phase. Returns (shift (3,), match tolerance) or None."""
    centre = rim.mean(axis=0)
    _, _, axes = np.linalg.svd(rim - centre, full_matrices=False)
    e1, e2 = axes[0], axes[1]
    band = np.unique(np.concatenate(tree.query_ball_point(rim, r=0.3 * reach)))
    if len(band) < 10:
        return None
    band = band[:: max(1, len(band) // 400)]
    B, CB = V[band], C[band]
    step = np.median(np.linalg.norm(np.roll(rim, -1, axis=0) - rim, axis=1))
    tol = max(0.08 * reach, 2 * step)  # at least two point spacings, or small holes match nothing
    best, best_score = None, np.inf
    for length in reach * np.linspace(1.2, 3.0, 10):
        for a in np.arange(n_dir) * 2 * np.pi / n_dir:
            t = length * (np.cos(a) * e1 + np.sin(a) * e2)
            d, i = tree.query(rim + t, distance_upper_bound=tol)
            if np.mean(np.isfinite(d)) < 0.7:  # the copy must come from measured surface
                continue
            d, i = tree.query(B + t, distance_upper_bound=tol)
            ok = np.isfinite(d)
            if ok.mean() < 0.6:
                continue
            score = np.abs(C[i[ok]] - CB[ok]).mean()
            if score < best_score:
                best, best_score = t, score
    return (best, tol) if best is not None else None


def _shifted_colours(pts, shift, tree, C, fallback, reach):
    """Colours of the measured surface at pts + shift; points that land on none keep fallback."""
    if shift is None:
        return fallback
    shift, tol = shift
    d, i = tree.query(pts + shift, distance_upper_bound=tol)
    ok = np.isfinite(d)
    out = fallback.copy()
    out[ok] = C[i[ok]]
    return out


def _relax(X, faces, base, loop, rim, iters=15, step=0.5):
    """Even out the cap's inner points: each moves halfway to the mean of its neighbours, the rim
    held fixed (umbrella smoothing). The rings shrink towards one centre and leave radial lines
    and a crowded middle; relaxed, the points spread into an even net, and a curved rim gives a
    smoothly curved cap. X: cap points (ids base..), faces may also use the rim's vertex ids."""
    from scipy.sparse import coo_matrix

    m = len(loop)
    local = {int(g): i for i, g in enumerate(loop)}
    f = faces.copy()
    inner = f >= base
    f[inner] = f[inner] - base + m
    f[~inner] = np.vectorize(local.__getitem__)(f[~inner]) if (~inner).any() else f[~inner]
    e = np.vstack([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    e = np.vstack([e, e[:, ::-1]])
    n = m + len(X)
    A = coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(n, n)).tocsr()
    A.data[:] = 1.0  # duplicate edges count once
    deg = np.asarray(A.sum(axis=1)).ravel()
    Y = np.vstack([rim, X])
    for _ in range(iters):
        mean = (A @ Y) / np.maximum(deg, 1)[:, None]
        Y[m:] += step * (mean[m:] - Y[m:])
    return Y[m:]


def fill_small_holes(mesh, max_size, rings=2, max_flat_size=None, flat_rms=None, spacing=None, layer=None):
    """Close holes at most max_size across (model units), and flat holes (rim within flat_rms of
    a plane: floor, wall, desk top) up to max_flat_size. With spacing (the surface's vertex
    spacing), the rings are that far apart, so a patch is as dense as the surface around it
    (two rings in a 1 m hole read as a few scattered dots in the point view). With layer (model
    units, about 15 cm), holes with a surface already over or under them are left open
    (_covered): capping them stacked a second layer over the floor after re-films. Returns (new mesh, bool mask of vertices
    that were added, number of holes closed)."""
    V = np.asarray(mesh.vertices, np.float64)
    F = np.asarray(mesh.faces)
    C = np.asarray(mesh.visual.vertex_colors)[:, :3].astype(np.float64)
    limit = max(max_size, max_flat_size or 0)
    from scipy.spatial import cKDTree

    tree = cKDTree(V)
    by_vertex = _faces_by_vertex(F, len(V))
    new_v, new_c, new_f = [], [], []
    n_v = len(V)
    closed = 0
    for loop in boundary_loops(F):
        P = V[loop]
        if np.ptp(P, axis=0).max() > limit:  # cheap reject before the exact size
            continue
        size = np.linalg.norm(P[:, None] - P[None], axis=-1).max() if len(P) < 1500 else limit + 1
        if size > limit:
            continue
        if size > max_size and (flat_rms is None or _flatness(P) > flat_rms):
            continue
        if not _is_hole(V, F, loop, by_vertex):
            continue
        if layer is not None and _covered(P, tree, V, layer, max(2 * (spacing or 0), 0.15 * layer)):
            continue
        centre = P.mean(axis=0)
        reach = np.linalg.norm(P - centre, axis=1).max()
        k_rings = max(rings, int(np.ceil(reach / spacing)) - 1) if spacing else \
            (rings if size <= max_size else max(rings, int(np.ceil(rings * size / max_size))))
        colour = C[loop].mean(axis=0)
        # Rings shrinking towards the centre, then a fan; faces run against the rim's direction
        # so their winding matches the faces next to them. Each ring has as many points as its
        # length needs (fewer towards the centre), so the cap is as evenly spaced as the surface
        # around it; equal counts made radial spokes, crowded at the centre and sparse at the rim.
        seg = np.linalg.norm(np.roll(P, -1, axis=0) - P, axis=1)
        t_rim = np.r_[0.0, np.cumsum(seg)[:-1]] / max(seg.sum(), 1e-12)  # arc-length position
        prev, prev_t = loop, t_rim
        base = n_v
        cap_v, cap_fb, cap_f = [], [], []
        for k in range(1, k_rings + 1):
            f = 1 - k / (k_rings + 1)
            n_k = max(3, int(round(len(loop) * f)))
            pick = np.unique(np.searchsorted(t_rim, np.arange(n_k) / n_k))
            pick = pick[pick < len(loop)]
            if len(pick) < 3:  # a short or uneven rim: spread by index instead
                pick = np.unique(np.arange(n_k) * len(loop) // n_k)
            ids = np.arange(n_v, n_v + len(pick))
            n_v += len(pick)
            cap_v.append(centre + f * (P[pick] - centre))
            cap_fb.append(np.repeat(colour[None], len(pick), axis=0) * (1 - f) + C[loop[pick]] * f)
            cap_f.append(_stitch(prev, prev_t, ids, t_rim[pick]))
            prev, prev_t = ids, t_rim[pick]
        c_id = n_v
        n_v += 1
        cap_v.append(centre[None])
        cap_fb.append(colour[None])
        cap_f.append(np.stack([np.roll(prev, -1), prev, np.full(len(prev), c_id)], axis=1))
        cap_f = np.vstack(cap_f)
        X = _relax(np.vstack(cap_v), cap_f, base, loop, P)
        new_v.append(X)
        mirrored = _mirrored_colours(X, P, tree, C, np.vstack(cap_fb), reach)
        new_c.append(_shifted_colours(X, _best_shift(P, tree, V, C, reach), tree, C, mirrored, reach))
        new_f.append(cap_f)
        closed += 1
    if not closed:
        return mesh, np.zeros(len(V), bool), 0
    V2 = np.vstack([V] + new_v)
    C2 = np.vstack([C] + new_c).clip(0, 255).astype(np.uint8)
    F2 = np.vstack([F] + new_f)
    added = np.zeros(len(V2), bool)
    added[len(V):] = True
    out = trimesh.Trimesh(V2, F2, vertex_colors=np.column_stack([C2, np.full(len(C2), 255, np.uint8)]), process=False)
    return out, added, closed


def open_hole_points(run_dir, cam_h, min_m=0.1, max_m=2.0, steps=6):
    """Points spread over the holes still open in a run's fused surface (rim and inside, from
    the rim towards its centre), for the hole analysis: where VGGT left a few scattered points
    but fusion no surface, the point-based analysis saw no hole. Holes min_m..max_m across
    (larger rims are the room's open edge); empty (0, 3) if there is no fused surface."""
    import os

    path = os.path.join(run_dir, "fused", "fused.ply")
    if not os.path.exists(path):
        return np.zeros((0, 3))
    mesh = trimesh.load(path, process=False)
    V, F = np.asarray(mesh.vertices, np.float64), np.asarray(mesh.faces)
    unit = cam_h / 1.4
    by_vertex = _faces_by_vertex(F, len(V))
    out = []
    for loop in boundary_loops(F):
        P = V[loop]
        size = np.ptp(P, axis=0).max()
        if not (min_m * unit <= size <= max_m * unit) or not _is_hole(V, F, loop, by_vertex):
            continue
        centre = P.mean(axis=0)
        out += [centre + f * (P - centre) for f in np.linspace(0, 1, steps)]
    return np.vstack(out) if out else np.zeros((0, 3))
