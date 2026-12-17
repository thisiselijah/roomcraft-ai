"""Synthetic check for align_floor: a room whose bed top has more points than the visible floor.

The room is built in a known z-up frame, then scrambled with a random scale, rotation and
translation (as VGGT's arbitrary frame would be). After alignment the floor must be z = 0
and every known height must come back multiplied by that scale.

Run from the repository root:
    python -m room_recon.tests.test_align_floor
"""
import json
import os
import subprocess
import sys
import tempfile

import numpy as np
from scipy.spatial.transform import Rotation

from room_recon.geometry import apply_similarity, camera_centers


def box_top(rng, x0, x1, y0, y1, z, n):
    return np.column_stack([rng.uniform(x0, x1, n), rng.uniform(y0, y1, n), np.full(n, z)])


def wall(rng, p0, p1, height, n):
    s = rng.uniform(0, 1, n)[:, None]
    xy = p0 + s * (p1 - p0)
    return np.column_stack([xy, rng.uniform(0, height, n)])


def make_room(rng):
    density = 4000  # points per square metre
    floor = box_top(rng, 0, 4, 0, 5, 0.0, 20 * density)
    # Most of the floor is hidden under furniture; keep only a 1 x 3 m visible strip.
    floor = floor[(floor[:, 0] > 2.5) & (floor[:, 0] < 3.5) & (floor[:, 1] > 1) & (floor[:, 1] < 4)]
    bed = box_top(rng, 0.2, 2.2, 0.5, 2.5, 0.5, 4 * density)        # 4 m^2, more points than the floor
    table = box_top(rng, 0.5, 1.7, 3.5, 4.3, 0.75, int(0.96 * density))
    walls = np.vstack([
        wall(rng, np.array([0, 0]), np.array([4, 0]), 2.6, 4 * density),
        wall(rng, np.array([4, 0]), np.array([4, 5]), 2.6, 5 * density),
        wall(rng, np.array([0, 5]), np.array([4, 5]), 2.6, 4 * density),
        wall(rng, np.array([0, 0]), np.array([0, 5]), 2.6, 5 * density),
    ])
    points = np.vstack([floor, bed, table, walls])
    points += rng.normal(0, 0.004, points.shape)  # 4 mm noise
    return points, len(floor)


def make_cameras(rng, n=30, height=1.4):
    """Handheld phone walking around the room, pitched down 15-35 degrees, slight roll."""
    extrinsic = []
    for i in range(n):
        yaw = 2 * np.pi * i / n
        centre = np.array([2 + 1.2 * np.cos(yaw), 2.5 + 1.5 * np.sin(yaw), height + rng.normal(0, 0.05)])
        pitch, roll = np.radians(rng.uniform(15, 35)), np.radians(rng.normal(0, 3))
        look = yaw + np.pi + rng.normal(0, 0.3)  # face roughly toward the room centre
        forward = np.array([np.cos(look) * np.cos(pitch), np.sin(look) * np.cos(pitch), -np.sin(pitch)])
        right = np.cross(forward, [0, 0, 1.0])
        right /= np.linalg.norm(right)
        down = np.cross(forward, right)
        R_c2w = Rotation.from_rotvec(roll * forward).as_matrix() @ np.column_stack([right, down, forward])
        R_w2c = R_c2w.T
        extrinsic.append(np.column_stack([R_w2c, -R_w2c @ centre]))
    return np.array(extrinsic)


def run_case(points, n_floor, extrinsic, s0, R0, t0):
    """Scramble into an arbitrary "VGGT" frame, align, and compare with the known room."""
    vggt_points, vggt_extrinsic = apply_similarity(points, extrinsic, s0, R0, t0)

    n = len(vggt_points)
    K = np.array([[500.0, 0, 259], [0, 500.0, 175], [0, 0, 1]])
    with tempfile.TemporaryDirectory() as tmp:
        npz = os.path.join(tmp, "vggt.npz")
        np.savez(
            npz,
            images=np.full((1, n, 1, 3), 128, np.uint8),
            extrinsic=vggt_extrinsic.astype(np.float32),
            intrinsic=np.repeat(K[None], len(extrinsic), 0).astype(np.float32),
            depth=np.full((1, n, 1), 2.0 * s0, np.float32),
            depth_conf=np.full((1, n, 1), 5.0, np.float32),
            world_points=vggt_points.reshape(1, n, 1, 3).astype(np.float32),
        )
        out = os.path.join(tmp, "aligned")
        subprocess.run([sys.executable, "-m", "room_recon.align_floor", "--input", npz, "--out", out, "--conf-percentile", "0"],
                       check=True, stdout=subprocess.DEVNULL)
        aligned = np.load(os.path.join(out, "aligned.npz"))
        with open(os.path.join(out, "transform.json")) as f:
            checks = json.load(f)["checks"]

    z = aligned["world_points"].reshape(-1, 3)[:, 2].astype(np.float64)
    true_z = points[:, 2]
    floor_z = z[:n_floor]
    cam_z = camera_centers(aligned["extrinsic"].astype(np.float64))[:, 2]

    results = {
        "floor median |z|": (abs(np.median(floor_z)), 0.003 * s0),
        "max |z - s0 * true z| for all points": (np.abs(z - s0 * true_z).max(), 0.03 * s0),
        "max camera height error": (np.abs(cam_z - s0 * camera_centers(extrinsic)[:, 2]).max(), 0.01 * s0),
        "pixel shift": (checks["max_pixel_shift_after_transform"], 1e-3),
    }
    ok = True
    for name, (value, tol) in results.items():
        passed = value <= tol
        ok &= passed
        print(f"  {'PASS' if passed else 'FAIL'}  {name}: {value:.2e} (limit {tol:.2e})")
    return ok


def main():
    rng = np.random.default_rng(1)
    points, n_floor = make_room(rng)
    extrinsic = make_cameras(rng)
    print(f"floor points {n_floor}, bed points {4 * 4000} (bed has more points than the visible floor)")

    ok = True
    for seed, s0 in [(7, 0.37), (11, 1.0), (23, 2.5), (42, 0.08)]:
        case = np.random.default_rng(seed)
        R0 = Rotation.random(random_state=seed).as_matrix()
        t0 = case.uniform(-3, 3, 3)
        print(f"case seed={seed} scale={s0}")
        ok &= run_case(points, n_floor, extrinsic, s0, R0, t0)
    if not ok:
        raise SystemExit(1)
    print("ALL PASSED")


if __name__ == "__main__":
    main()
