"""Step 3: level the scene so the floor is the plane z = 0 with +z pointing up.

How it works:
  1. Estimate "up" from the cameras: a handheld phone is held roughly upright, so the average
     of each camera's up direction approximates gravity.
  2. Find near-horizontal planes with RANSAC (normal within --max-tilt-deg of that up).
  3. Take the lowest plane with enough support as the floor. Requiring support avoids picking
     a few stray points; taking the lowest avoids picking a table or bed top.
  4. Rotate so the floor normal becomes +z, turn about z so the first camera faces +y, and
     move the floor to z = 0 with the first camera above the origin.
  5. Transform the cameras with the same change, so every point still projects to the
     same pixel (verified below).

Scale is left at 1 here; the A4 step converts to metres.

Usage:
    python -m room_recon.align_floor --input output/kitchen/vggt.npz --out output/kitchen/aligned
"""
import argparse
import json
import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import trimesh

from room_recon.geometry import (
    apply_similarity,
    camera_centers,
    camera_forward_vectors,
    camera_up_vectors,
    fit_plane,
    project,
    rotation_between,
    rotation_z,
    similarity_matrix,
)

Z_UP = np.array([0.0, 0.0, 1.0])


def refine_plane(points, n, d, thresh, iters=10, sigma_mult=2.5):
    """Refit a plane repeatedly, shrinking the inlier band to sigma_mult * robust noise.

    A single least-squares fit inherits the tilt of the noisy RANSAC candidate that chose its
    inliers, and points just above the floor (wall bases, rug edges) bias it further. Each pass
    re-selects inliers around the improved plane with a tighter band.
    """
    t = thresh
    for _ in range(iters):
        inliers = np.abs(points @ n + d) < t
        if inliers.sum() < 3:
            break
        n_new, d_new = fit_plane(points[inliers])
        if n_new @ n < 0:
            n_new, d_new = -n_new, -d_new
        r = points[inliers] @ n_new + d_new
        sigma = 1.4826 * np.median(np.abs(r - np.median(r)))
        converged = np.allclose(n_new, n, atol=1e-7) and abs(d_new - d) < 1e-7
        n, d, t = n_new, d_new, min(t, max(sigma_mult * sigma, 1e-12))
        if converged:
            break
    return n, d


def find_horizontal_planes(points, up, thresh, max_tilt_deg, rng, max_planes=5, iters=1000, min_support=0.02):
    """Sequential RANSAC. Returns planes as dicts with normal (pointing along up), offset, support."""
    cos_tilt = np.cos(np.radians(max_tilt_deg))
    remaining = points
    planes = []
    for _ in range(max_planes):
        if len(remaining) < 1000:
            break
        idx = rng.integers(0, len(remaining), size=(iters, 3))
        a, b, c = remaining[idx[:, 0]], remaining[idx[:, 1]], remaining[idx[:, 2]]
        normals = np.cross(b - a, c - a)
        norms = np.linalg.norm(normals, axis=1)
        valid = norms > 1e-12
        normals[valid] /= norms[valid, None]
        valid &= np.abs(normals @ up) >= cos_tilt
        if not valid.any():
            break
        normals, offsets = normals[valid], -np.einsum("ij,ij->i", normals[valid], a[valid])
        best_count, best = -1, None
        for start in range(0, len(normals), 100):  # chunked to bound memory
            dist = np.abs(remaining @ normals[start:start + 100].T + offsets[start:start + 100])
            counts = (dist < thresh).sum(axis=0)
            j = int(counts.argmax())
            if counts[j] > best_count:
                best_count, best = int(counts[j]), start + j
        if best_count < min_support * len(points):
            break
        n, d = refine_plane(remaining, normals[best], offsets[best], thresh)
        if n @ up < 0:
            n, d = -n, -d
        if n @ up < cos_tilt:  # refinement tilted it out of range; drop the candidate's points
            remaining = remaining[np.abs(remaining @ normals[best] + offsets[best]) >= thresh]
            continue
        inliers = np.abs(remaining @ n + d) < thresh
        plane_pts = remaining[inliers]
        planes.append({"normal": n, "offset": d, "support": len(plane_pts), "height": float(np.median(plane_pts @ up))})
        remaining = remaining[~inliers]
    return planes


def write_ply(path, points, colors, max_points=2_000_000, seed=0):
    if len(points) > max_points:
        idx = np.random.default_rng(seed).choice(len(points), max_points, replace=False)
        points, colors = points[idx], colors[idx]
    trimesh.PointCloud(points, colors=colors).export(path)


