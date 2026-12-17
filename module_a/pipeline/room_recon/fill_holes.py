"""Step 7: find holes anywhere in the room (floor, walls, tables, chairs...) and fill them
with extra frames from the same video.

Input is the output of clean_walls (z up, floor z = 0, walls along x and y).

How it works:
  1. The room is cut into voxels (camera height / 20, about 7 cm at 1.4 m). The room box is
     bounded by the four walls when clean_walls' frame shows clear walls, otherwise by the
     extent of the points. Each voxel is:
     - occupied: it holds points;
     - free: a camera's line of sight to a measured point passed through it;
     - unknown: neither, nobody has looked there.
  2. A hole is an unknown voxel next to a free voxel: a place where what we saw stops. This
     covers any shape: the back of a chair, the side of a table, a wall corner. Space shut in
     by furniture (under the bed, behind a wardrobe) has no free neighbour, so it is not a
     hole, as planned in the module design. Hole clusters smaller than 3 voxels are ignored.
  3. Unselected video frames get poses by interpolating the selected ones by timestamp.
  4. A frame sees a hole voxel when it is in front of it, inside the image, within reach, and
     no occupied voxel lies on the line of sight.
  5. Frames are chosen greedily, two new views per hole, skipping frames that repeat a view
     we already have. VGGT and the later steps are rerun once, and the result is accepted
     only if the holes clearly shrink. Holes no new view can see are marked red: film again.

Usage:
    python -m room_recon.fill_holes --run output/myroom
where output/myroom contains frames/, aligned/ and clean/. Results go to output/myroom/filled/.
"""
import argparse
import json
import os
import re
import shutil
from concurrent.futures import ThreadPoolExecutor

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Patch
from scipy import ndimage
from scipy.spatial.transform import Rotation, Slerp

from room_recon.geometry import camera_centers

FRAME_RE = re.compile(r"^frame_(\d+)\.jpg$")  # frames of the original video; re-filmed ones are extra<k>_*.jpg


# ---------------------------------------------------------------- room box

SIDES = (("x0", 0, False), ("x1", 0, True), ("y0", 1, False), ("y1", 1, True))


def detect_walls(points, cam_h, bin_rel=0.02, min_top=1.0, peak_ratio=3.0, max_beyond=0.02):
    """Wall positions {"x0", "x1", "y0", "y1"} of a wall-aligned room; a side is None if not seen.

    Only points above min_top camera-heights are used: tables, chairs and beds are lower.
    Their histogram along x (or y) peaks where a wall stands; the walls along the other axis
    add a flat background to every bin, so a wall must stand out peak_ratio times above the
    nearby bins. Scanning in from each side, the first such peak is that side's wall. A peak
    with more than max_beyond of the tall points outside it is not the room's edge (None).
    """
    tall = points[points[:, 2] > min_top * cam_h]
    walls = {name: None for name, _, _ in SIDES}
    if len(tall) < 500:
        return walls
    bs = bin_rel * cam_h
    min_pts = max(30, int(0.002 * len(tall)))
    for name, axis, from_high in SIDES:
        co = np.sort(tall[:, axis])
        edges = np.arange(co[0], co[-1] + 2 * bs, bs)
        counts = np.histogram(co, edges)[0]
        n = len(counts)
        bins = range(n)
        for k in (reversed(bins) if from_high else bins):
            peak = counts[max(k - 1, 0):k + 2].sum()  # a wall may straddle two bins
            if peak < min_pts:
                continue
            around = np.concatenate([counts[max(k - 10, 0):max(k - 2, 0)], counts[k + 3:k + 11]])
            background = np.median(around) * 3 if len(around) else 0  # three bins' worth
            if peak >= peak_ratio * max(background, 1):
                a, b = np.searchsorted(co, [edges[max(k - 1, 0)], edges[min(k + 2, n)]])
                walls[name] = float(np.median(co[a:b]))
                break
    for name, axis, from_high in SIDES:
        # A wall is the room's edge: if many tall points lie beyond it, the peak was a cabinet
        # or partition inside the room, and patching it as wall would plant a fake wall.
        if walls[name] is not None:
            margin = 0.1 * cam_h
            beyond = tall[:, axis] > walls[name] + margin if from_high else tall[:, axis] < walls[name] - margin
            if beyond.mean() > max_beyond:
                walls[name] = None
    for lo_name, hi_name in (("x0", "x1"), ("y0", "y1")):
        if walls[lo_name] is not None and walls[hi_name] is not None and walls[hi_name] - walls[lo_name] < cam_h:
            walls[lo_name] = walls[hi_name] = None  # one slab seen from both sides: not a room
    return walls


