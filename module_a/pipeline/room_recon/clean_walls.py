"""Step 5: remove bad points and turn the room so its walls run along x and y.

How it works (input: levelled output of align_floor, z up, floor z = 0):
  1. Edge streaks: VGGT smears points between a foreground edge and the background behind it.
     A pixel whose depth jumps by more than --edge-rel (relative) to a neighbour is dropped.
  2. Low confidence and below-floor points are dropped.
  3. Floaters: points whose 3x3x3 voxel neighbourhood (voxel = camera height / 50, about 3 cm)
     holds less than --isolation-ratio of the typical neighbourhood are dropped.
  4. Wall direction: points 0.3 to 1.5 camera-heights up are projected to the floor. Each
     point's 16 nearest neighbours give a local line direction; strongly line-like points vote,
     modulo 90 degrees, for the dominant wall direction. The room is then turned about z by the
     smallest angle that puts walls along x and y (so the first camera still roughly faces +y).
     If the vote is weak (no clear walls) the turn is skipped.
  5. Cameras get the same turn, so pixels still project correctly.

Outputs (in --out):
  clean.npz        cleaned points (+ colour, confidence), cameras, the transform from VGGT's frame
  room_clean.ply   voxel-downsampled cleaned points (for SpatialLM and other modules)
  transform.json   p_clean = s * R @ p_vggt + t, plus this step's report
  preview.png      top views before and after

Usage:
    python -m room_recon.clean_walls --input D/aligned/aligned.npz --out D/clean
"""
import argparse
import json
import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import trimesh

from room_recon.geometry import (apply_similarity, camera_centers, camera_forward_vectors, rotation_z,
                                 similarity_matrix, unproject)


def edge_mask(depth, rel=0.05):
    """(N, H, W) True where depth jumps by more than rel * depth to a 4-neighbour."""
    p = np.pad(depth, ((0, 0), (1, 1), (1, 1)), mode="edge")
    c = p[:, 1:-1, 1:-1]
    jump = np.maximum.reduce([np.abs(c - p[:, :-2, 1:-1]), np.abs(c - p[:, 2:, 1:-1]),
                              np.abs(c - p[:, 1:-1, :-2]), np.abs(c - p[:, 1:-1, 2:])])
    return jump > rel * np.abs(c)


def _voxel_index(points, voxel):
    q = np.floor(points / voxel).astype(np.int64)
    q -= q.min(axis=0) - 1  # one voxel of margin so neighbour keys never wrap
    dims = q.max(axis=0) + 2
    strides = np.array([dims[1] * dims[2], dims[2], 1], dtype=np.int64)
    return q @ strides, strides


def isolated_mask(points, voxel, ratio=0.05, min_count=5):
    """True for points whose 27-voxel neighbourhood holds fewer than max(ratio * median, min_count) points."""
    keys, strides = _voxel_index(points, voxel)
    uniq, inv, counts = np.unique(keys, return_inverse=True, return_counts=True)
    neigh = np.zeros(len(uniq), np.int64)
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                nk = uniq + dx * strides[0] + dy * strides[1] + dz * strides[2]
                idx = np.searchsorted(uniq, nk)
                idx[idx == len(uniq)] = 0
                found = uniq[idx] == nk
                neigh[found] += counts[idx[found]]
    per_point = neigh[inv]
    return per_point < max(ratio * np.median(per_point), min_count)


def voxel_downsample(points, colors, voxel):
    keys, _ = _voxel_index(points, voxel)
    uniq, inv, counts = np.unique(keys, return_inverse=True, return_counts=True)
    p = np.zeros((len(uniq), 3))
    c = np.zeros((len(uniq), 3))
    np.add.at(p, inv, points)
    np.add.at(c, inv, colors.astype(np.float64))
    return p / counts[:, None], (c / counts[:, None]).round().astype(np.uint8)


