"""TSDF fusion: the fused surface lies on the true surfaces and a mid-air blob is voted away.

Uses the ray-traced room of test_holes_scene. Run: python -m room_recon.tests.test_fuse
"""
import numpy as np
from scipy.spatial import cKDTree

from room_recon import fuse
from room_recon.geometry import camera_centers
from room_recon.tests.test_holes_scene import scene_clean

FAILED = []


def check(name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'}  {name} {detail}")
    if not ok:
        FAILED.append(name)


def main():
    clean, K, hw = scene_clean()
    truth = clean["grid_points"].reshape(-1, 3).astype(np.float64)
    truth = truth[np.isfinite(truth).all(axis=1)]

    # A blob of wrong depth in one frame: a patch of pixels pulled 40 % towards the camera,
    # into space the other frames see through.
    f = 4
    ext = clean["extrinsic"][f].astype(np.float64)
    c = camera_centers(ext[None])[0]
    gp = clean["grid_points"][f].astype(np.float64)
    patch = (slice(40, 70), slice(60, 100))
    gp[patch] = c + 0.6 * (gp[patch] - c)
    clean["grid_points"][f] = gp.astype(np.float32)
    blob = gp[patch].reshape(-1, 3)

    (tsdf, weight), lo, voxel = fuse.integrate(clean, voxel_rel=1 / 50, log=lambda *a: None, device="cpu")
    support = clean["grid_points"][clean["grid_keep"]]  # the measured points, blob included
    mesh = fuse.extract(tsdf, weight, lo, voxel, support=support)
    check("a surface is extracted", mesh is not None and len(mesh.faces) > 1000,
          f"({0 if mesh is None else len(mesh.faces):,} faces)")
    if mesh is None:
        return
    V = np.asarray(mesh.vertices)
    d, _ = cKDTree(truth).query(V)
    check("fused surface lies on the true surfaces", np.median(d) < 0.5 * voxel and np.percentile(d, 95) < 1.5 * voxel,
          f"(median {np.median(d) * 100:.1f} cm, 95% {np.percentile(d, 95) * 100:.1f} cm; voxel {voxel * 100:.1f} cm)")
    near_blob = (cKDTree(V).query(blob)[0] < 1.5 * voxel).mean()
    check("mid-air blob voted away", near_blob < 0.05, f"({near_blob * 100:.1f}% of the blob still has surface)")
    print("ALL PASSED" if not FAILED else f"FAILED: {FAILED}")
    raise SystemExit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