def save_preview(path, points, colors, centers, floor_thresh, seed=0):
    idx = np.random.default_rng(seed).choice(len(points), min(150_000, len(points)), replace=False)
    p, c = points[idx], colors[idx] / 255.0
    fig, ax = plt.subplots(1, 3, figsize=(18, 6))
    for axis, (i, j, title) in zip(ax[:2], [(0, 2, "side view (x-z)"), (1, 2, "side view (y-z)")]):
        axis.scatter(p[:, i], p[:, j], c=c, s=0.2, linewidths=0)
        axis.scatter(centers[:, i], centers[:, j], c="red", s=8, label="cameras")
        axis.axhline(0, color="blue", lw=1, label="floor z=0")
        axis.set_title(title)
        axis.set_aspect("equal")
        axis.legend(loc="upper right")
    order = np.argsort(p[:, 2])
    sc = ax[2].scatter(p[order, 0], p[order, 1], c=p[order, 2], s=0.2, cmap="viridis", linewidths=0,
                       vmin=-3 * floor_thresh, vmax=np.percentile(p[:, 2], 98))
    ax[2].scatter(centers[:, 0], centers[:, 1], c="red", s=8)
    ax[2].set_title("top view, colour = height")
    ax[2].set_aspect("equal")
    fig.colorbar(sc, ax=ax[2], fraction=0.046)
    plt.tight_layout()
    plt.savefig(path, dpi=110)
    plt.close(fig)


class FloorNotFound(RuntimeError):
    pass


def align(data, conf_percentile=30.0, max_tilt_deg=25.0, inlier_frac=0.01, min_floor_ratio=0.3, seed=0):
    """Level a run_vggt prediction dict. Returns a result dict for write_outputs (and the GUI)."""
    rng = np.random.default_rng(seed)
    extrinsic, intrinsic = data["extrinsic"].astype(np.float64), data["intrinsic"].astype(np.float64)
    all_points = data["world_points"].reshape(-1, 3)  # float32; only the kept subset goes to float64
    conf = data["depth_conf"].reshape(-1)
    keep = np.isfinite(all_points).all(axis=1) & (conf >= np.percentile(conf, conf_percentile))
    points, colors = all_points[keep].astype(np.float64), data["images"].reshape(-1, 3)[keep]
    warnings = []

    # 1. Up direction from the cameras.
    ups = camera_up_vectors(extrinsic)
    up = ups.mean(axis=0)
    up /= np.linalg.norm(up)
    up_spread = np.degrees(np.arccos(np.clip(ups @ up, -1, 1)))

    # 2-3. Floor plane.
    thresh = inlier_frac * float(np.median(data["depth"]))
    sample = points[rng.choice(len(points), min(200_000, len(points)), replace=False)]
    planes = find_horizontal_planes(sample, up, thresh, max_tilt_deg, rng)
    if not planes:
        raise FloorNotFound("No near-horizontal plane found. Is the floor visible? Try a larger max tilt.")
    largest = max(p["support"] for p in planes)
    candidates = [p for p in planes if p["support"] >= min_floor_ratio * largest]
    floor = min(candidates, key=lambda p: p["height"])
    # Final refinement on all points, not just the RANSAC sample.
    n, d = refine_plane(points, floor["normal"], floor["offset"], thresh)
    if n @ up < 0:
        n, d = -n, -d

    # 3b. When the floor is barely visible, the planes above can crowd it out of the search and a
    # desk or bed top gets picked. If many points lie below the chosen plane, search them again.
    times_lowered = 0
    for _ in range(3):
        below = points[points @ n + d < -3 * thresh]
        if len(below) < 0.02 * len(points):
            break
        below_sample = below[rng.choice(len(below), min(200_000, len(below)), replace=False)]
        lower = find_horizontal_planes(below_sample, up, thresh, max_tilt_deg, rng, min_support=0.1)
        # Scale sample support to all points and require 1% of the cloud, so scattered points never win.
        lower = [p for p in lower if p["support"] * len(below) / len(below_sample) >= 0.01 * len(points)]
        if not lower:
            break
        top = max(p["support"] for p in lower)
        new = min((p for p in lower if p["support"] >= min_floor_ratio * top), key=lambda p: p["height"])
        n_new, d_new = refine_plane(points, new["normal"], new["offset"], thresh)
        if n_new @ up < 0:
            n_new, d_new = -n_new, -d_new
        if n_new @ up < np.cos(np.radians(max_tilt_deg)):  # refinement drifted too far from up; keep the old floor
            break
        n, d = n_new, d_new
        times_lowered += 1
    centers = camera_centers(extrinsic)
    if np.median(centers @ n + d) < 0:
        warnings.append("Most cameras are below the chosen plane; it is probably not the floor.")

    # 4. Rotation (floor normal -> +z, first camera faces +y) and translation (floor -> z = 0).
    R = rotation_between(n, Z_UP)
    fwd = R @ camera_forward_vectors(extrinsic)[0]
    R = rotation_z(np.pi / 2 - np.arctan2(fwd[1], fwd[0])) @ R
    c0 = R @ centers[0]
    t = np.array([-c0[0], -c0[1], d])  # rotated floor sits at z = -d

    # 5. Apply to points and cameras.
    new_points, new_extrinsic = apply_similarity(points, extrinsic, 1.0, R, t)
    # All pixels' points in float32 (a float64 copy of every pixel cost ~1 GB of RAM for 75 frames).
    new_world_points = all_points @ R.T.astype(np.float32) + t.astype(np.float32)
    new_centers = camera_centers(new_extrinsic)

    # Self-check: pixels must not move.
    probe = points[rng.choice(len(points), min(2000, len(points)), replace=False)]
    probe_new = probe @ R.T + t
    pix_err = max(
        float(np.abs(project(probe, extrinsic[i], intrinsic[i]) - project(probe_new, new_extrinsic[i], intrinsic[i])).max())
        for i in range(len(extrinsic))
    )
    if pix_err > 0.05:  # float rounding near the image plane reaches ~1e-3; a real error is pixels
        raise RuntimeError(f"Camera transform is inconsistent (max pixel shift {pix_err:.2e})")

    floor_mask = np.abs(new_points[:, 2]) < thresh
    checks = {
        "floor_tilt_from_camera_up_deg": round(float(np.degrees(np.arccos(np.clip(n @ up, -1, 1)))), 2),
        "camera_up_spread_median_deg": round(float(np.median(up_spread)), 2),
        "floor_inlier_share": round(float(floor_mask.mean()), 4),
        "floor_inlier_z_std": float(new_points[floor_mask, 2].std()),
        "share_below_floor": round(float((new_points[:, 2] < -3 * thresh).mean()), 4),
        "camera_height_min": float(new_centers[:, 2].min()),
        "camera_height_median": float(np.median(new_centers[:, 2])),
        "all_cameras_above_floor": bool((new_centers[:, 2] > 0).all()),
        "max_pixel_shift_after_transform": pix_err,
        "planes_found": [{"support": p["support"], "height_along_up": round(p["height"], 4)} for p in planes],
        "floor_lowered_times": times_lowered,
    }
    M = similarity_matrix(1.0, R, t)
    return {
        "aligned": {
            **{k: v for k, v in data.items() if k not in ("extrinsic", "world_points")},
            "extrinsic": new_extrinsic.astype(np.float32),
            "world_points": new_world_points.reshape(data["world_points"].shape).astype(np.float32, copy=False),
            "transform": M,
        },
        "transform": {
            "step": "align_floor",
            "meaning": "p_aligned = s * R @ p_vggt + t; z up, floor at z = 0, units still VGGT (not metres)",
            "s": 1.0,
            "R": R.tolist(),
            "t": t.tolist(),
            "matrix": M.tolist(),
            "floor_plane_vggt": {"normal": n.tolist(), "offset": d},
            "inlier_threshold": thresh,
            "checks": checks,
            "warnings": warnings,
        },
        "points": new_points,
        "colors": colors,
        "centers": new_centers,
        "thresh": thresh,
    }