def room_box(points, cam_h, voxel):
    """Axis-aligned box to search for holes in (found walls included) and the walls found.

    Sides without a wall use the extent of the points instead.
    """
    walls = detect_walls(points, cam_h)
    lo = np.percentile(points, 0.5, axis=0)
    hi = np.percentile(points, 99.5, axis=0)
    for name, axis, high in SIDES:
        if walls[name] is not None:
            # Half a voxel of margin keeps the wall plane inside the outer voxel layer.
            if high:
                hi[axis] = walls[name] + 0.5 * voxel
            else:
                lo[axis] = walls[name] - 0.5 * voxel
    inside = np.all((points[:, :2] > lo[:2]) & (points[:, :2] < hi[:2]), axis=1)
    lo[2] = 0.0
    hi[2] = float(np.percentile(points[inside, 2], 99.5)) if inside.any() else hi[2]
    return lo, hi, walls


# ---------------------------------------------------------------- voxel analysis

RAY_BLOCK = 2048  # lines of sight carved at a time

class Grid:
    """Dense voxel grid over the room box."""

    def __init__(self, lo, hi, voxel):
        self.lo, self.voxel = lo, voxel
        self.shape = tuple(int(n) for n in np.maximum(np.ceil((hi - lo) / voxel), 1))

    def index(self, pts):
        """Integer voxel indices and an in-box mask. float32 input stays float32 (RAM)."""
        if pts.dtype == np.float32:
            ijk = np.floor((pts - self.lo.astype(np.float32)) / np.float32(self.voxel)).astype(np.int32)
        else:
            ijk = np.floor((pts - self.lo) / self.voxel).astype(np.int32)
        inb = np.all((ijk >= 0) & (ijk < np.array(self.shape)), axis=-1)
        return ijk, inb

    def centres(self, ijk):
        return self.lo + (ijk + 0.5) * self.voxel


def carve_free(grid, occupied, centres_cam, frame_points, stride=4, stop_before=1.5):
    """Voxels crossed by camera lines of sight to measured points (up to stop_before voxels short)."""
    free = np.zeros(grid.shape, bool)
    step = 0.5 * grid.voxel

    def carve(c, P):
        d = P - c
        L = np.linalg.norm(d, axis=1)
        reach = L - stop_before * grid.voxel
        ok = reach > 0
        if not ok.any():
            return
        d, reach = d[ok] / L[ok, None], reach[ok]
        n = int(np.ceil(reach.max() / step))
        for start in range(0, n, 64):  # chunks of samples along the rays bound memory
            t = np.arange(start, min(start + 64, n)) * step
            going = t[0] < reach  # rays that already ended have no samples here
            d, reach = d[going], reach[going]
            pts = c + d[:, None, :] * t[None, :, None]
            valid = t[None, :] < reach[:, None]
            ijk, inb = grid.index(pts)
            sel = valid & inb
            free[tuple(ijk[sel].T)] = True

    # Small blocks of rays on all cores (numpy releases the GIL; every thread only ever writes
    # True, so their order does not matter). The blocks also keep memory low.
    blocks = ((c, P[::stride][i:i + RAY_BLOCK]) for c, P in zip(centres_cam, frame_points)
              for i in range(0, len(P[::stride]), RAY_BLOCK))
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        for _ in pool.map(lambda block: carve(*block), blocks):  # raises what a block raised
            pass
    return free & ~occupied


def footprint(occupied, free, cams=None, close=3, tall=0.4):
    """(nx, ny) bool: the room's outline seen from above. Columns where something was measured or
    a camera looked through, closed over gaps of a few cells, with enclosed areas filled (under
    a bed, behind a sofa). The box between the walls is not the room when the room is not a
    rectangle (an L-shaped room, a corridor): patching all of it laid floor and wall squares
    in mid-air outside the room.

    cams ((n, 2) cell indices of the cameras): the outline is then only what can be reached from
    where the cameras stood without crossing a tall column (wall, wardrobe: occupied in at least
    `tall` of the layers), plus those columns themselves; stray points and views through a door
    beyond the walls are left out."""
    seen = occupied.any(axis=2) | free.any(axis=2)
    st = np.ones((3, 3), bool)
    pad = close + 1
    grown = ndimage.binary_closing(np.pad(seen, pad), structure=st, iterations=close)[pad:-pad, pad:-pad]
    room = ndimage.binary_fill_holes(grown | seen)
    if cams is None or not len(cams):
        return room
    walls = occupied[:, :, 1:].sum(axis=2) >= tall * max(occupied.shape[2] - 1, 1)
    barrier = ndimage.binary_dilation(walls, structure=st)
    labels, _ = ndimage.label(room & ~barrier, structure=st)
    cams = np.clip(np.asarray(cams, int), 0, np.array(room.shape) - 1)
    ids = np.unique(labels[cams[:, 0], cams[:, 1]])
    ids = ids[ids > 0]
    if not len(ids):
        return room
    inside = np.isin(labels, ids)
    # One cell out: up to the face of the walls (they are the barrier, one cell thick), not past them.
    return ndimage.binary_fill_holes(ndimage.binary_dilation(inside, structure=st) & room)