def wall_yaw(points, cam_h, rng=None, bin_rel=0.02, step_deg=0.25, refine_deg=0.05):
    """Dominant wall direction (radians, in [-45, 45) degrees), strength in [0, 1], points used.

    Manhattan alignment: turn the points (between knee and head height, thinned to a 2D grid)
    through 0-90 degrees and keep the angle where their histograms along x and y are sharpest
    (largest sum of squared bin counts). Walls, desk edges and partitions all line up at the
    right angle, so this uses every straight structure, and copes with far, noisy walls in a
    large office where fitting local lines fails. Strength comes from how much the best angle
    beats a typical one: about 1.1-1.3x in rooms, about 1.0x without walls (a desk top).
    """
    band = points[(points[:, 2] > 0.3 * cam_h) & (points[:, 2] < 1.5 * cam_h), :2]
    if len(band) < 500:
        return 0.0, 0.0, 0
    spacing = 0.01 * cam_h  # equal weight per area, not per pixel (near walls have far more pixels)
    _, first = np.unique(np.floor(band / spacing).astype(np.int64), axis=0, return_index=True)
    band = band[first] - band[first].mean(axis=0)
    b = bin_rel * cam_h

    def sharpness(a):
        c, s_ = np.cos(a), np.sin(a)
        total = 0.0
        for v in (band[:, 0] * c + band[:, 1] * s_, -band[:, 0] * s_ + band[:, 1] * c):
            hist = np.bincount(np.floor((v - v.min()) / b).astype(np.int64)).astype(np.float64)
            total += float((hist ** 2).sum())
        return total

    coarse = np.radians(np.arange(-45.0, 45.0, step_deg))
    scores = np.array([sharpness(a) for a in coarse])
    k = int(np.argmax(scores))
    fine = coarse[k] + np.radians(np.arange(-step_deg, step_deg + 1e-9, refine_deg))
    fine_scores = np.array([sharpness(a) for a in fine])
    best = fine[int(np.argmax(fine_scores))]
    contrast = fine_scores.max() / np.median(scores)
    strength = float(np.clip((contrast - 1.0) * 5.0, 0.0, 1.0))
    # The rotation that lines the walls up with x/y is -best; report the wall angle itself.
    yaw = (best + np.pi / 4) % (np.pi / 2) - np.pi / 4
    return float(yaw), strength, int(len(band))


def far_duplicates(points, depth, cam_h, voxel_rel=0.1, ratio=2.0, near_rel=2.0):
    """Points seen much farther away than the closest view of the same spot.

    Walking down a corridor, every frame also sees the far end, 10-20 m away, where VGGT's
    depth is poor; those far points smear a fog over spots that later frames see close up.
    A point is dropped when its voxel (voxel_rel camera heights) was seen at least `ratio`
    times closer by some frame, and it is itself farther than near_rel camera heights. Spots
    only ever seen from afar (far walls of a big office) keep their points.
    """
    keys = np.floor(points / (voxel_rel * cam_h)).astype(np.int64)
    keys -= keys.min(axis=0)
    span = keys.max(axis=0) + 1
    flat = (keys[:, 0] * span[1] + keys[:, 1]) * span[2] + keys[:, 2]
    _, inv = np.unique(flat, return_inverse=True)
    nearest = np.full(inv.max() + 1, np.inf)
    np.minimum.at(nearest, inv, depth)
    return (depth > ratio * nearest[inv]) & (depth > near_rel * cam_h)


def neighbours(ext, cam_h, k=8, max_dist=3.0, max_angle=70.0):
    """For each camera, up to k others nearby (max_dist camera heights) looking a similar way."""
    c, f = camera_centers(ext), camera_forward_vectors(ext)
    out = []
    for i in range(len(ext)):
        d = np.linalg.norm(c - c[i], axis=1) / cam_h
        ang = np.degrees(np.arccos(np.clip(f @ f[i], -1, 1)))
        ok = (d < max_dist) & (ang < max_angle)
        ok[i] = False
        idx = np.flatnonzero(ok)
        out.append(idx[np.argsort(d[idx])][:k])
    return out


