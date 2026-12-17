"""Snap re-filmed frames onto the original video's surfaces (rigid ICP), or drop them.

VGGT reconstructs the original frames and the re-filmed ones together, but frames filmed at
another time (other light, other exposure, a chair moved) come out less well registered: on a
real office, 1.6 % of the viewing distance off the original surfaces in the median and 4.5 %
for the worst tenth, against 0.6 % / 1.0 % among the original frames. That shows as doubled
desk edges. Here each re-filmed frame is moved by the rigid transform that best lays its
points on the original frames' surfaces (point-to-plane ICP). A frame that still does not fit,
or would have to move implausibly far, is dropped rather than left to blur the result.

Only the camera changes: clean.npz stores depth and rebuilds points from the cameras, so the
whole frame (every pixel) moves together.
"""
import os

import numpy as np
from scipy.spatial import cKDTree

from room_recon.fill_holes import Grid, carve_free, is_video_frame
from room_recon.geometry import apply_similarity, camera_centers


def _normals(points, tree, k=12):
    _, idx = tree.query(points, k=k)
    nb = points[idx] - points[idx].mean(axis=1, keepdims=True)
    cov = np.einsum("nki,nkj->nij", nb, nb)
    _, vecs = np.linalg.eigh(cov)
    return vecs[:, :, 0]  # smallest eigenvector


def _small_rotation(w):
    angle = np.linalg.norm(w)
    if angle < 1e-12:
        return np.eye(3)
    k = w / angle
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + np.sin(angle) * K + (1 - np.cos(angle)) * K @ K


def icp(src, tree, tgt, tgt_n, start_dist, end_dist, iters=25):
    """Point-to-plane ICP of src onto (tgt, tgt_n). Returns R, t (p' = R p + t)."""
    R, t = np.eye(3), np.zeros(3)
    for it in range(iters):
        max_d = start_dist + (end_dist - start_dist) * min(1.0, it / (0.6 * iters))
        p = src @ R.T + t
        d, i = tree.query(p, distance_upper_bound=max_d)
        ok = np.isfinite(d)
        if ok.sum() < 100:
            break
        p, q, n = p[ok], tgt[i[ok]], tgt_n[i[ok]]
        A = np.hstack([np.cross(p, n), n])
        b = np.einsum("ij,ij->i", q - p, n)
        x, *_ = np.linalg.lstsq(A, b, rcond=None)
        dR = _small_rotation(x[:3])
        R, t = dR @ R, dR @ t + x[3:]
        if np.linalg.norm(x[:3]) < 1e-5 and np.linalg.norm(x[3:]) < 1e-5 * max(end_dist, 1e-9):
            break
    return R, t


def gap(points, centre, tree, max_dist):
    """(median distance to the target surface as a share of the distance to the camera, share of
    points that overlap the target). Only overlapping points count: a re-filmed frame is meant
    to show new areas, which are far from every original surface without being misplaced."""
    d, _ = tree.query(points, distance_upper_bound=max_dist)
    ok = np.isfinite(d)
    if ok.sum() < 50:
        return 0.0, float(ok.mean())
    rel = d[ok] / np.linalg.norm(points[ok] - centre, axis=1)
    return float(np.median(rel)), float(ok.mean())


def seen_empty(orig_points, orig_centres, cam_h, voxel_rel=1 / 10, stride=8):
    """Coarse grid of the space the original frames looked through (seen to be empty), and a
    function giving, for some points, the share inside it. A misplaced frame puts walls and
    desks there; a frame showing new areas puts them where nobody looked."""
    allp = np.vstack(orig_points)
    voxel = voxel_rel * cam_h
    lo = np.percentile(allp, 0.5, axis=0) - voxel
    hi = np.percentile(allp, 99.5, axis=0) + voxel
    grid = Grid(lo, hi, voxel)
    ijk, inb = grid.index(allp.astype(np.float32))
    counts = np.bincount(np.ravel_multi_index(tuple(ijk[inb].T), grid.shape),
                         minlength=int(np.prod(grid.shape))).reshape(grid.shape)
    free = carve_free(grid, counts >= 2, orig_centres, orig_points, stride=stride)

    def share(points):
        ijk, inb = grid.index(points.astype(np.float32))
        if inb.sum() < 50:
            return 0.0
        return float(free[tuple(ijk[inb].T)].sum() / len(points))

    return share