def expected_surfaces(grid, occupied, walls, cam_h, free=None, room=None):
    """Floor and wall voxels that must hold something, minus those hidden behind furniture.

    Floor: the bottom layer, unless an object stands above it (within 2 camera-heights).
    Walls: the outer layer on each side where a wall was found, unless an object stands in
    front (within half a camera-height). Only used when at least one wall was found: without
    any the box is just the points' extent and its bottom layer is not known to be floor.
    With free (seen-empty voxels), both are limited to the room's footprint: floor inside it,
    wall only along the stretch where the footprint reaches that wall.
    """
    exp = np.zeros(grid.shape, bool)
    if all(v is None for v in walls.values()):
        return exp
    nz = grid.shape[2]
    above = occupied[:, :, 1:min(nz, 1 + int(np.ceil(2 * cam_h / grid.voxel)))].any(axis=2)
    if room is None:
        room = footprint(occupied, free) if free is not None else np.ones(grid.shape[:2], bool)
    exp[:, :, 0] = ~above & room
    d = max(1, int(np.ceil(0.5 * cam_h / grid.voxel)))
    reach = 3  # the footprint must come within this many cells of the wall
    for name, axis, high in SIDES:
        if walls[name] is None:
            continue
        side = -1 if high else 0
        layer = [slice(None)] * 3
        layer[axis] = side
        front = [slice(None)] * 3
        front[axis] = slice(-1 - d, -1) if high else slice(1, 1 + d)
        band = [slice(None)] * 2
        band[axis] = slice(-reach, None) if high else slice(0, reach)
        along = room[tuple(band)].any(axis=axis)  # (other horizontal axis,)
        exp[tuple(layer)] |= ~occupied[tuple(front)].any(axis=axis) & along[:, None]
    return exp


def analyse(clean, voxel_rel=1 / 20, min_pts=2, min_cluster=3, stride=4, near_object=2, limit_to=None,
            surface_holes=None):
    """Occupied / free / unknown voxels and the hole voxels of a cleaned reconstruction.

    A hole is an unknown voxel that is either
      - on an object's surface: next to free space and within near_object voxels of
        something seen (where a table's or chair's surface stops), or
      - on the floor or a wall, where something must be, and not hidden behind furniture.
    Unknown air at the edge of the cameras' view is not a hole.
    surface_holes (points, (n, 3); mesh_holes.open_hole_points): holes still open in the fused
    surface, marked too: where VGGT left scattered points but no surface, the cells look seen.
    limit_to (hole centres, (n, 3)): only those cells can be holes. A re-film fills the holes of
    the model it was added to (HOLE_LIMIT); the unseen cells next to its patches would
    otherwise count as new holes although nothing was added there.
    """
    ext = clean["extrinsic"].astype(np.float64)
    centres_cam = camera_centers(ext)
    # Camera height (and so the voxel size) from the original video's frames: re-filmed frames
    # would change it, shift every cell, and make unchanged holes look new.
    orig = np.array([is_video_frame(os.path.basename(str(p))) for p in clean["image_paths"]]) \
        if "image_paths" in clean else np.ones(len(ext), bool)
    cam_h = float(np.median(centres_cam[orig if orig.any() else slice(None), 2]))
    if cam_h <= 0:
        raise ValueError("Cameras are not above the floor; run align_floor first.")
    voxel = cam_h * voxel_rel
    pts = np.asarray(clean["world_points"], np.float32)  # millions of points: float32 halves the RAM
    lo, hi, walls = room_box(pts, cam_h, voxel)
    grid = Grid(lo, hi, voxel)

    ijk, inb = grid.index(pts)
    flat = np.ravel_multi_index(tuple(ijk[inb].T), grid.shape)
    del ijk, inb
    counts = np.bincount(flat, minlength=int(np.prod(grid.shape))).reshape(grid.shape)
    del flat
    occupied = counts >= min_pts

    keep, gp = clean["grid_keep"], clean["grid_points"]
    frame_points = [gp[f][keep[f]] for f in range(len(gp))]  # float32 views of the kept pixels
    free = carve_free(grid, occupied, centres_cam, frame_points, stride=stride)

    unknown = ~occupied & ~free
    six = ndimage.generate_binary_structure(3, 1)
    near = ndimage.binary_dilation(occupied, structure=np.ones((3, 3, 3)), iterations=near_object)
    object_hole = unknown & ndimage.binary_dilation(free, structure=six) & near
    cam_ij = grid.index(centres_cam)[0][:, :2]
    room = footprint(occupied, free, cam_ij)
    room_hole = unknown & expected_surfaces(grid, occupied, walls, cam_h, free, room)
    hole = object_hole | room_hole
    labels, n = ndimage.label(hole, structure=np.ones((3, 3, 3)))
    if n:
        sizes = ndimage.sum(hole, labels, index=np.arange(1, n + 1))
        hole &= np.isin(labels, np.flatnonzero(sizes >= min_cluster) + 1)
    if surface_holes is not None and len(surface_holes):
        ijk, inb = grid.index(np.asarray(surface_holes, np.float32))
        hole[tuple(ijk[inb].T)] = True
    if limit_to is not None:
        allowed = np.zeros(grid.shape, bool)
        ijk, inb = grid.index(np.asarray(limit_to, np.float32))
        allowed[tuple(ijk[inb].T)] = True
        hole &= allowed
    surface = occupied & ndimage.binary_dilation(free, structure=six)  # surfaces we did see
    return {"grid": grid, "occupied": occupied, "free": free, "hole": hole, "surface": surface,
            "footprint": room,
            "room_hole": hole & room_hole,  # holes on the floor or a wall: plane_fill can patch these
            "cam_h": cam_h, "voxel": voxel, "walls": walls,
            "walls_found": any(v is not None for v in walls.values())}