def consistent(depth, ext, intr, keep, cam_h, tau=0.05, min_violations=2, k=8):
    """(N, H, W) bool: kept pixels that neighbouring views do not see through.

    For every kept pixel, each of up to k nearby views looks along its own ray at that 3D
    point: if it measured something about as far (within tau), that supports the point; if it
    measured something clearly farther, it saw empty space where the point is (violation).
    Points seen through by at least min_violations views, and more often than supported, are
    floating mistakes, typically depth smeared off white walls into the middle of a corridor.
    On TUM fr1_room (Kinect check) this removes 1.4 % of pixels, with a median depth error of
    6 % against 2.3 % for the kept ones; on a white corridor about a third.
    Returns (mask, stats).
    """
    n, h, w = depth.shape
    pts = unproject(depth, ext, intr)
    out = keep.copy()
    nb = neighbours(ext.astype(np.float64), cam_h, k)
    stats = {"checked": 0, "removed": 0}
    for i in range(n):
        if len(nb[i]) == 0:
            continue
        sel = keep[i]
        P = pts[i][sel].astype(np.float64)
        sup = np.zeros(len(P), np.int16); vio = np.zeros(len(P), np.int16)
        for g in nb[i]:
            R, t, K = ext[g][:, :3].astype(np.float64), ext[g][:, 3].astype(np.float64), intr[g].astype(np.float64)
            X = P @ R.T + t
            z = X[:, 2]
            u = np.round(K[0, 0] * X[:, 0] / np.maximum(z, 1e-9) + K[0, 2]).astype(np.int64)
            v = np.round(K[1, 1] * X[:, 1] / np.maximum(z, 1e-9) + K[1, 2]).astype(np.int64)
            inside = (z > 1e-6) & (u >= 0) & (u < w) & (v >= 0) & (v < h)
            ui, vi = u[inside], v[inside]
            dg = depth[g][vi, ui].astype(np.float64)
            valid = keep[g][vi, ui]
            zi = z[inside]
            s = valid & (np.abs(dg - zi) < tau * zi)
            vv = valid & (dg > zi * (1 + tau))
            sup[np.flatnonzero(inside)[s]] += 1
            vio[np.flatnonzero(inside)[vv]] += 1
        good = ~((vio >= min_violations) & (vio > sup))
        m = out[i]; idx = np.flatnonzero(sel.ravel())
        flat = m.ravel(); flat[idx[~good]] = False
        stats["checked"] += len(P); stats["removed"] += int((~good).sum())
    return out, stats


