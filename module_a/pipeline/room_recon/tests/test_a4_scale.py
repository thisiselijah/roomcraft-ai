"""A4 scale on a ray-traced room: an A4 sheet on the floor gives the true metres per unit, a white
square next to it is not taken for A4, and frames without the sheet give no scale.

The room (test_holes_scene, metres) is shrunk 3x to stand for VGGT's arbitrary units, so the
expected answer is 3.0 metres per unit. Run: python -m room_recon.tests.test_a4_scale
"""
import numpy as np

from room_recon import a4_scale
from room_recon.tests.test_holes_scene import furniture, look_at, render

FAILED = []
UNIT = 3.0  # metres per model unit in this test


def check(name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'}  {name} {detail}")
    if not ok:
        FAILED.append(name)


def inside_rect(P, centre, size, angle):
    c, s = np.cos(angle), np.sin(angle)
    d = P[..., :2] - centre
    u, v = d[..., 0] * c + d[..., 1] * s, -d[..., 0] * s + d[..., 1] * c
    return (np.abs(u) <= size[0] / 2) & (np.abs(v) <= size[1] / 2) & (np.abs(P[..., 2]) < 1e-3)


def scene(with_sheet=True):
    """Frames looking down at a sheet at (1.6, 1.6), 25 degrees turned, and a 30 cm white square."""
    hw = (360, 640)
    K = np.array([[500.0, 0, 320], [0, 500.0, 180], [0, 0, 1]])
    boxes = furniture()
    exts, cols, depth = [], [], []
    for x, y in [(1.2, 0.5), (1.9, 0.6), (2.4, 0.9), (1.0, 0.8), (2.0, 0.3)]:
        e = look_at(np.array([x, y, 1.4]), np.array([1.75, 1.75, 0.0]))
        pts, col = render(e, K, hw, boxes)
        if with_sheet:
            col[inside_rect(pts, np.array([1.6, 1.6]), a4_scale.A4, np.radians(25))] = 245
        col[inside_rect(pts, np.array([2.15, 1.95]), (0.3, 0.3), np.radians(-10))] = 245
        cam = pts @ e[:, :3].T + e[:, 3]
        exts.append(e)
        cols.append(col)
        depth.append(cam[..., 2])
    exts = np.array(exts)
    shrunk = exts.copy()
    shrunk[:, :, 3] /= UNIT  # the same cameras in units 3x smaller
    clean = {"extrinsic": shrunk, "intrinsic": np.repeat(K[None], len(exts), 0), "image_hw": np.array(hw),
             "grid_colors": np.stack(cols)}
    return clean, np.stack(depth) / UNIT


def main():
    clean, depth = scene()
    found = a4_scale.find(clean, None, depth=depth)
    scale, rep = a4_scale.estimate(found)
    check("sheet found in every frame", rep["frames"] == 5, f"({rep['frames']} of 5)")
    check("scale within 2 %", scale is not None and abs(scale / UNIT - 1) < 0.02,
          f"({scale if scale is None else round(scale, 4)} m per unit, true {UNIT})")
    sizes = [(round(np.linalg.norm(P[1] - P[0]) * UNIT, 3), round(np.linalg.norm(P[2] - P[1]) * UNIT, 3)) for _, _, P in found]
    check("only the A4 sheet is taken (not the square)", len(found) == 5, f"(sides in m: {sizes[:2]})")
    clean, depth = scene(with_sheet=False)
    scale, rep = a4_scale.estimate(a4_scale.find(clean, None, depth=depth))
    check("no sheet, no scale", scale is None, f"({rep.get('reason')})")
    print("ALL PASSED" if not FAILED else f"FAILED: {FAILED}")
    raise SystemExit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