def hole_targets(analysis):
    ijk = np.argwhere(analysis["hole"])
    return analysis["grid"].centres(ijk), ijk


def hole_stats(analysis):
    hole, surface = int(analysis["hole"].sum()), int(analysis["surface"].sum())
    z = hole_targets(analysis)[0][:, 2] if hole else np.zeros(0)
    h = analysis["cam_h"]
    return {
        "hole_cells": hole,
        "seen_surface_cells": surface,
        "hole_share": round(hole / max(hole + surface, 1), 4),
        "voxel_size": analysis["voxel"],
        "camera_height": h,
        "walls_found": analysis["walls_found"],
        # Rough height bands, in camera heights: near the floor, furniture height, upper walls.
        "by_height": {
            "floor_level": int((z < 0.1 * h).sum()),
            "furniture_level": int(((z >= 0.1 * h) & (z < 0.8 * h)).sum()),
            "upper": int((z >= 0.8 * h).sum()),
        },
    }


# ---------------------------------------------------------------- visibility

def visibility(targets, ext, intr, image_hw, analysis, max_dist=3.0, margin=0.05, samples=32):
    """(cameras, targets) bool: which camera sees which hole voxel, with occupied-voxel occlusion."""
    h, w = image_hw
    grid, occupied = analysis["grid"], analysis["occupied"]
    cam_h = analysis["cam_h"]
    centres = camera_centers(ext)
    vis = np.zeros((len(ext), len(targets)), bool)
    if not len(targets):
        return vis
    for k in range(len(ext)):
        cam = targets @ ext[k, :, :3].T + ext[k, :, 3]
        z = cam[:, 2]
        uv = (cam @ intr[k].T)[:, :2] / np.clip(z, 1e-9, None)[:, None]
        dist = np.linalg.norm(centres[k] - targets, axis=1)
        ok = ((z > 1e-6)
              & (uv[:, 0] > margin * w) & (uv[:, 0] < (1 - margin) * w)
              & (uv[:, 1] > margin * h) & (uv[:, 1] < (1 - margin) * h)
              & (dist < max_dist * cam_h) & (dist > 2 * grid.voxel))
        if not ok.any():
            continue
        idx = np.flatnonzero(ok)
        T = targets[idx]
        # Sample from 1.5 voxels off the target to the camera.
        frac0 = 1.5 * grid.voxel / dist[idx]
        s = frac0[:, None] + (1 - frac0[:, None]) * np.linspace(0, 1, samples)[None, :]
        ray = T[:, None, :] + s[:, :, None] * (centres[k] - T)[:, None, :]
        ijk, inb = grid.index(ray)
        hit = np.zeros(inb.shape, bool)
        hit[inb] = occupied[tuple(ijk[inb].T)]
        vis[k, idx[~hit.any(axis=1)]] = True
    return vis


# ---------------------------------------------------------------- frame choice

def is_video_frame(path):
    """True for frames of the original video (frame_XXXXXX.jpg), False for re-filmed ones."""
    return FRAME_RE.search(os.path.basename(str(path))) is not None