def clean(data, conf_percentile=10.0, edge_rel=0.05, isolation_ratio=0.05, voxel_rel=1 / 50,
          min_wall_strength=0.3, seed=0, turn_walls=True):
    """Clean and wall-align a levelled prediction dict. Returns a result dict for write_outputs."""
    rng = np.random.default_rng(seed)
    extrinsic = data["extrinsic"].astype(np.float64)
    cam_h = float(np.median(camera_centers(extrinsic)[:, 2]))
    if cam_h <= 0:
        raise ValueError("Cameras are not above the floor; run align_floor first.")
    voxel = cam_h * voxel_rel

    pts = data["world_points"].reshape(-1, 3)  # float32 view; the kept points go to float64 below
    cols = data["images"].reshape(-1, 3)
    conf = data["depth_conf"].reshape(-1)
    total = len(pts)
    edges = edge_mask(data["depth"], edge_rel).reshape(-1)
    finite = np.isfinite(pts).all(axis=1)
    low = conf < np.percentile(conf, conf_percentile)
    below = pts[:, 2] < -0.02 * cam_h
    keep = finite & ~edges & ~low & ~below
    far = np.zeros_like(keep)
    far[keep] = far_duplicates(pts[keep], data["depth"].reshape(-1)[keep].astype(np.float64), cam_h)
    keep &= ~far
    shape = data["depth"].shape
    inconsistent = np.zeros_like(keep)
    if shape[0] == len(extrinsic) and shape[0] > 2:  # one depth map per camera (not a packed cloud)
        agreed, _ = consistent(data["depth"], data["extrinsic"], data["intrinsic"], keep.reshape(shape), cam_h)
        inconsistent = keep & ~agreed.reshape(-1)
    keep &= ~inconsistent
    pts, cols, conf = pts[keep].astype(np.float64), cols[keep], conf[keep]
    floaters = isolated_mask(pts, voxel, isolation_ratio)
    pts, cols, conf = pts[~floaters], cols[~floaters], conf[~floaters]
    keep_grid = keep.copy()  # per-pixel survivors, used to build a surface mesh
    keep_grid[np.flatnonzero(keep)[floaters]] = False

    yaw, strength, n_votes = wall_yaw(pts, cam_h, rng)
    turned = turn_walls and strength >= min_wall_strength  # turn_walls=False: frame already set
    R = rotation_z(-yaw) if turned else np.eye(3)
    pts, new_ext = apply_similarity(pts, extrinsic, 1.0, R, np.zeros(3))

    prev = np.asarray(data["transform"], dtype=np.float64)
    M = similarity_matrix(1.0, R, np.zeros(3)) @ prev
    s = float(np.cbrt(np.linalg.det(M[:3, :3])))
    down_pts, down_cols = voxel_downsample(pts, cols, voxel)
    report = {
        "points_in": int(total),
        "points_out": int(len(pts)),
        "removed_edge_streaks": int((finite & edges).sum()),
        "removed_low_confidence": int((finite & ~edges & low).sum()),
        "removed_below_floor": int((finite & ~edges & ~low & below).sum()),
        "removed_far_duplicates": int(far.sum()),
        "removed_seen_through": int(inconsistent.sum()),
        "removed_floaters": int(floaters.sum()),
        "wall_yaw_deg": round(float(np.degrees(yaw)), 3),
        "wall_vote_strength": round(strength, 3),
        "wall_votes": n_votes,
        "turned_to_walls": bool(turned),
        "voxel_size": voxel,
        "downsampled_points": int(len(down_pts)),
    }
    return {
        "clean": {
            "world_points": pts.astype(np.float32),
            "colors": cols,
            "depth_conf": conf.astype(np.float32),
            "extrinsic": new_ext.astype(np.float32),
            "intrinsic": data["intrinsic"],
            "image_hw": np.array(data["images"].shape[1:3]),
            "image_paths": data["image_paths"],
            "transform": M,
            # Per-pixel grids (frames x H x W) in the cleaned frame, for surface meshing.
            "grid_points": data["world_points"] @ R.T.astype(np.float32),  # float32: RAM is tight
            "grid_keep": keep_grid.reshape(data["depth"].shape),
            "grid_colors": data["images"],
            # float32: VGGT's confidence is 1 + exp(x); float16 rounds everything below ~1.001 to 1.
            "grid_conf": data["depth_conf"].reshape(data["depth"].shape).astype(np.float32),
            "grid_depth": data["depth"].astype(np.float32),  # grid_points = unproject(depth); stored instead
        },
        "transform": {
            "step": "clean_walls",
            "meaning": "p_clean = s * R @ p_vggt + t; z up, floor at z = 0, walls along x/y; units still VGGT",
            "s": s,
            "R": (M[:3, :3] / s).tolist(),
            "t": M[:3, 3].tolist(),
            "matrix": M.tolist(),
            "report": report,
        },
        "down_points": down_pts,
        "down_colors": down_cols,
    }


