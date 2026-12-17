"""The COLMAP export reprojects every pixel onto itself and is in metres.

Uses the ray-traced room of test_holes_scene (units already metres, camera at 1.4 m), exported
with a scale of 2 so the scaling is exercised. Run: python -m room_recon.tests.test_export
"""
import os
import tempfile

import numpy as np
import pycolmap

from room_recon.export import write_colmap
from room_recon.tests.test_holes_scene import scene_clean

FAILED = []


def check(name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'}  {name} {detail}")
    if not ok:
        FAILED.append(name)


def main():
    clean, _, hw = scene_clean()
    scale = 2.0
    pts = clean["world_points"][::50].astype(np.float64) * scale
    cols = clean["colors"][::50]
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "colmap")
        n = write_colmap(out, clean, scale, os.path.join(tmp, "no_frames"), pts, cols, log=lambda *a: None)
        rec = pycolmap.Reconstruction(os.path.join(out, "sparse", "0"))
        check("pycolmap reads the model", rec.num_images() == n == len(clean["extrinsic"]) and rec.num_points3D() == len(pts),
              f"({rec.num_images()} images, {rec.num_points3D()} points)")
        check("images written", len(os.listdir(os.path.join(out, "images"))) == n)
        names = [str(p) for p in clean["image_paths"]]
        worst = 0.0
        h, w = hw
        for img in rec.images.values():
            f = names.index(img.name)
            cam = rec.cameras[img.camera_id]
            vs, us = np.mgrid[5:h:15, 5:w:15]
            P = clean["grid_points"][f][vs, us].astype(np.float64) * scale
            ok = np.isfinite(P).all(axis=-1)
            X = P[ok] @ img.cam_from_world.rotation.matrix().T + img.cam_from_world.translation
            fx, fy, cx, cy = cam.params
            u, v = fx * X[:, 0] / X[:, 2] + cx, fy * X[:, 1] / X[:, 2] + cy
            # the synthetic scene casts its rays through pixel centres (u + 0.5, v + 0.5)
            worst = max(worst, float(np.hypot(u - (us[ok] + 0.5), v - (vs[ok] + 0.5)).max()))
        check("every pixel reprojects onto itself", worst < 0.05, f"(worst {worst:.4f} px)")
        centre_z = [(-img.cam_from_world.rotation.matrix().T @ img.cam_from_world.translation)[2]
                    for img in rec.images.values()]
        check("cameras are at the scaled height", abs(np.median(centre_z) - 1.4 * scale) < 0.01,
              f"(median {np.median(centre_z):.2f} m, expected {1.4 * scale:.2f})")
    print("ALL PASSED" if not FAILED else f"FAILED: {FAILED}")
    raise SystemExit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