def frame_index_of(path):
    m = FRAME_RE.search(os.path.basename(str(path)))
    if not m:
        raise ValueError(f"Unexpected frame name {path}; frames must come from extract_frames")
    return int(m.group(1))


def interpolate_cameras(key_t, key_ext, key_int, query_t, max_rot_deg=60.0):
    """Poses at query times between keyframes. Returns valid mask, extrinsics, intrinsics."""
    order = np.argsort(key_t)
    key_t, key_ext, key_int = np.asarray(key_t)[order], key_ext[order], key_int[order]
    R_c2w = np.transpose(key_ext[:, :, :3], (0, 2, 1))
    centres = camera_centers(key_ext)
    valid = np.zeros(len(query_t), bool)
    ext = np.zeros((len(query_t), 3, 4))
    intr = np.zeros((len(query_t), 3, 3))
    for q, t in enumerate(query_t):
        i = np.searchsorted(key_t, t) - 1
        if i < 0 or i + 1 >= len(key_t) or key_t[i + 1] <= key_t[i]:
            continue
        rots = Rotation.from_matrix(R_c2w[i:i + 2])
        if np.degrees((rots[0].inv() * rots[1]).magnitude()) > max_rot_deg:
            continue
        a = (t - key_t[i]) / (key_t[i + 1] - key_t[i])
        R = Slerp([0.0, 1.0], rots)([a]).as_matrix()[0]
        c = (1 - a) * centres[i] + a * centres[i + 1]
        ext[q] = np.column_stack([R.T, -R.T @ c])
        intr[q] = (1 - a) * key_int[i] + a * key_int[i + 1]
        valid[q] = True
    return valid, ext, intr


def pose_similarity(ext_a, ext_b, cam_h, min_move=0.15, min_turn_deg=8.0):
    """(A, B) bool: True where two cameras are nearly the same view.

    Same view = centres closer than min_move camera-heights AND orientations within
    min_turn_deg. Such a frame adds no new viewpoint, so it cannot fill a hole.
    """
    ca, cb = camera_centers(ext_a), camera_centers(ext_b)
    move = np.linalg.norm(ca[:, None] - cb[None], axis=-1) / cam_h
    Ra, Rb = ext_a[:, :, :3], ext_b[:, :, :3]
    cos = (np.einsum("aij,bij->ab", Ra, Rb) - 1) / 2  # trace(Ra Rb^T) = 1 + 2 cos(angle)
    turn = np.degrees(np.arccos(np.clip(cos, -1, 1)))
    return (move < min_move) & (turn < min_turn_deg)


def choose_frames(vis, budget, views_per_hole=2, too_similar=None):
    """Greedy cover: each pick sees the most holes still short of views_per_hole.

    too_similar (M, M) bool marks candidate pairs with nearly the same view; after a pick,
    candidates too similar to it are skipped.
    """
    cover = np.zeros(vis.shape[1], int)
    available = np.ones(len(vis), bool)
    chosen = []
    while len(chosen) < budget and available.any():
        gain = np.where(available, vis[:, cover < views_per_hole].sum(axis=1), 0)
        best = int(gain.argmax())
        if gain[best] == 0:
            break
        chosen.append(best)
        cover += vis[best]
        available[best] = False
        if too_similar is not None:
            available &= ~too_similar[best]
    return chosen, cover




def new_direction(targets, cand_ext, key_ext, key_vis, min_angle_deg=20.0):
    """(candidates, targets) bool: the candidate looks at the hole from a new direction.

    If a selected frame already had a clear line of sight to a hole and it is still a hole,
    VGGT could not reconstruct it from there (too oblique, no texture); a frame looking from
    nearly the same direction will not help either. Holes no selected frame saw pass freely.
    """
    def dirs(ext, t):
        d = camera_centers(ext)[:, None, :] - t[None]
        return (d / np.linalg.norm(d, axis=-1, keepdims=True)).astype(np.float32)

    out = np.ones((len(cand_ext), len(targets)), bool)
    seen = key_vis.any(axis=0)  # only holes some selected frame saw can fail the test
    if not seen.any():
        return out
    key_d = dirs(key_ext, targets[seen])  # (key, seen targets, 3)
    cand_d = dirs(cand_ext, targets[seen])
    limit = np.cos(np.radians(min_angle_deg))
    kv = key_vis[:, seen]
    # One candidate at a time: the full (candidates, keys, targets) array was ~3 GB of RAM.
    for m in range(len(cand_ext)):
        cos = np.einsum("pi,kpi->kp", cand_d[m], key_d)
        out[m, seen] = ~((cos > limit) & kv).any(axis=0)
    return out