def write_outputs(out_dir, result, ply=True):
    """aligned.npz, transform.json, preview.png and (ply=True) aligned_points.ply, a debug view
    the GUI skips to save space."""
    os.makedirs(out_dir, exist_ok=True)
    np.savez(os.path.join(out_dir, "aligned.npz"), **result["aligned"])
    with open(os.path.join(out_dir, "transform.json"), "w") as f:
        json.dump(result["transform"], f, indent=2)
    if ply:
        write_ply(os.path.join(out_dir, "aligned_points.ply"), result["points"], result["colors"])
    save_preview(os.path.join(out_dir, "preview.png"), result["points"], result["colors"], result["centers"], result["thresh"])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", required=True, help="Output .npz of run_vggt")
    ap.add_argument("--out", required=True, help="Output folder")
    ap.add_argument("--conf-percentile", type=float, default=30.0, help="Drop points below this confidence percentile")
    ap.add_argument("--max-tilt-deg", type=float, default=25.0, help="Max angle between floor normal and camera-estimated up")
    ap.add_argument("--inlier-frac", type=float, default=0.01, help="Plane inlier distance as a fraction of median depth")
    ap.add_argument("--min-floor-ratio", type=float, default=0.3, help="Floor needs this share of the largest plane's support")
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    try:
        result = align(dict(np.load(args.input)), args.conf_percentile, args.max_tilt_deg, args.inlier_frac,
                       args.min_floor_ratio, args.seed)
    except FloorNotFound as e:
        raise SystemExit(str(e))
    write_outputs(args.out, result)
    for w in result["transform"]["warnings"]:
        print("WARNING:", w)
    print(json.dumps(result["transform"]["checks"], indent=2))
    print(f"Saved to {args.out}/ (aligned.npz, transform.json, aligned_points.ply, preview.png)")


if __name__ == "__main__":
    main()