def save_preview(path, before, before_cols, after, after_cols, centers, seed=0):
    rng = np.random.default_rng(seed)
    fig, ax = plt.subplots(1, 3, figsize=(18, 6))
    for axis, p, title in [(ax[0], before, "before: levelled"), (ax[1], after, "after: cleaned, walls on x/y")]:
        idx = rng.choice(len(p), min(150_000, len(p)), replace=False)
        q = p[idx]
        order = np.argsort(q[:, 2])
        axis.scatter(q[order, 0], q[order, 1], c=q[order, 2], s=0.2, cmap="viridis", linewidths=0,
                     vmin=0, vmax=np.percentile(q[:, 2], 98))
        axis.set_title(title)
        axis.set_aspect("equal")
        axis.grid(True, alpha=0.3)
    ax[1].scatter(centers[:, 0], centers[:, 1], c="red", s=8)
    idx = rng.choice(len(after), min(150_000, len(after)), replace=False)
    ax[2].scatter(after[idx, 0], after[idx, 2], c=after_cols[idx] / 255.0, s=0.2, linewidths=0)
    ax[2].axhline(0, color="blue", lw=1)
    ax[2].set_title("after: side view (x-z)")
    ax[2].set_aspect("equal")
    plt.tight_layout()
    plt.savefig(path, dpi=110)
    plt.close(fig)


# Kept points, colours and confidences are the grid values where grid_keep is True, and the
# grid's 3D points are its depth unprojected with the (cleaned) cameras, so clean.npz stores
# only depth, colours, confidences and the keep mask (about half the size); load() rebuilds.
DERIVED = ("world_points", "colors", "depth_conf", "grid_points")


def load(path):
    """Read clean.npz, rebuilding grid_points, world_points, colors and depth_conf."""
    d = dict(np.load(path))
    keep = d["grid_keep"]
    if "grid_points" not in d:
        d["grid_points"] = unproject(d["grid_depth"], d["extrinsic"], d["intrinsic"])
    if "world_points" not in d:
        d["world_points"] = d["grid_points"][keep]
    if "colors" not in d:
        d["colors"] = d["grid_colors"][keep]
    if "depth_conf" not in d:
        d["depth_conf"] = d["grid_conf"][keep].astype(np.float32)
    return d


def write_outputs(out_dir, data, result):
    os.makedirs(out_dir, exist_ok=True)
    stored = {k: v for k, v in result["clean"].items() if k not in DERIVED or "grid_depth" not in result["clean"]}
    np.savez(os.path.join(out_dir, "clean.npz"), **stored)
    with open(os.path.join(out_dir, "transform.json"), "w") as f:
        json.dump(result["transform"], f, indent=2)
    trimesh.PointCloud(result["down_points"], colors=result["down_colors"]).export(os.path.join(out_dir, "room_clean.ply"))
    before = data["world_points"].reshape(-1, 3)
    conf = data["depth_conf"].reshape(-1)
    sel = np.isfinite(before).all(axis=1) & (conf >= np.percentile(conf, 30))
    save_preview(os.path.join(out_dir, "preview.png"), before[sel], data["images"].reshape(-1, 3)[sel],
                 result["clean"]["world_points"], result["clean"]["colors"],
                 camera_centers(result["clean"]["extrinsic"].astype(np.float64)))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", required=True, help="aligned.npz from align_floor")
    ap.add_argument("--out", required=True)
    # 10, not 30: on TUM (Kinect depth) pixels in VGGT's 10-30% confidence band were nearly as
    # accurate as kept ones (median error 2-3.6%), but cutting them deleted dark screens,
    # chairs and under-desk areas; cutting 10% saw 48% more surface on fr1_room.
    ap.add_argument("--conf-percentile", type=float, default=10.0)
    ap.add_argument("--edge-rel", type=float, default=0.05, help="Relative depth jump that marks an edge pixel")
    ap.add_argument("--isolation-ratio", type=float, default=0.05)
    args = ap.parse_args()
    data = dict(np.load(args.input))
    result = clean(data, args.conf_percentile, args.edge_rel, args.isolation_ratio)
    write_outputs(args.out, data, result)
    print(json.dumps(result["transform"]["report"], indent=2))
    print(f"Saved to {args.out}/ (clean.npz, room_clean.ply, transform.json, preview.png)")


if __name__ == "__main__":
    main()