def plan(clean, frames_info, max_add=20, max_total=80, max_rot_deg=60.0, limit_to=None, surface_holes=None):
    """Find hole voxels and pick extra frames that see them from new viewpoints."""
    analysis = analyse(clean, limit_to=limit_to, surface_holes=surface_holes)
    targets, _ = hole_targets(analysis)
    fps = frames_info["fps"]
    key_ext = clean["extrinsic"].astype(np.float64)
    # Poses of unused video frames are interpolated in time, so only the original video's
    # frames can anchor them; re-filmed frames still count as views we already have.
    orig = np.array([is_video_frame(p) for p in clean["image_paths"]])
    key_idx = np.array([frame_index_of(p) for p in np.asarray(clean["image_paths"])[orig]])
    key_t = key_idx / fps
    result = {"analysis": analysis, "targets": targets, "chosen": [], "coverable": np.zeros(len(targets), bool),
              "new_ext": np.zeros((0, 3, 4))}
    if not len(targets):
        return result
    taken = set(key_idx.tolist())
    cands = [c for c in frames_info["candidates"] if not c["blurry"] and c["frame_index"] not in taken]
    if not cands:
        return result
    cand_t = np.array([c["frame_index"] / fps for c in cands])
    if len(key_idx) < 2:
        return result
    valid, ext, intr = interpolate_cameras(key_t, key_ext[orig], clean["intrinsic"][orig].astype(np.float64), cand_t,
                                           max_rot_deg)
    cands = [c for c, v in zip(cands, valid) if v]
    ext, intr = ext[valid], intr[valid]
    if not cands:
        return result
    hw = tuple(int(v) for v in clean["image_hw"])
    vis = visibility(targets, ext, intr, hw, analysis)
    vis[pose_similarity(ext, key_ext, analysis["cam_h"]).any(axis=1)] = False  # repeats a view we have
    vis &= new_direction(targets, ext, key_ext, visibility(targets, key_ext, clean["intrinsic"].astype(np.float64),
                                                            hw, analysis))
    budget = max(0, min(max_add, max_total - len(key_ext)))
    chosen, _ = choose_frames(vis, budget, too_similar=pose_similarity(ext, ext, analysis["cam_h"]))
    result.update({"chosen": [cands[i] for i in chosen], "coverable": vis.any(axis=0), "new_ext": ext[chosen]})
    return result


# ---------------------------------------------------------------- drawing and running

def draw(path, analysis, title, coverable=None):
    """Top and side views: what was seen (grey) and the holes (orange: fillable, red: film again)."""
    grid, occupied = analysis["grid"], analysis["occupied"]
    targets, ijk = hole_targets(analysis)
    fig, axes = plt.subplots(1, 2, figsize=(14, 6))
    v = grid.voxel
    for ax, (a, b), name in zip(axes, [(0, 1), (0, 2)], ["top view (x-y)", "side view (x-z)"]):
        drop = 3 - a - b
        seen = occupied.any(axis=drop).T
        ext = [grid.lo[a], grid.lo[a] + grid.shape[a] * v, grid.lo[b], grid.lo[b] + grid.shape[b] * v]
        ax.imshow(seen, origin="lower", extent=ext, cmap="Greys", vmin=0, vmax=2.5, interpolation="nearest")
        if len(targets):
            colours = np.where((coverable if coverable is not None else np.ones(len(targets), bool))[:, None],
                               [[1.0, 0.6, 0.0]], [[0.88, 0.0, 0.0]])
            order = np.argsort(targets[:, drop])  # draw nearer holes on top
            ax.scatter(targets[order, a], targets[order, b], c=colours[order], s=6, marker="s", linewidths=0)
        ax.set_title(name)
        ax.set_aspect("equal")
    handles = [Patch(color="#9a9a9a", label="seen")]
    handles.append(Patch(color="#ff9900", label="hole" if coverable is None else "hole: fillable from the video"))
    if coverable is not None:
        handles.append(Patch(color="#e00000", label="hole: no new view sees it, film again"))
    fig.legend(handles=handles, loc="lower center", ncol=len(handles))
    fig.suptitle(f"{title}: {len(targets)} hole voxels")
    plt.tight_layout(rect=(0, 0.06, 1, 0.95))
    plt.savefig(path, dpi=100)
    plt.close(fig)


def save_markers(path, plan_result):
    """Hole voxel centres, whether the video can fill them, and whether they lie on the floor or
    a wall (plane_fill patches those), for the 3D view."""
    a = plan_result["analysis"]
    _, ijk = hole_targets(a)
    np.savez(path, centres=plan_result["targets"], coverable=plan_result["coverable"], voxel=a["voxel"],
             on_plane=a["room_hole"][tuple(ijk.T)] if len(ijk) else np.zeros(0, bool))


