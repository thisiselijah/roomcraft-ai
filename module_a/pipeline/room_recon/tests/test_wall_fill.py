"""Walls are completed from the floor to one height; an open door the cameras saw through stays open.

A ray-traced room (4 x 5 m, 2.6 m high) with a bed against the left wall and an open door in the
far wall, leading into a second room. Cameras at 1.4 m in the front half film it, looking in and
down: the wall's foot behind the bed and the walls' upper parts are never seen. The wall behind
the bed must be closed on the wall's plane; every square must lie on a wall plane, none in the
room; the doorway (seen through) must stay open.
Run: python -m room_recon.tests.test_wall_fill
"""
import numpy as np

from room_recon import wall_fill
from room_recon.fill_holes import analyse
from room_recon.tests.test_holes_scene import look_at

ROOM = (np.array([0.0, 0.0, 0.0]), np.array([4.0, 5.0, 2.6]))
NEXT = (np.array([1.5, 5.0, 0.0]), np.array([4.0, 7.0, 2.6]))  # the room behind the door
DOOR = (2.5, 3.4, 2.0)  # x from, x to, height; in the far wall (y = 5)
BED = (np.array([0.0, 2.6, 0.0]), np.array([1.6, 4.6, 0.5]))
WALL_RGB, BED_RGB, FLOOR_RGB = (220, 205, 180), (150, 40, 40), (110, 110, 110)
FAILED = []


def check(name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'}  {name} {detail}")
    if not ok:
        FAILED.append(name)


def _exit(origin, dirs, box):
    with np.errstate(divide="ignore", invalid="ignore"):
        inv = 1.0 / dirs
        t1, t2 = (box[0] - origin) * inv, (box[1] - origin) * inv
    return np.min(np.maximum(t1, t2), axis=1)


def _enter(origin, dirs, box):
    with np.errstate(divide="ignore", invalid="ignore"):
        inv = 1.0 / dirs
        t1, t2 = (box[0] - origin) * inv, (box[1] - origin) * inv
    near, far = np.max(np.minimum(t1, t2), axis=1), np.min(np.maximum(t1, t2), axis=1)
    return np.where((near <= far) & (near > 1e-6), near, np.inf)


def render(ext, K, hw):
    h, w = hw
    v, u = np.mgrid[0:h, 0:w]
    pix = np.stack([(u + 0.5 - K[0, 2]) / K[0, 0], (v + 0.5 - K[1, 2]) / K[1, 1], np.ones_like(u, float)], -1)
    R = ext[:, :3].T
    c = -R @ ext[:, 3]
    d = pix.reshape(-1, 3) @ R.T
    d /= np.linalg.norm(d, axis=1, keepdims=True)
    t = _exit(c, d, ROOM)
    p = c + d * t[:, None]
    through = (np.abs(p[:, 1] - ROOM[1][1]) < 1e-6) & (p[:, 0] > DOOR[0]) & (p[:, 0] < DOOR[1]) & (p[:, 2] < DOOR[2])
    t = np.where(through, _exit(c, d, NEXT), t)
    tb = _enter(c, d, BED)
    bed = tb < t
    t = np.where(bed, tb, t)
    p = c + d * t[:, None]
    col = np.where(p[:, 2:3] < 1e-3, FLOOR_RGB, WALL_RGB)
    col[bed] = BED_RGB
    return p.reshape(h, w, 3), col.reshape(h, w, 3).astype(np.uint8)


def scene():
    hw = (120, 160)
    K = np.array([[110.0, 0, 80], [0, 110.0, 60], [0, 0, 1]])
    exts = []
    for x in np.linspace(0.6, 3.4, 8):
        for y in (0.6, 1.4):
            for tx in (0.3, 2.0, 3.7):  # looking left, ahead and right
                exts.append(look_at(np.array([x, y, 1.4]), np.array([tx, 4.0, 0.3])))
    exts = np.array(exts)
    out = [render(e, K, hw) for e in exts]
    gp = np.stack([o[0] for o in out]).astype(np.float32)
    gc = np.stack([o[1] for o in out])
    n = len(exts)
    world = gp.reshape(-1, 3) + np.random.default_rng(0).normal(0, 0.003, (gp.size // 3, 3))
    return {"world_points": world.astype(np.float32), "grid_points": gp, "grid_keep": np.ones(gp.shape[:3], bool),
            "grid_colors": gc, "colors": gc.reshape(-1, 3), "extrinsic": exts.astype(np.float32),
            "intrinsic": np.repeat(K[None], n, 0).astype(np.float32), "image_hw": np.array(hw),
            "depth_conf": np.ones(len(world), np.float32),
            "image_paths": np.array([f"frame_{i:06d}.jpg" for i in range(n)])}


def main():
    clean = scene()
    a = analyse(clean)
    v = a["voxel"]
    corners, colours, names = wall_fill.patches(clean, a)
    print(f"voxel {v:.3f} m, walls {a['walls']}, {len(corners)} wall squares")
    c = corners.mean(axis=1)

    # The wall behind the bed (x = 0, y 2.6 .. 4.6, z 0 .. 0.5).
    behind = (np.abs(c[:, 0]) < v) & (c[:, 1] > BED[0][1]) & (c[:, 1] < BED[1][1]) & (c[:, 2] < BED[1][2])
    area = behind.sum() * v * v
    full = (BED[1][1] - BED[0][1]) * BED[1][2]
    check("the wall's foot behind the bed is closed", area >= 0.6 * full, f"({area:.2f} of {full:.2f} m2)")

    # Every square on a wall plane, none in the room: this room's x = 0, x = 4, y = 0, y = 5, or the
    # walls of the room behind the door seen through it (x = 1.5, y = 7).
    planes = [(0, 0.0), (0, 4.0), (1, 0.0), (1, 5.0), (0, 1.5), (1, 7.0)]
    to_wall = np.min(np.stack([np.abs(corners[..., ax] - p).max(1) for ax, p in planes]), axis=0)
    check("squares lie on the walls", len(c) and to_wall.max() < 0.03, f"(at most {to_wall.max() * 100:.1f} cm off)")
    ijk, inb = a["grid"].index(c)
    in_free = int(a["free"][tuple(ijk[inb].T)].sum())
    check("nothing where a camera saw through", in_free == 0, f"({in_free} squares)")
    door = (np.abs(c[:, 1] - 5) < v) & (c[:, 0] > DOOR[0] + v) & (c[:, 0] < DOOR[1] - v) & (c[:, 2] < DOOR[2] - v)
    check("the open door stays open", door.sum() == 0, f"({door.sum()} squares)")

    # Up to one height: the walls' tops are filled up to the same height everywhere.
    top = corners[..., 2].max()
    check("walls closed up to one height", top > 1.6, f"(top {top:.2f} m)")
    check("squares take the wall colour", np.abs(np.median(colours.astype(int), axis=0) - WALL_RGB).max() <= 10,
          f"({np.median(colours, axis=0)})")
    print("ALL PASSED" if not FAILED else f"FAILED: {FAILED}")
    raise SystemExit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
