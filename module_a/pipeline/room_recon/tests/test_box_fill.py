"""Unseen faces of box-shaped furniture are closed; furniture on legs and seen-empty space are not.

Uses the ray-traced room of test_holes_scene: the cameras film from the front half, so the solid
sofa's back is never seen. It must be closed on the sofa's back plane; the table (a top on four
legs) must not become a box, and no square may lie where a camera saw through.
Run: python -m room_recon.tests.test_box_fill
"""
import numpy as np

from room_recon import box_fill
from room_recon.fill_holes import analyse
from room_recon.tests.test_holes_scene import furniture, scene_clean

FAILED = []


def check(name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'}  {name} {detail}")
    if not ok:
        FAILED.append(name)


def main():
    clean, _, _ = scene_clean()
    a = analyse(clean)
    corners, colours, names = box_fill.patches(clean, a)
    centres = corners.mean(axis=1)
    (slo, shi) = furniture()[0]  # the sofa
    (tlo, thi) = furniture()[1]  # the table top
    v = a["voxel"]
    back = (np.abs(centres[:, 1] - shi[1]) < v) & (centres[:, 0] > slo[0]) & (centres[:, 0] < shi[0]) \
        & (centres[:, 2] < shi[2])
    area = back.sum() * v * v
    full = (shi[0] - slo[0]) * shi[2]
    check("the sofa's unseen back is closed", area >= 0.6 * full, f"({area:.2f} of {full:.2f} m2)")
    on_back_plane = np.abs(corners[back][..., 1] - shi[1]).max() if back.any() else np.inf
    check("on the sofa's back plane", on_back_plane < v, f"({on_back_plane * 100:.1f} cm off)")
    by_table = (centres[:, 0] > tlo[0] - v) & (centres[:, 0] < thi[0] + v) & (centres[:, 1] > tlo[1] - v) \
        & (centres[:, 1] < thi[1] + v)
    check("the table on legs is not boxed in", not by_table.any(), f"({by_table.sum()} squares)")
    ijk, inb = a["grid"].index(centres)
    in_free = int(a["free"][tuple(ijk[inb].T)].sum())
    check("nothing where a camera saw through", in_free == 0, f"({in_free} squares)")
    check("squares take the sofa's colour", len(colours) and np.ptp(colours.astype(int), axis=0).max() <= 40)
    print("ALL PASSED" if not FAILED else f"FAILED: {FAILED}")
    raise SystemExit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