def add_frames(frames_info, src_frames_dir, chosen, out_dir):
    """New frames folder = original frames + chosen candidates (full resolution from the video)."""
    from room_recon.extract_frames import frame_name, save_frames

    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)
    for f in os.listdir(src_frames_dir):
        if f.endswith(".jpg"):
            shutil.copy2(os.path.join(src_frames_dir, f), out_dir)
    cands = frames_info["candidates"]
    pos = {c["frame_index"]: i for i, c in enumerate(cands)}
    save_frames(frames_info["video"], cands, [pos[c["frame_index"]] for c in chosen], out_dir)
    info = json.loads(json.dumps(frames_info))
    added = {c["frame_index"] for c in chosen}
    for c in info["candidates"]:
        if c["frame_index"] in added:
            c["selected"], c["file"], c["added_by_fill_holes"] = True, frame_name(c), True
    with open(os.path.join(out_dir, "frames.json"), "w") as f:
        json.dump(info, f, indent=1)


def improved(before, after, min_drop=0.2, min_gain=0.15):
    """Accept the rerun if holes fell and either the hole share fell by min_drop (relative) or
    the seen surface grew by min_gain without the hole share rising.

    New views reveal more surface and with it the edges of new holes, so the share alone
    undersells a rerun that clearly shows more of the room (TUM fr1_room: +29% surface,
    holes -9%, share -13%, same camera accuracy).
    """
    if after["hole_cells"] >= before["hole_cells"]:
        return False
    share_drop = after["hole_share"] <= (1 - min_drop) * before["hole_share"]
    more_seen = (after["seen_surface_cells"] >= (1 + min_gain) * before["seen_surface_cells"]
                 and after["hole_share"] <= before["hole_share"])
    return share_drop or more_seen


def load_clean(run_dir):
    """clean/clean.npz of a run, computed from aligned/ if missing."""
    path = os.path.join(run_dir, "clean", "clean.npz")
    if not os.path.exists(path):
        from room_recon import clean_walls

        data = dict(np.load(os.path.join(run_dir, "aligned", "aligned.npz")))
        clean_walls.write_outputs(os.path.join(run_dir, "clean"), data, clean_walls.clean(data))
    from room_recon import clean_walls

    return clean_walls.load(path)



HOLE_LIMIT = "hole_limit.npz"  # in a re-film's run folder: the hole centres it may fill


def surface_holes(run_dir, clean):
    """Holes still open in the run's fused surface, as points (see analyse)."""
    from room_recon.mesh_holes import open_hole_points

    orig = [is_video_frame(os.path.basename(str(p))) for p in clean["image_paths"]]
    z = camera_centers(clean["extrinsic"].astype(np.float64))[:, 2]
    return open_hole_points(run_dir, float(np.median(z[np.array(orig)] if any(orig) else z)))


def hole_limit(run_dir):
    path = os.path.join(run_dir, HOLE_LIMIT)
    return np.load(path)["centres"] if os.path.exists(path) else None


def inspect(run_dir, log=print, return_analysis=False):
    """Find holes without rerunning anything; writes run_dir/holes/ (holes.png, markers.npz, holes.json).

    With return_analysis, returns (stats, clean, analysis) so plane_fill can reuse them.
    A run made by a re-film has HOLE_LIMIT: only the holes of the model it was added to count.
    """
    clean = load_clean(run_dir)
    limit_to = hole_limit(run_dir)
    with open(os.path.join(run_dir, "frames", "frames.json")) as f:
        frames_info = json.load(f)
    out = os.path.join(run_dir, "holes")
    os.makedirs(out, exist_ok=True)
    p = plan(clean, frames_info, limit_to=limit_to, surface_holes=surface_holes(run_dir, clean))
    stats = hole_stats(p["analysis"])
    stats["coverable_cells"] = int(p["coverable"].sum())
    stats["on_plane_cells"] = int(p["analysis"]["room_hole"].sum())  # floor/wall holes plane_fill patches
    draw(os.path.join(out, "holes.png"), p["analysis"], "Holes", p["coverable"])
    save_markers(os.path.join(out, "markers.npz"), p)
    with open(os.path.join(out, "holes.json"), "w") as f:
        json.dump(stats, f, indent=2)
    log(f"Holes: {stats['hole_cells']} voxels ({stats['hole_share'] * 100:.1f}% of seen surfaces), "
        f"{stats['coverable_cells']} fillable from the video")
    return (stats, clean, p["analysis"]) if return_analysis else stats


