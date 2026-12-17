"""Hole detection on a ray-traced synthetic room with a sofa, a table and a chair.

Cameras film the room only from its front half, looking in. So the floor behind the solid
sofa and the back of the chair are never seen and must be reported as holes, while surfaces the
cameras face must not. A camera on the far side must see those holes; one beside the
filming cameras must not.

Run from the repository root:
    python -m room_recon.tests.test_holes_scene
"""
import numpy as np

from room_recon.fill_holes import SIDES, analyse, hole_targets, visibility
from room_recon.plane_fill import patches

ROOM = (np.array([0.0, 0.0, 0.0]), np.array([4.0, 5.0, 2.6]))
LEG = 0.05


def furniture():
    boxes = [(np.array([1.5, 2.0, 0.0]), np.array([2.5, 2.8, 0.8]))]  # solid sofa
    boxes.append((np.array([0.3, 3.4, 0.70]), np.array([1.1, 4.2, 0.75])))  # table top, open legs
    for x in (0.3, 1.1 - LEG):
        for y in (3.4, 4.2 - LEG):
            boxes.append((np.array([x, y, 0.0]), np.array([x + LEG, y + LEG, 0.70])))
    boxes.append((np.array([2.8, 2.2, 0.42]), np.array([3.2, 2.6, 0.47])))  # chair seat
    boxes.append((np.array([2.8, 2.6, 0.42]), np.array([3.2, 2.65, 0.95])))  # chair back
    for x in (2.8, 3.2 - LEG):
        for y in (2.2, 2.6 - LEG):
            boxes.append((np.array([x, y, 0.0]), np.array([x + LEG, y + LEG, 0.42])))
    return boxes


def look_at(centre, target):
    fwd = target - centre
    fwd /= np.linalg.norm(fwd)
    right = np.cross(fwd, [0, 0, 1.0])
    right /= np.linalg.norm(right)
    down = np.cross(fwd, right)
    R_c2w = np.column_stack([right, down, fwd])
    return np.column_stack([R_c2w.T, -R_c2w.T @ centre])


FLOOR_RGB, WALL_RGB, CEILING_RGB, FURNITURE_RGB = (110, 110, 110), (220, 205, 180), (250, 250, 250), (120, 70, 30)


def ray_depth(origin, dirs, boxes):
    """Distance to the first surface (entering a box, or leaving the room) and whether a box was hit."""
    with np.errstate(divide="ignore", invalid="ignore"):
        inv = 1.0 / dirs
        lo, hi = ROOM
        t1, t2 = (lo - origin) * inv, (hi - origin) * inv
        best = np.minimum.reduce(np.maximum(t1, t2), axis=1)  # exit of the room box
        furniture = np.zeros(len(dirs), bool)
        for blo, bhi in boxes:
            t1, t2 = (blo - origin) * inv, (bhi - origin) * inv
            near = np.max(np.minimum(t1, t2), axis=1)
            far = np.min(np.maximum(t1, t2), axis=1)
            hit = (near <= far) & (near > 1e-6)
            closer = hit & (near < best)
            best = np.where(closer, near, best)
            furniture |= closer
    return best, furniture


def render(ext, K, hw, boxes):
    h, w = hw
    v, u = np.mgrid[0:h, 0:w]
    pix = np.stack([(u + 0.5 - K[0, 2]) / K[0, 0], (v + 0.5 - K[1, 2]) / K[1, 1], np.ones_like(u, float)], -1)
    R_c2w = ext[:, :3].T
    centre = -R_c2w @ ext[:, 3]
    dirs = pix.reshape(-1, 3) @ R_c2w.T
    dirs /= np.linalg.norm(dirs, axis=1, keepdims=True)
    t, furniture = ray_depth(centre, dirs, boxes)
    pts = centre + dirs * t[:, None]
    col = np.where(pts[:, 2:3] < 1e-3, FLOOR_RGB, np.where(pts[:, 2:3] > ROOM[1][2] - 1e-3, CEILING_RGB, WALL_RGB))
    col[furniture] = FURNITURE_RGB
    return pts.reshape(h, w, 3), col.reshape(h, w, 3).astype(np.uint8)


