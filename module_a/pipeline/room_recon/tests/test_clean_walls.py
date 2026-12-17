"""Synthetic check for clean_walls: a levelled room turned by a known yaw, plus floaters.

Run from the repository root:
    python -m room_recon.tests.test_clean_walls
"""
import numpy as np

from room_recon.clean_walls import clean, edge_mask
from room_recon.geometry import apply_similarity, project, rotation_z  # noqa: F401
from room_recon.tests.test_align_floor import make_cameras, make_room


def check(name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'}  {name} {detail}")
    return ok


def main():
    ok = True
    rng = np.random.default_rng(3)
    room, _ = make_room(rng)
    cams = make_cameras(rng)
    lo, hi = room.min(axis=0), room.max(axis=0)
    floaters = rng.uniform(lo + [0.3, 0.3, 0.3], hi - [0.3, 0.3, 0.3], (1500, 3))

    for yaw_deg in [27.0, -38.0, 4.0]:
        R = rotation_z(np.radians(yaw_deg))
        pts, ext = apply_similarity(np.vstack([room, floaters]), cams, 1.0, R, np.zeros(3))
        n = len(pts)
        K = np.array([[500.0, 0, 259], [0, 500.0, 175], [0, 0, 1]])
        data = {
            "world_points": pts.reshape(1, n, 1, 3).astype(np.float32),
            "images": np.full((1, n, 1, 3), 128, np.uint8),
            "depth": np.ones((1, n, 1), np.float32),
            "depth_conf": np.full((1, n, 1), 5.0, np.float32),
            "extrinsic": ext.astype(np.float32),
            "intrinsic": np.repeat(K[None], len(ext), 0).astype(np.float32),
            "image_paths": np.array([]),
            "transform": np.eye(4),
        }
        res = clean(data, conf_percentile=0)
        rep = res["transform"]["report"]
        expect = (yaw_deg + 45) % 90 - 45
        print(f"case yaw={yaw_deg}")
        ok &= check("wall direction recovered (< 0.5 deg)", abs(rep["wall_yaw_deg"] - expect) < 0.5,
                    f"got {rep['wall_yaw_deg']}, expected {expect}")
        kept = res["clean"]["world_points"].astype(np.float64)
        n_room = len(room)
        ok &= check("floaters removed (>= 90%)", rep["removed_floaters"] >= 0.9 * len(floaters),
                    f"{rep['removed_floaters']} removed of {len(floaters)} floaters")
        ok &= check("room points kept (>= 97%)", len(kept) >= 0.97 * n_room, f"{len(kept)} of {n_room}")
        # Pixels must not move under the turn.
        M = res["clean"]["transform"]  # exact transform (the report's yaw is rounded)
        probe = pts[rng.choice(n, 2000, replace=False)]
        turned = probe @ M[:3, :3].T + M[:3, 3]
        err = 0.0
        for i in range(len(ext)):
            front = (probe @ ext[i, :, :3].T + ext[i, :, 3])[:, 2] > 0.3  # skip points near the camera plane
            new_ext = res["clean"]["extrinsic"][i].astype(np.float64)
            err = max(err, np.abs(project(probe[front], ext[i], K) - project(turned[front], new_ext, K)).max())
        ok &= check("cameras turned consistently", err < 1e-2, f"max pixel shift {err:.1e}")

    # Edge streak detector: a 1 m -> 3 m depth step with one smeared pixel between.
    depth = np.ones((1, 5, 7))
    depth[:, :, 4:] = 3.0
    depth[:, :, 3] = 2.0
    m = edge_mask(depth, rel=0.05)[0]
    ok &= check("edge pixels flagged at the depth step", m[:, 2:5].all() and not m[:, :2].any() and not m[:, 5:].any())

    if not ok:
        raise SystemExit(1)
    print("ALL PASSED")


if __name__ == "__main__":
    main()