def worth_rerun(hole_cells, coverable_cells, min_cells=50, min_share=0.02):
    """Rerunning costs one VGGT pass (~20 s); skip it only when almost nothing can be filled.

    The hole count includes large unseen floor and wall areas no frame can reach, so the share
    is kept low: TUM fr1_room had 628 of 11839 (5%) coverable and the rerun saw 29% more
    surface. A rerun that does not help is still rejected afterwards by improved().
    """
    return coverable_cells >= max(min_cells, min_share * hole_cells)


def run(run_dir, max_add=20, model=None, log=print):
    """Full round: plan, add frames, rerun VGGT + align_floor + clean_walls, report before/after.

    report["accepted"] is True only when the rerun clearly reduced the holes; otherwise the
    original result should be kept (the rerun is still saved under filled/ for inspection).
    """
    import glob

    import torch

    from room_recon import align_floor, clean_walls, run_vggt

    clean = load_clean(run_dir)
    with open(os.path.join(run_dir, "frames", "frames.json")) as f:
        frames_info = json.load(f)
    out = os.path.join(run_dir, "filled")
    os.makedirs(out, exist_ok=True)

    p = plan(clean, frames_info, max_add=max_add, limit_to=hole_limit(run_dir),
             surface_holes=surface_holes(run_dir, clean))
    before = hole_stats(p["analysis"])
    n_cov = int(p["coverable"].sum())
    log(f"Before: {before['hole_cells']} hole voxels ({before['hole_share'] * 100:.1f}% of seen surfaces), "
        f"{n_cov} visible from new views, {before['hole_cells'] - n_cov} not")
    draw(os.path.join(out, "holes_before.png"), p["analysis"], "Before", p["coverable"])
    report = {"before": before, "coverable_cells": n_cov, "added_frames": [c["time_s"] for c in p["chosen"]],
              "accepted": False, "after": None}

    if before["hole_cells"] == 0:
        log("No holes to fill.")
    elif not p["chosen"]:
        log("No extra frame gives a new view of the holes; nothing to rerun.")
    elif not worth_rerun(before["hole_cells"], n_cov):
        log(f"Only {n_cov} of {before['hole_cells']} hole voxels can be filled from the video; not worth a rerun.")
        report["skipped_too_few"] = True
    else:
        log(f"Adding {len(p['chosen'])} frames at times (s): {[c['time_s'] for c in p['chosen']]}")
        add_frames(frames_info, os.path.join(run_dir, "frames"), p["chosen"], os.path.join(out, "frames"))
        del clean, p  # the old room is not needed for the rebuild; free it (RAM is tight here)
        run_vggt.free_memory()
        device = "cuda" if torch.cuda.is_available() else "cpu"
        model = model or run_vggt.load_model(device)
        preds = run_vggt.predict(model, sorted(glob.glob(os.path.join(out, "frames", "*.jpg"))), device, log=log)
        # vggt.npz is not kept: aligned/ holds the same arrays, levelled
        aligned = align_floor.align(preds)
        del preds
        align_floor.write_outputs(os.path.join(out, "aligned"), aligned, ply=False)
        data = aligned["aligned"]
        del aligned
        run_vggt.free_memory()
        cleaned = clean_walls.clean(data)
        clean_walls.write_outputs(os.path.join(out, "clean"), data, cleaned)
        del data
        run_vggt.free_memory()
        after_analysis = analyse(cleaned["clean"])
        del cleaned
        after = hole_stats(after_analysis)
        draw(os.path.join(out, "holes_after.png"), after_analysis, "After")
        report["after"] = after
        report["accepted"] = bool(improved(before, after))
        log(f"After: {after['hole_cells']} hole voxels ({after['hole_share'] * 100:.1f}%); "
            f"{'accepted' if report['accepted'] else 'not clearly better, keep the original'}")
        if report["accepted"]:  # markers for the 3D view; no second round, so none is fillable
            after_plan = {"analysis": after_analysis, "targets": hole_targets(after_analysis)[0]}
            after_plan["coverable"] = np.zeros(len(after_plan["targets"]), bool)
            os.makedirs(os.path.join(out, "holes"), exist_ok=True)
            save_markers(os.path.join(out, "holes", "markers.npz"), after_plan)
    with open(os.path.join(out, "holes.json"), "w") as f:
        json.dump(report, f, indent=2)
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True, help="Folder with frames/, aligned/ (and clean/)")
    ap.add_argument("--max-add", type=int, default=20, help="Most frames to add")
    ap.add_argument("--inspect", action="store_true", help="Only find and draw holes, do not rerun")
    args = ap.parse_args()
    if args.inspect:
        inspect(args.run)
    else:
        run(args.run, args.max_add)


if __name__ == "__main__":
    main()
