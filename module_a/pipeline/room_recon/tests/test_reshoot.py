"""Checks for the reshoot guide: camera pose, direction words and the full guide on a ray-traced room.

Run: python -m room_recon.tests.test_reshoot
"""
import numpy as np

from room_recon.geometry import camera_centers, camera_forward_vectors
from room_recon.reshoot import instructions, look_at

FAILED = []


def check(name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'}  {name} {detail}")
    if not ok:
        FAILED.append(name)


def test_look_at():
    p, t = np.array([1.0, 2.0, 1.4]), np.array([3.0, 5.0, 0.0])
    E = look_at(p, t)
    R = E[:, :3]
    check("look_at: rotation is orthonormal", np.allclose(R @ R.T, np.eye(3), atol=1e-9))
    check("look_at: camera sits at the spot", np.allclose(camera_centers(E[None])[0], p))
    cam = R @ t + E[:, 3]
    check("look_at: target is straight ahead", abs(cam[0]) < 1e-9 and abs(cam[1]) < 1e-9 and cam[2] > 0)
    up_in_cam = R @ np.array([0.0, 0.0, 1.0])
    check("look_at: no roll (world up points image-up)", up_in_cam[1] < 0 and abs(up_in_cam[0]) < 1e-9)


def test_words():
    h = 1.4  # cam_h = 1.4 units, so 1 unit = 1 m
    key = look_at(np.array([0.0, 0.0, h]), np.array([0.0, 5.0, h]))[None]  # at origin facing +y
    times = np.array([12.0])

    # 1 m to the right, facing back (-y), looking down at the floor
    E = look_at(np.array([1.0, 0.0, h]), np.array([1.0, -1.5, 0.0]))
    text, n = instructions(E, key, times, h, "floor", 0.0)
    check("words: move right", "往右走約 1.0 公尺" in text, text)
    check("words: turn around", "轉身朝向後方" in text, text)
    check("words: tilt down", "鏡頭往下" in text and n["pitch_deg"] < -30, text)
    check("words: start from the video frame", "第 12 秒" in text, text)

    # 1 m forward, turning left 90 degrees (+y to -x), level
    E = look_at(np.array([0.0, 1.0, h]), np.array([-3.0, 1.0, h]))
    text, n = instructions(E, key, times, h, "object", 0.8)
    check("words: move forward", "往前走約 1.0 公尺" in text, text)
    check("words: turn left 90", "向左轉約 90°" in text, text)
    check("words: no tilt when level", "鏡頭往" not in text, text)


def test_scene():
    """Full guide on the ray-traced room of test_holes_scene: areas found, spots inside the room
    and seeing their area."""
    from room_recon.fill_holes import analyse, hole_targets
    from room_recon.reshoot import areas, best_view
    from room_recon.tests.test_holes_scene import scene_clean

    clean, _, _ = scene_clean()
    a = analyse(clean)
    targets, _ = hole_targets(a)
    groups, kind = areas(a, np.ones(len(targets), bool))
    check("scene: hole areas found", len(groups) > 0, f"({len(groups)} areas)")
    g = groups[0]
    E, seen = best_view(a, targets[g], clean["intrinsic"][0].astype(float), tuple(clean["image_hw"]),
                        clean["extrinsic"].astype(float))
    check("scene: a spot is found", E is not None)
    if E is None:
        return
    p = camera_centers(E[None])[0]
    lo, hi = a["grid"].lo, a["grid"].lo + np.array(a["grid"].shape) * a["voxel"]
    check("scene: spot inside the room", np.all(p[:2] > lo[:2]) and np.all(p[:2] < hi[:2]), f"{p.round(2)}")
    check("scene: spot sees most of its area", seen >= 0.5, f"({seen:.2f})")
    f = camera_forward_vectors(E[None])[0]
    check("scene: looks towards the area", f @ (targets[g].mean(0) - p) > 0)


if __name__ == "__main__":
    test_look_at()
    test_words()
    test_scene()
    print("ALL PASSED" if not FAILED else f"FAILED: {FAILED}")
    raise SystemExit(1 if FAILED else 0)