def align_refilmed(clean, cam_h, max_gap=0.015, max_move=0.3, max_turn_deg=10.0, min_overlap=0.15, max_empty=0.2,
                   n_src=15000, n_tgt=400000, seed=0, new_frames=None, log=print):
    """Refine the re-filmed frames of a clean_walls result dict in place (grid_points, extrinsic,
    grid_keep). Returns a report. Call before writing clean.npz.

    new_frames (indices): only these are refined, against all the others; frames an earlier
    re-film added are part of the model by then (refining them again dropped 19 of 23 and
    undid that re-film). Default: every frame not from the original video."""
    orig, extra = _split(clean, new_frames)
    report = {"refilmed_frames": int(len(extra)), "snapped": 0, "dropped": 0, "gap_before": [], "gap_after": []}
    if not len(extra) or not orig.any():
        return report
    rng = np.random.default_rng(seed)
    gp, keep = clean["grid_points"], clean["grid_keep"]
    tgt = np.vstack([gp[f][keep[f]] for f in np.flatnonzero(orig)]).astype(np.float64)
    if len(tgt) > n_tgt:
        tgt = tgt[rng.choice(len(tgt), n_tgt, replace=False)]
    tree = cKDTree(tgt)
    tgt_n = _normals(tgt, tree)
    ext = clean["extrinsic"].astype(np.float64)
    centres = camera_centers(ext)
    in_empty = seen_empty([gp[f][keep[f]] for f in np.flatnonzero(orig)], centres[orig], cam_h)
    far = 0.1 * cam_h
    for f in extra:
        P = gp[f][keep[f]].astype(np.float64)
        if len(P) < 500:
            keep[f] = False
            report["dropped"] += 1
            continue
        src = P[rng.choice(len(P), min(n_src, len(P)), replace=False)]
        before, overlap = gap(src, centres[f], tree, far)
        if overlap < min_overlap:
            # Little overlap: either new area (keep as VGGT placed it) or misplaced (drop).
            if in_empty(src) > max_empty:
                keep[f] = False
                report["dropped"] += 1
            continue
        R, t = icp(src, tree, tgt, tgt_n, start_dist=far, end_dist=0.02 * cam_h)
        moved = src @ R.T + t
        c_new = R @ centres[f] + t
        after, _ = gap(moved, c_new, tree, far)
        turn = np.degrees(np.arccos(np.clip((np.trace(R) - 1) / 2, -1, 1)))
        shift = np.linalg.norm(c_new - centres[f]) / cam_h
        report["gap_before"].append(round(before * 100, 2))
        report["gap_after"].append(round(after * 100, 2))
        if in_empty(moved) > max_empty:
            keep[f] = False  # even snapped, it puts things where the room was seen empty
            report["dropped"] += 1
        elif after <= max_gap and shift <= max_move and turn <= max_turn_deg and after <= before:
            _, e = apply_similarity(None, ext[f:f + 1], 1.0, R, t)
            ext[f] = e[0]
            gp[f] = (gp[f].astype(np.float64) @ R.T + t).astype(np.float32)
            report["snapped"] += 1
        elif before <= max_gap:
            pass  # ICP did not help but the frame already fits: keep it as VGGT placed it
        else:
            keep[f] = False
            report["dropped"] += 1
    clean["extrinsic"] = ext.astype(np.float32)
    clean["world_points"] = gp[keep]
    clean["colors"] = clean["grid_colors"][keep]
    if "grid_conf" in clean:
        clean["depth_conf"] = clean["grid_conf"][keep].astype(np.float32)
    log(f"Re-filmed frames: {report['snapped']} snapped onto the original surfaces, {report['dropped']} dropped "
        f"(median gap {np.median(report['gap_before']):.2f}% -> {np.median(report['gap_after']):.2f}% of distance)")
    return report


def _over_surface(pts, tree, P, N, layer, side, k=32):
    """True for points within `layer` in front of or behind a seen surface point and within
    `side` of it sideways (along the surface)."""
    out = np.zeros(len(pts), bool)
    for s in range(0, len(pts), 200_000):
        q = pts[s:s + 200_000].astype(np.float64)
        d, j = tree.query(q, k=k, distance_upper_bound=np.hypot(layer, side))
        ok = np.isfinite(d)
        j = np.where(ok, j, 0)
        diff = q[:, None, :] - P[j]
        off = np.einsum("nkj,nkj->nk", diff, N[j])
        lat = np.linalg.norm(diff - off[..., None] * N[j], axis=-1)
        out[s:s + len(q)] = (ok & (np.abs(off) < layer) & (lat < side)).any(axis=1)
    return out


