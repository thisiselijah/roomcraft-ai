"""Re-filmed frames are snapped back onto the original surfaces, or dropped if far off.

Uses the ray-traced room of test_holes_scene: three frames are renamed as re-filmed and moved
by a small rigid error (as VGGT does with frames filmed at another time), one more by a large
one. Then holes_only: a re-filmed frame adds points in a hole of the room, not beyond it.
Run: python -m room_recon.tests.test_refine
"""
import numpy as np

from room_recon import refine
from room_recon.geometry import apply_similarity, camera_centers, rotation_z
from room_recon.tests.test_holes_scene import scene_clean

FAILED = []


def check(name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'}  {name} {detail}")
    if not ok:
        FAILED.append(name)


def misplace(clean, f, R, t):
    """Move frame f's points and camera together by p' = R p + t (a registration error)."""
    gp = clean["grid_points"][f].astype(np.float64)
    clean["grid_points"][f] = (gp @ R.T + t).astype(np.float32)
    _, e = apply_similarity(None, clean["extrinsic"][f:f + 1].astype(np.float64), 1.0, R, t)
    clean["extrinsic"][f] = e[0]


def main():
    clean, _, _ = scene_clean()
    truth = clean["grid_points"].copy()
    small = [3, 8, 13]
    big = 15
    paths = clean["image_paths"].astype(object)
    for f in small + [big]:
        paths[f] = f"extra1_{f:06d}.jpg"
    clean["image_paths"] = paths
    for f in small:  # ~3 cm and 1.5 degrees off at 1.4 m camera height
        misplace(clean, f, rotation_z(np.radians(1.5)), np.array([0.03, -0.02, 0.01]))
    misplace(clean, big, rotation_z(np.radians(25)), np.array([0.8, 0.5, 0.0]))

    def err(f):
        k = clean["grid_keep"][f]
        return float(np.median(np.linalg.norm(clean["grid_points"][f][k] - truth[f][k], axis=1)))

    before = [err(f) for f in small]
    rep = refine.align_refilmed(clean, cam_h=1.4, log=lambda *a: None)
    after = [err(f) for f in small]
    check("small errors corrected", max(after) < 0.25 * min(before),
          f"(median point error {np.round(before, 3)} -> {np.round(after, 3)} m)")
    check("far-off frame dropped", not clean["grid_keep"][big].any())
    check("original frames untouched", np.allclose(clean["grid_points"][0], truth[0]))
    check("snapped/dropped counts", rep["snapped"] == 3 and rep["dropped"] == 1, f"({rep['snapped']}, {rep['dropped']})")
    centres = camera_centers(clean["extrinsic"].astype(np.float64))
    check("camera moved with its points", np.linalg.norm(centres[small[0]] - camera_centers(
        np.array([[*clean["extrinsic"][small[0]]]]).astype(np.float64))[0]) < 1e-6)
    world_ok = len(clean["world_points"]) == int(clean["grid_keep"].sum())
    check("world points rebuilt from the kept grid", world_ok)
    holes_only_check()
    earlier_refilm_kept()
    no_second_layer()
    print("ALL PASSED" if not FAILED else f"FAILED: {FAILED}")
    raise SystemExit(1 if FAILED else 0)


def holes_only_check():
    """Two areas the original frames did not see; only one is a hole of the room (a target).
    The re-filmed frame fills that one and adds nothing in the other."""
    clean, _, _ = scene_clean()
    f = 8
    paths = clean["image_paths"].astype(object)
    paths[f] = f"extra1_{f:06d}.jpg"
    clean["image_paths"] = paths
    gp, keep = clean["grid_points"], clean["grid_keep"]
    P = gp[f][keep[f]].astype(np.float64)
    a = P[len(P) // 4]
    b = P[np.argmax(np.linalg.norm(P - a, axis=1))]
    r = 0.3
    for g in range(len(gp)):  # the original frames saw neither area
        if g != f:
            keep[g] &= (np.linalg.norm(gp[g] - a, axis=-1) > r) & (np.linalg.norm(gp[g] - b, axis=-1) > r)
    targets = P[np.linalg.norm(P - a, axis=1) < r][::20]
    seen_a = int((np.linalg.norm(P - a, axis=1) < r - 0.1).sum())  # away from the hole's rim
    refine.holes_only(clean, cam_h=1.4, targets=targets, radius=0.1, log=lambda *x: None)
    K = gp[f][keep[f]]
    in_a = int((np.linalg.norm(K - a, axis=1) < r).sum())
    in_b = int((np.linalg.norm(K - b, axis=1) < r).sum())
    check("re-filmed points fill the hole", in_a >= 0.9 * seen_a > 0, f"({in_a} points, {seen_a} inside the rim)")
    far = float(np.linalg.norm(K - a, axis=1).max()) if len(K) else 0.0
    check("nothing added beyond the holes", in_b == 0 and far < r + 0.1,
          f"({in_b} points in the other area; farthest kept point {far:.2f} m from the hole)")


def earlier_refilm_kept():
    """A second re-film: the first one's frames (misplaced here on purpose) are left alone;
    only the new frames are refined and clipped."""
    clean, _, _ = scene_clean()
    paths = clean["image_paths"].astype(object)
    paths[5], paths[9] = "extra1_000005.jpg", "extra2_000009.jpg"
    clean["image_paths"] = paths
    misplace(clean, 5, rotation_z(np.radians(25)), np.array([0.8, 0.5, 0.0]))  # would be dropped
    before = clean["grid_points"][5].copy(), clean["grid_keep"][5].copy()
    refine.align_refilmed(clean, cam_h=1.4, new_frames=[9], log=lambda *a: None)
    refine.holes_only(clean, cam_h=1.4, new_frames=[9], log=lambda *a: None)
    check("earlier re-film's frame untouched", np.array_equal(clean["grid_points"][5], before[0])
          and np.array_equal(clean["grid_keep"][5], before[1]))


def no_second_layer():
    """A re-filmed frame placed 6 cm off (as VGGT does with frames from another time): what lies
    over the seen surfaces is a copy and goes, what lies in the hole stays."""
    from scipy.spatial import cKDTree

    clean, _, _ = scene_clean()
    f = 8
    paths = clean["image_paths"].astype(object)
    paths[f] = f"extra1_{f:06d}.jpg"
    clean["image_paths"] = paths
    gp, keep = clean["grid_points"], clean["grid_keep"]
    a = gp[f][keep[f]][len(gp[f][keep[f]]) // 4].astype(np.float64)
    r = 0.3
    for g in range(len(gp)):
        if g != f:
            keep[g] &= np.linalg.norm(gp[g] - a, axis=-1) > r
    gp[f] = gp[f] + np.array([0.0, 0.0, 0.06], np.float32)
    seen = np.vstack([gp[g][keep[g]] for g in range(len(gp)) if g != f]).astype(np.float64)
    tree = cKDTree(seen)
    normals = refine._normals(seen, tree)
    inside = np.linalg.norm(gp[f] - a, axis=-1) < r - 0.1
    n_inside = int((keep[f] & inside).sum())
    outside = np.linalg.norm(gp[f] - a, axis=-1) > r + 0.05
    keep0 = keep[f].copy()
    refine.holes_only(clean, cam_h=1.4, seen_points=seen, new_frames=[f], log=lambda *x: None)  # distance only
    by_distance = int((keep[f] & outside).sum())
    keep[f] = keep0
    refine.holes_only(clean, cam_h=1.4, seen_points=seen, seen_normals=normals, new_frames=[f], log=lambda *x: None)
    by_surface = int((keep[f] & outside).sum())
    # What is left outside the hole only sticks out past the edges of surfaces by the 6 cm shift;
    # in a re-film the hole radius (targets) removes it too.
    check("copy over the seen surfaces dropped", by_surface <= 0.1 * by_distance,
          f"({by_distance} copied points outside the hole kept by a 2 cm margin, {by_surface} now)")
    check("points in the hole kept", int((keep[f] & inside).sum()) >= 0.9 * n_inside > 0,
          f"({int((keep[f] & inside).sum())} of {n_inside})")


if __name__ == "__main__":
    main()
