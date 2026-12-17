"""Checks for fill_holes: pose interpolation and frame choice.

Hole detection and visibility are checked on a ray-traced room in test_holes_scene.

Run from the repository root:
    python -m room_recon.tests.test_fill_holes
"""
import numpy as np
from scipy.spatial.transform import Rotation

from room_recon.fill_holes import choose_frames, interpolate_cameras, new_direction, pose_similarity
from room_recon.geometry import camera_centers


def look_at(centre, target):
    """OpenCV world-to-camera extrinsic looking from centre to target, z up in the world."""
    fwd = target - centre
    fwd /= np.linalg.norm(fwd)
    right = np.cross(fwd, [0, 0, 1.0])
    right /= np.linalg.norm(right)
    down = np.cross(fwd, right)
    R_c2w = np.column_stack([right, down, fwd])
    return np.column_stack([R_c2w.T, -R_c2w.T @ centre])


def check(name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'}  {name} {detail}")
    return ok


def main():
    ok = True
    K = np.array([[200.0, 0, 160], [0, 200.0, 120], [0, 0, 1]])  # ~77 x 62 degree view

    # Interpolation: halfway between two cameras is halfway in position and rotation.
    e0 = look_at(np.array([0.0, 0, 1.4]), np.array([1.0, 0, 0]))
    e1 = look_at(np.array([2.0, 0, 1.4]), np.array([2.0, 1.0, 0]))
    valid, ext, _ = interpolate_cameras(np.array([0.0, 1.0]), np.stack([e0, e1]), np.stack([K, K]),
                                        np.array([0.5, 1.5]), max_rot_deg=120)
    r0, r1 = Rotation.from_matrix(e0[:, :3].T), Rotation.from_matrix(e1[:, :3].T)
    rm = Rotation.from_matrix(ext[0, :, :3].T)
    half = np.degrees((r0.inv() * r1).magnitude()) / 2
    ok &= check("interpolated centre is the midpoint", np.allclose(camera_centers(ext[:1])[0], [1.0, 0, 1.4]))
    ok &= check("interpolated rotation is halfway",
                abs(np.degrees((r0.inv() * rm).magnitude()) - half) < 1e-6
                and abs(np.degrees((rm.inv() * r1).magnitude()) - half) < 1e-6)
    ok &= check("query outside the keyframe times is rejected", valid.tolist() == [True, False])
    valid, _, _ = interpolate_cameras(np.array([0.0, 1.0]), np.stack([e0, e1]), np.stack([K, K]),
                                      np.array([0.5]), max_rot_deg=30)
    ok &= check("large rotation between keyframes is rejected", not valid[0])

    # Greedy: needs two views per hole and skips cameras with nearly the same view.
    vis = np.array([[1, 1, 0], [1, 1, 0], [0, 1, 1], [0, 0, 1]], bool)
    same = np.eye(4, dtype=bool)
    same[0, 1] = same[1, 0] = True  # cameras 0 and 1 are near-duplicates
    chosen, cover = choose_frames(vis, budget=10, views_per_hole=2, too_similar=same)
    ok &= check("near-duplicate of a pick is skipped", 1 not in chosen)
    ok &= check("stops when no frame adds coverage", sorted(chosen) == [0, 2, 3])
    ok &= check("coverage counted per hole", cover.tolist() == [1, 2, 2])

    base = look_at(np.array([0.0, 0, 1.4]), np.array([2.0, 0, 0]))
    near = look_at(np.array([0.05, 0, 1.4]), np.array([2.0, 0, 0]))
    moved = look_at(np.array([0.0, 0.5, 1.4]), np.array([2.0, 0.5, 0]))
    turned = look_at(np.array([0.0, 0, 1.4]), np.array([2.0, 0.6, 0]))
    sim = pose_similarity(np.stack([base]), np.stack([near, moved, turned]), cam_h=1.4)[0]
    ok &= check("pose similarity: near-duplicate / moved / turned", sim.tolist() == [True, False, False])

    # New direction: a hole a selected frame already saw needs a view at least 20 degrees off.
    target = np.zeros((2, 3))
    key = np.stack([look_at(np.array([0.0, -2.0, 1.0]), np.zeros(3))])
    key_vis = np.array([[True, False]])  # the key frame saw hole 0, not hole 1
    cands = np.stack([look_at(np.array([0.2, -2.0, 1.0]), np.zeros(3)), look_at(np.array([2.0, 0.0, 1.0]), np.zeros(3))])
    nd = new_direction(target, cands, key, key_vis)
    ok &= check("same direction as a frame that saw the hole adds nothing", nd[0].tolist() == [False, True])
    ok &= check("a direction 90 degrees off counts", nd[1].tolist() == [True, True])

    if not ok:
        raise SystemExit(1)
    print("ALL PASSED")


if __name__ == "__main__":
    main()