def scene_clean():
    boxes = furniture()
    hw = (120, 160)
    K = np.array([[110.0, 0, 80], [0, 110.0, 60], [0, 0, 1]])
    exts = []
    for x in np.linspace(0.5, 3.5, 9):  # front half only, all looking into the room
        for y in (0.6, 1.2):
            exts.append(look_at(np.array([x, y, 1.4]), np.array([2.0 + 0.3 * (x - 2.0), 3.2, 0.3])))
    exts = np.array(exts)
    rendered = [render(e, K, hw, boxes) for e in exts]
    grid_points = np.stack([r[0] for r in rendered]).astype(np.float32)
    grid_colors = np.stack([r[1] for r in rendered])
    n = len(exts)
    rng = np.random.default_rng(0)
    world = grid_points.reshape(-1, 3) + rng.normal(0, 0.003, (grid_points.size // 3, 3))
    return {
        "world_points": world.astype(np.float32),
        "grid_points": grid_points,
        "grid_keep": np.ones(grid_points.shape[:3], bool),
        "grid_colors": grid_colors,
        "colors": grid_colors.reshape(-1, 3),
        "extrinsic": exts.astype(np.float32),
        "intrinsic": np.repeat(K[None], n, 0).astype(np.float32),
        "image_hw": np.array(hw),
        "depth_conf": np.ones(len(world), np.float32),
        "image_paths": np.array([f"frame_{i:06d}.jpg" for i in range(n)]),
    }, K, hw


def holes_in(targets, lo, hi):
    return np.all((targets >= lo) & (targets <= hi), axis=1)


def check(name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'}  {name} {detail}")
    return ok


def main():
    clean, K, hw = scene_clean()
    a = analyse(clean)
    targets, _ = hole_targets(a)
    v = a["voxel"]
    print(f"voxel {v:.3f} m, {len(targets)} hole voxels, walls found: {a['walls_found']}")
    ok = True
    ok &= check("walls found", a["walls_found"])

    behind = holes_in(targets, [1.6, 2.9, 0.0], [2.4, 3.5, v])
    ok &= check("floor behind the sofa is a hole", behind.sum() >= 5, f"({behind.sum()} voxels)")
    chair_back = holes_in(targets, [2.8, 2.65, 0.5], [3.2, 2.65 + 2 * v, 0.95])
    ok &= check("back of the chair is a hole", chair_back.sum() >= 2, f"({chair_back.sum()} voxels)")
    in_front = holes_in(targets, [1.6, 0.0, 0.0], [2.4, 1.9, 2.6])
    ok &= check("open space in front of the sofa has no holes", in_front.sum() == 0, f"({in_front.sum()} voxels)")
    under_table = holes_in(targets, [0.4, 3.5, 0.0], [1.0, 4.1, v])
    ok &= check("floor under the table is not a hole (blocked by the table)", under_table.sum() <= 2,
                f"({under_table.sum()} voxels)")
    upper_front_air = holes_in(targets, [0.5, 0.5, 1.8], [3.5, 2.5, 2.5])
    ok &= check("air above the cameras is not a hole", upper_front_air.sum() == 0, f"({upper_front_air.sum()} voxels)")

    # Who can see the floor behind the sofa?
    far = look_at(np.array([2.0, 4.5, 1.4]), np.array([2.0, 3.2, 0.0]))
    near = look_at(np.array([2.0, 0.8, 1.4]), np.array([2.0, 3.2, 0.0]))
    vis = visibility(targets[behind], np.stack([far, near]), np.stack([K, K]), hw, a)
    ok &= check("a camera behind the sofa sees those holes", vis[0].mean() >= 0.8, f"({vis[0].mean():.0%})")
    ok &= check("a camera beside the filming cameras does not", vis[1].mean() <= 0.2, f"({vis[1].mean():.0%})")

    # Plane patches: floor and wall holes closed on their planes, coloured like their plane.
    corners, colours, names = patches(clean, a)
    floor = names == "floor"
    walls = np.char.startswith(names, "wall")
    centres = corners.mean(axis=1)
    print(f"plane patches: {floor.sum()} floor, {walls.sum()} wall")
    ok &= check("floor patches lie on z = 0", floor.any() and np.abs(corners[floor][..., 2]).max() < 1e-9)
    behind_patched = holes_in(centres[floor], [1.6, 2.9, -1], [2.4, 3.5, 1]).sum()
    ok &= check("the floor behind the sofa is patched", behind_patched >= 5, f"({behind_patched} squares)")
    # The floor runs on one cell (about 7 cm) under the sofa's edge (no gap at its foot), not further.
    on_furniture = sum(holes_in(centres[floor], blo + [0.15, 0.15, -1], bhi - [0.15, 0.15, 0] + [0, 0, 1]).sum()
                       for blo, bhi in furniture()[:1])  # the sofa footprint
    ok &= check("nothing patched under the sofa", on_furniture == 0, f"({on_furniture} squares)")
    on_wall = [np.abs(corners[names == f"wall {n}"][..., ax] - a["walls"][n]).max() < 1e-9
               for n, ax, _ in SIDES if a["walls"][n] is not None and (names == f"wall {n}").any()]
    ok &= check("wall patches lie on their wall planes", all(on_wall), f"({len(on_wall)} walls with patches)")
    ok &= check("floor patches take the floor colour",
                np.abs(colours[floor].astype(int) - FLOOR_RGB).max() <= 10)
    ok &= check("wall patches take the wall colour",
                not walls.any() or np.abs(np.median(colours[walls].astype(int), axis=0) - WALL_RGB).max() <= 10)

    if not ok:
        raise SystemExit(1)
    print("ALL PASSED")


if __name__ == "__main__":
    main()