def _split(clean, new_frames):
    """(bool mask of the reference frames, indices of the frames to work on)."""
    n = len(clean["image_paths"])
    if new_frames is None:
        orig = np.array([is_video_frame(os.path.basename(str(p))) for p in clean["image_paths"]])
    else:
        orig = np.ones(n, bool)
        orig[np.asarray(new_frames, int)] = False
    return orig, np.flatnonzero(~orig)


def holes_only(clean, cam_h, margin_m=0.02, targets=None, radius=None, seen_points=None, seen_normals=None,
               layer_m=0.15, side_m=0.03, new_frames=None, max_seen=2_000_000, log=print):
    """Keep re-filmed pixels only where the original frames saw nothing, and only in the holes.

    Even snapped, a frame filmed at another time is off by a centimetre or two, so where it
    films a desk the original video already has, it lays a second, slightly shifted desk over
    it (ghosting). Re-filming is for holes: its points within margin_m (metres at a 1.4 m phone
    height) of what was seen are dropped. Closer copies merge in the fused surface (its
    truncation is several cm). A coarser margin (a 5 cm grid, dilated) also dropped the points
    that fill a hole up to its edge, about 4 cm from the surface there: on one re-film, 589 of
    962 holes the clip had filmed stayed open.
    With seen_normals (one per seen point), a point is a copy when it lies over a seen surface:
    within layer_m in front of or behind it and within side_m of it sideways. A frame filmed at
    another time can be several cm off, and those copies (a quarter of what each re-film added)
    stacked a second floor or wall over the first; points beside the surface fill the hole.
    With targets (the original hole centres, (n, 3)) and radius, points farther than radius from
    every hole are dropped too: a clip also films beyond the room's old edge, and that new
    surface brought new hole edges of its own (on one run, 193 new hole cells while 250 were
    filled), so the patch could look worse than before.
    new_frames: as in align_refilmed (earlier re-films' frames are kept as they are).
    seen_points (the run's fused surface, measured part) replaces the original frames' points as
    what was seen: where they left only scattered points, fusion made no surface, and the
    re-film is what can fill it.
    Updates grid_keep and the derived arrays in place; returns the share of re-filmed points kept.
    """
    orig, extra = _split(clean, new_frames)
    if not len(extra) or not orig.any():
        return 1.0
    from scipy.spatial import cKDTree

    gp, keep = clean["grid_points"], clean["grid_keep"]
    P = np.asarray(seen_points, np.float32) if seen_points is not None and len(seen_points) else \
        np.vstack([gp[f][keep[f]] for f in np.flatnonzero(orig)])
    N = np.asarray(seen_normals, np.float32) if seen_normals is not None and seen_points is not None else None
    if len(P) > max_seen:
        pick = np.random.default_rng(0).choice(len(P), max_seen, replace=False)
        P = P[pick]
        N = N[pick] if N is not None else None
    seen_tree = cKDTree(P)
    unit = cam_h / 1.4
    margin = margin_m * unit
    if N is not None:  # sideways reach: at least 1.5 point spacings, so a copy cannot slip between points
        spacing = float(np.median(seen_tree.query(P[:: max(1, len(P) // 5000)], k=2)[0][:, 1]))
        side = max(side_m * unit, 1.5 * spacing)
    tree = None
    if targets is not None:
        tree = cKDTree(np.asarray(targets, np.float64)) if len(targets) else None
    before = after = 0
    for f in extra:
        k = keep[f]
        pts = gp[f].reshape(-1, 3).astype(np.float32)
        drop = np.ones(len(pts), bool)
        idx = np.flatnonzero(k.ravel())
        if N is None:
            drop[idx] = seen_tree.query(pts[idx], distance_upper_bound=margin)[0] < np.inf
        else:
            drop[idx] = _over_surface(pts[idx], seen_tree, P, N, layer_m * unit, side)
        if targets is not None:
            near = np.zeros(len(pts), bool)
            if tree is not None:
                idx = np.flatnonzero(k.ravel() & ~drop)
                near[idx] = tree.query(pts[idx], distance_upper_bound=radius)[0] < np.inf
            drop |= ~near
        before += int(k.sum())
        keep[f] = k & ~drop.reshape(k.shape)
        after += int(keep[f].sum())
    clean["world_points"] = gp[keep]
    clean["colors"] = clean["grid_colors"][keep]
    if "grid_conf" in clean:
        clean["depth_conf"] = clean["grid_conf"][keep].astype(np.float32)
    share = after / max(before, 1)
    log(f"Re-filmed frames add only the holes: kept {share * 100:.0f}% of their points (the rest overlapped "
        "what the original video already had" + (", or lay away from the holes)" if targets is not None else ")"))
    return share
