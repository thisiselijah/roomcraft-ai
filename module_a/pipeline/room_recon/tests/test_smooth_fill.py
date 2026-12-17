"""Holes left in the shown surface are closed smoothly; open edges are not.

A floor (2 x 2 m) with a 40 cm square hole and a wall along x = 0, 1 m high with an open top,
as a fused surface would be. The hole must be closed on the floor's plane; nothing may be added
over the floor or the wall (doubling them), above the wall's top, or behind it (the open top
is the wall's end, not a hole).
Run: python -m room_recon.tests.test_smooth_fill
"""
import os
import tempfile

import numpy as np
import trimesh

from room_recon import smooth_fill

FAILED = []
CAM_H = 1.4  # so model units are metres


def check(name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'}  {name} {detail}")
    if not ok:
        FAILED.append(name)


def sheet(origin, e1, e2, n1, n2, step, skip=None):
    """Grid of quads origin + i*step*e1 + j*step*e2 (normal e1 x e2); skip(i, j) drops a quad."""
    V = np.array([origin + i * step * e1 + j * step * e2 for i in range(n1 + 1) for j in range(n2 + 1)])
    F = []
    for i in range(n1):
        for j in range(n2):
            if skip is not None and skip(i, j):
                continue
            a, b, c, d = i * (n2 + 1) + j, (i + 1) * (n2 + 1) + j, (i + 1) * (n2 + 1) + j + 1, i * (n2 + 1) + j + 1
            F += [[a, b, c], [a, c, d]]
    return V, np.array(F)


def scene(step=0.02):
    n = int(round(2.0 / step))
    hole = (0.8, 1.2)  # the hole in the floor, x and y

    def in_hole(i, j):
        x, y = (i + 0.5) * step, (j + 0.5) * step
        return hole[0] < x < hole[1] and hole[0] < y < hole[1]

    fv, ff = sheet(np.zeros(3), np.array([1.0, 0, 0]), np.array([0, 1.0, 0]), n, n, step, in_hole)  # normal +z
    wv, wf = sheet(np.zeros(3), np.array([0, 1.0, 0]), np.array([0, 0, 1.0]), n, n // 2, step)  # normal +x
    mesh = trimesh.util.concatenate([trimesh.Trimesh(fv, ff, process=False), trimesh.Trimesh(wv, wf, process=False)])
    mesh.visual.vertex_colors = np.tile([120, 120, 120, 255], (len(mesh.vertices), 1))
    return mesh, hole


def main():
    mesh, hole = scene()
    none = np.zeros((0, 3))
    out = smooth_fill.fill(mesh, none, none, np.zeros((0, 3), np.uint8), CAM_H)
    check("something was added", out is not None)
    if out is None:
        raise SystemExit(1)
    c = out.triangles_center
    a = out.area_faces
    in_hole = (c[:, 0] > hole[0]) & (c[:, 0] < hole[1]) & (c[:, 1] > hole[0]) & (c[:, 1] < hole[1])
    full = (hole[1] - hole[0]) ** 2
    check("the hole is closed", a[in_hole].sum() >= 0.6 * full, f"({a[in_hole].sum():.3f} of {full:.3f} m2)")
    check("on the floor's plane", np.abs(c[in_hole, 2]).max() < 0.03, f"({np.abs(c[in_hole, 2]).max() * 100:.1f} cm off)")
    # Seen from above, nothing of the hole is left open.
    from room_recon.smooth_fill import top_gaps

    shown = trimesh.util.concatenate([mesh, out])
    p, fi = trimesh.sample.sample_surface(shown, int(shown.area / (CAM_H / 400) ** 2), seed=0)
    left = top_gaps(p, np.full((len(p), 3), 120, np.uint8), CAM_H)
    left_area = 0.0 if left is None else left.area
    check("nothing seen through from above", left_area < 0.002, f"({left_area * 1e4:.0f} cm2 open)")
    elsewhere = a[~in_hole].sum()
    check("nothing over the floor or wall, above or behind the wall", elsewhere < 0.1 * full,
          f"({elsewhere:.3f} m2 outside the hole; top {c[:, 2].max():.2f} m, back {c[:, 0].min():.2f} m)")
    check("colour of the surface around", np.abs(np.asarray(out.visual.vertex_colors)[:, :3].astype(int) - 120).max() <= 5)

    # Into the SpatialLM cloud, flagged 2; run twice, they are replaced, not added twice.
    from room_recon.plane_fill import SMOOTH, read_ply, write_ply

    with tempfile.TemporaryDirectory() as run_dir:
        os.makedirs(os.path.join(run_dir, "holes"))
        path = os.path.join(run_dir, "holes", "room_filled.ply")
        write_ply(path, np.asarray(mesh.vertices), np.full((len(mesh.vertices), 3), 120, np.uint8),
                  np.zeros(len(mesh.vertices), np.uint8))
        smooth_fill._to_filled_cloud(run_dir, out, CAM_H / 70)
        n1 = int((read_ply(path, raw=True)[2] == SMOOTH).sum())
        smooth_fill._to_filled_cloud(run_dir, out, CAM_H / 70)
        pts, _, flag = read_ply(path, raw=True)
        n2 = int((flag == SMOOTH).sum())
        check("its points go into room_filled.ply flagged 2, once", n1 > 0 and n1 == n2
              and (flag == 0).sum() == len(mesh.vertices), f"({n1}, then {n2})")
    print("ALL PASSED" if not FAILED else f"FAILED: {FAILED}")
    raise SystemExit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
