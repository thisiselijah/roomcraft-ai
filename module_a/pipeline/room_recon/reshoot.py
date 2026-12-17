"""Tell the user where to film again: numbered hole areas, where to stand and where to point.

Red markers alone do not say how to fix them. For the holes the video cannot fill (no frame
of it sees them from a new direction), this module:
  1. groups the hole voxels into areas: by kind (floor, each wall, objects), then into
     connected pieces, and pieces wider than one camera-height are cut into tiles;
  2. for each of the largest areas, tries standing spots around it at camera height (in the
     room, not inside furniture) looking at its centre, and keeps the one that sees the most
     of it (same line-of-sight test as fill_holes.visibility);
  3. describes that spot relative to the nearest frame of the video: "go to where the video
     was at 12 s, walk 0.5 m left, turn 40 degrees right, tilt the phone 30 degrees down".

Distances in metres assume the phone was held at ASSUMED_HEIGHT (no A4 scale yet), so they
are rough, which is fine for walking somewhere.

Outputs (in D/holes/): reshoot.png (map + reference frames), reshoot.json (the steps).

Usage:
    python -m room_recon.reshoot --run D       # needs D/clean/clean.npz and D/holes/markers.npz
    python -m room_recon.reshoot --run D --video refilm.mp4 --num-frames 20
        # add a re-filmed video: the frames of it that see holes join D's frames, everything is
        # rebuilt in D/reshoot1/ (the clip can be filmed any time, in any order)
"""
import argparse
import json
import os
import re

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image
from scipy import ndimage

from room_recon.fill_holes import (SIDES, analyse, frame_index_of, hole_targets, is_video_frame, load_clean,
                                   visibility)
from room_recon.geometry import apply_similarity, camera_centers, camera_forward_vectors

ASSUMED_HEIGHT = 1.4  # metres; the phone height used to turn model units into rough metres
CIRCLED = "①②③④⑤⑥⑦⑧⑨"


# ---------------------------------------------------------------- areas

def hole_kind(analysis, ijk):
    """Per hole voxel: "floor", "wall x0" ... or "object"."""
    kind = np.full(len(ijk), "object", dtype=object)
    on_plane = analysis["room_hole"][tuple(ijk.T)]
    shape = analysis["grid"].shape
    kind[on_plane & (ijk[:, 2] == 0)] = "floor"
    for name, axis, high in SIDES:
        if analysis["walls"][name] is None:
            continue
        edge = shape[axis] - 1 if high else 0
        kind[on_plane & (ijk[:, 2] > 0) & (ijk[:, axis] == edge)] = f"wall {name}"
    return kind


def areas(analysis, need, min_size=8, tile_rel=1.0, upper_weight=0.4):
    """Group the hole voxels marked in `need` into areas. Returns a list of index arrays into
    hole_targets order, most useful first: size, with areas above the phone (tops of
    partitions, upper walls) counting upper_weight as much, since the floor and furniture
    matter most for working out what is in the room."""
    grid = analysis["grid"]
    _, ijk = hole_targets(analysis)
    kind = hole_kind(analysis, ijk)
    tile = max(1, int(round(tile_rel * analysis["cam_h"] / grid.voxel)))
    out = []
    for k in np.unique(kind[need]):
        sel = np.flatnonzero(need & (kind == k))
        mask = np.zeros(grid.shape, bool)
        mask[tuple(ijk[sel].T)] = True
        labels, n = ndimage.label(mask, structure=np.ones((3, 3, 3)))
        lab = labels[tuple(ijk[sel].T)]
        for c in range(1, n + 1):
            members = sel[lab == c]
            # Cut wide pieces into tiles so each area fits in one or two shots.
            keys = ijk[members] // tile
            _, tid = np.unique(keys, axis=0, return_inverse=True)
            for t in np.unique(tid):
                part = members[tid.ravel() == t]
                if len(part) >= min_size:
                    out.append(part)
    targets = analysis["grid"].centres(ijk)
    h = analysis["cam_h"]
    out.sort(key=lambda g: len(g) * (upper_weight if np.median(targets[g, 2]) > 1.1 * h else 1.0), reverse=True)
    return out, kind


# ---------------------------------------------------------------- viewpoints

def look_at(position, target):
    """OpenCV world-to-camera [R | t] at `position` looking at `target`, z up (no roll)."""
    f = target - position
    f = f / np.linalg.norm(f)
    right = np.cross(f, [0.0, 0.0, 1.0])
    if np.linalg.norm(right) < 1e-6:  # looking straight down or up
        right = np.array([1.0, 0.0, 0.0])
    right /= np.linalg.norm(right)
    down = np.cross(f, right)
    R = np.stack([right, down, f])
    return np.column_stack([R, -R @ position])


def standing_spots(analysis, centre, radii=(0.6, 1.0, 1.5, 2.2), n_angles=24):
    """Candidate camera positions at camera height around `centre`, inside the room box and
    not inside or right above furniture."""
    grid, occupied, h = analysis["grid"], analysis["occupied"], analysis["cam_h"]
    a = np.linspace(0, 2 * np.pi, n_angles, endpoint=False)
    pts = []
    for r in radii:
        p = np.column_stack([centre[0] + r * h * np.cos(a), centre[1] + r * h * np.sin(a), np.full(n_angles, h)])
        pts.append(p)
    pts = np.vstack(pts)
    ijk, inb = grid.index(pts)
    # one voxel in from the walls
    shape = np.array(grid.shape)
    inb &= np.all((ijk[:, :2] >= 1) & (ijk[:, :2] < shape[:2] - 1), axis=1)
    ok = np.zeros(len(pts), bool)
    k0 = max(0, int(np.floor((0.15 * h - grid.lo[2]) / grid.voxel)))  # above the floor itself
    for n in np.flatnonzero(inb):
        i, j, k = ijk[n]
        column = occupied[max(i - 1, 0):i + 2, max(j - 1, 0):j + 2, k0:min(k + 2, shape[2])]
        ok[n] = not column.any()  # nothing between ankle and phone height: a place to stand
    return pts[ok]


def best_view(analysis, targets, intrinsic, image_hw, key_ext):
    """Best spot and pose to film `targets`: sees the most of them; ties go to directions the
    video did not use. Returns (extrinsic, seen fraction) or (None, 0)."""
    centre = targets.mean(axis=0)
    spots = standing_spots(analysis, centre)
    if not len(spots):
        return None, 0.0
    exts = np.stack([look_at(p, centre) for p in spots])
    vis = visibility(targets, exts, np.repeat(intrinsic[None], len(exts), 0), image_hw, analysis)
    seen = vis.mean(axis=1)
    # novelty: angle between this view direction and the closest video direction onto the area
    key_c = camera_centers(key_ext)
    d_key = centre - key_c
    d_key /= np.linalg.norm(d_key, axis=1, keepdims=True)
    d_new = centre - spots
    d_new /= np.linalg.norm(d_new, axis=1, keepdims=True)
    novelty = np.degrees(np.arccos(np.clip(d_new @ d_key.T, -1, 1))).min(axis=1)
    dist = np.linalg.norm(spots - centre, axis=1) / analysis["cam_h"]
    # Nearer spots give more detail and are easier to find; novelty only breaks near-ties.
    score = seen - 0.08 * dist + 0.002 * np.minimum(novelty, 60)
    k = int(np.argmax(score))
    return exts[k], float(seen[k])


# ---------------------------------------------------------------- wording

def _yaw_pitch(forward):
    yaw = np.degrees(np.arctan2(forward[1], forward[0]))
    pitch = np.degrees(np.arcsin(np.clip(forward[2], -1, 1)))
    return yaw, pitch


def instructions(view_ext, key_ext, key_times, cam_h, kind, height_m):
    """Chinese step text relative to the nearest video frame, plus the numbers behind it."""
    pos = camera_centers(view_ext[None])[0]
    fwd = camera_forward_vectors(view_ext[None])[0]
    key_c = camera_centers(key_ext)
    key_f = camera_forward_vectors(key_ext)
    ref = int(np.argmin(np.linalg.norm(key_c[:, :2] - pos[:2], axis=1)))
    to_m = ASSUMED_HEIGHT / cam_h

    # move, in the reference frame's heading (forward / right on the floor)
    f2 = key_f[ref, :2] / max(np.linalg.norm(key_f[ref, :2]), 1e-9)
    r2 = np.array([f2[1], -f2[0]])  # right of forward, z up
    d = pos[:2] - key_c[ref, :2]
    fwd_m, right_m = float(d @ f2) * to_m, float(d @ r2) * to_m
    moves = []
    if abs(fwd_m) >= 0.2:
        moves.append(f"往{'前' if fwd_m > 0 else '後'}走約 {abs(fwd_m):.1f} 公尺")
    if abs(right_m) >= 0.2:
        moves.append(f"往{'右' if right_m > 0 else '左'}走約 {abs(right_m):.1f} 公尺")

    yaw_new, pitch_new = _yaw_pitch(fwd)
    yaw_ref, _ = _yaw_pitch(key_f[ref])
    turn = (yaw_new - yaw_ref + 180) % 360 - 180  # + = counter-clockwise = left
    turns = []
    if abs(turn) >= 150:
        turns.append("轉身朝向後方")
    elif abs(turn) >= 100:
        side = "左" if turn > 0 else "右"
        turns.append(f"轉向{side}後方（約 {abs(turn):.0f}°）")
    elif abs(turn) >= 10:
        turns.append(f"向{'左' if turn > 0 else '右'}轉約 {abs(turn):.0f}°")
    if pitch_new <= -10:
        turns.append(f"鏡頭往下約 {-pitch_new:.0f}°")
    elif pitch_new >= 10:
        turns.append(f"鏡頭往上約 {pitch_new:.0f}°")

    what = {"floor": "地板", "object": f"物體表面（離地約 {height_m:.1f} 公尺）"}.get(kind, "牆面")
    steps = [f"回到影片第 {key_times[ref]:.0f} 秒拍攝的位置（右邊參考圖）"]
    steps += moves or ["站在原地"]
    steps += turns or ["朝同一個方向"]
    text = f"拍{what}：" + "，".join(steps) + "，慢慢左右掃過這一區。"
    return text, {"reference_frame": ref, "reference_time_s": float(key_times[ref]), "move_forward_m": fwd_m,
                  "move_right_m": right_m, "turn_left_deg": float(turn), "pitch_deg": float(pitch_new)}


def _leg(pos, fwd, from_pos, from_fwd, to_m):
    """Walk and turn words to go from one pose (position, look direction) to another."""
    f2 = from_fwd[:2] / max(np.linalg.norm(from_fwd[:2]), 1e-9)
    r2 = np.array([f2[1], -f2[0]])  # right of forward, z up
    d = pos[:2] - from_pos[:2]
    fwd_m, right_m = float(d @ f2) * to_m, float(d @ r2) * to_m
    words = []
    if abs(fwd_m) >= 0.3:
        words.append(f"往{'前' if fwd_m > 0 else '後'}走約 {abs(fwd_m):.1f} 公尺")
    if abs(right_m) >= 0.3:
        words.append(f"往{'右' if right_m > 0 else '左'}走約 {abs(right_m):.1f} 公尺")
    turn = (_yaw_pitch(fwd)[0] - _yaw_pitch(from_fwd)[0] + 180) % 360 - 180
    if abs(turn) >= 150:
        words.append("轉身朝向後方")
    elif abs(turn) >= 100:
        words.append(f"轉向{'左' if turn > 0 else '右'}後方")
    elif abs(turn) >= 20:
        words.append(f"向{'左' if turn > 0 else '右'}轉約 {abs(turn):.0f}°")
    pitch = _yaw_pitch(fwd)[1]
    if pitch <= -15:
        words.append(f"鏡頭往下約 {-pitch:.0f}°")
    return words or ["原地不動"], float(np.hypot(fwd_m, right_m))


def plan_route(steps, key_ext, key_times, cam_h, walk_speed=0.5, stop_s=4.0):
    """Order the reshoot spots into one walk (nearest next spot first) that starts at a moment of
    the original video near the first spot, so the new clip begins on known ground and VGGT can
    tie it in. Rewrites each step's text as a leg of that walk and renumbers the areas.
    Returns (steps in walking order, start text, estimated seconds)."""
    if not steps:
        return steps, "", 0
    to_m = ASSUMED_HEIGHT / cam_h
    pos = [camera_centers(np.array(s["camera_extrinsic"])[None])[0] for s in steps]
    fwd = [camera_forward_vectors(np.array(s["camera_extrinsic"])[None])[0] for s in steps]
    key_c, key_f = camera_centers(key_ext), camera_forward_vectors(key_ext)
    start = int(np.argmin(np.linalg.norm(key_c[:, :2] - pos[0][:2], axis=1)))
    here, here_f = key_c[start], key_f[start]
    left, order = list(range(len(steps))), []
    while left:
        nxt = min(left, key=lambda i: np.linalg.norm(pos[i][:2] - here[:2]))
        order.append(nxt)
        left.remove(nxt)
        here = pos[nxt]
    here, here_f, total, out = key_c[start], key_f[start], 3.0, []
    for n, i in enumerate(order, 1):
        words, dist = _leg(pos[i], fwd[i], here, here_f, to_m)
        s = dict(steps[i])
        what = {"floor": "地板", "object": "桌椅等物體"}.get(s["kind"], "牆面")
        s["area"] = n
        s["text"] = f"走到 {CIRCLED[n - 1]}：" + "，".join(words) + f"，對著{what}停 3～4 秒，慢慢左右掃一下。"
        total += dist / walk_speed + stop_s
        out.append(s)
        here, here_f = pos[i], fwd[i]
    start_text = (f"從原影片第 {key_times[start]:.0f} 秒的位置開始錄（右邊第一張圖），先對著那裡拍 2 秒，"
                  "讓程式認得你在哪裡，然後不要停，依序走下面的點：")
    for s in out:
        s["route_start_frame"] = start
    return out, start_text, int(round(total))


# ---------------------------------------------------------------- main entry

def guide(run_dir, clean=None, analysis=None, max_areas=5, log=print):
    """Write D/holes/reshoot.png and reshoot.json; returns the list of steps (may be empty)."""
    if clean is None:
        clean = load_clean(run_dir)
    if analysis is None:
        analysis = analyse(clean)
    out = os.path.join(run_dir, "holes")
    os.makedirs(out, exist_ok=True)
    targets, ijk = hole_targets(analysis)
    markers = os.path.join(out, "markers.npz")
    coverable = np.zeros(len(targets), bool)
    if os.path.exists(markers):
        m = np.load(markers)
        if len(m["coverable"]) == len(targets):
            coverable = m["coverable"]
    need = ~coverable
    steps = []
    if need.any():
        groups, kind = areas(analysis, need)
        key_ext = clean["extrinsic"].astype(np.float64)
        intr = clean["intrinsic"][0].astype(np.float64)
        hw = tuple(int(x) for x in clean["image_hw"])
        fps = _video_fps(run_dir)
        # Directions are given from a frame of the original video, the one the user knows.
        orig = np.flatnonzero([is_video_frame(p) for p in clean["image_paths"]])
        if not len(orig):
            orig = np.arange(len(key_ext))
        key_times = np.array([frame_index_of(p) / fps if is_video_frame(p) else 0.0
                              for p in np.asarray(clean["image_paths"])[orig]])
        for g in groups:
            if len(steps) == max_areas:
                break
            view, seen = best_view(analysis, targets[g], intr, hw, key_ext)
            if view is None or seen < 0.2:
                continue
            height_m = float(np.median(targets[g][:, 2])) * ASSUMED_HEIGHT / analysis["cam_h"]
            text, nums = instructions(view, key_ext[orig], key_times, analysis["cam_h"], kind[g[0]], height_m)
            nums["reference_frame"] = int(orig[nums["reference_frame"]])  # index among all frames
            steps.append({"area": len(steps) + 1, "kind": kind[g[0]], "voxels": int(len(g)),
                          "centre": targets[g].mean(axis=0).tolist(), "seen_from_spot": round(seen, 2),
                          "camera_extrinsic": view.tolist(), "text": text, **nums,
                          "voxel_ids": g.tolist()})
        steps, start_text, seconds = plan_route(steps, key_ext[orig], key_times, analysis["cam_h"])
        if steps:
            steps[0]["route_start"] = start_text
            steps[0]["route_seconds"] = seconds
            steps[0]["route_start_frame"] = int(orig[steps[0]["route_start_frame"]])
            for s in steps[1:]:
                s["route_start_frame"] = steps[0]["route_start_frame"]
    with open(os.path.join(out, "reshoot.json"), "w") as f:
        json.dump([{k: v for k, v in s.items() if k != "voxel_ids"} for s in steps], f, indent=2, ensure_ascii=False)
    draw(os.path.join(out, "reshoot.png"), run_dir, clean, analysis, targets, need, steps)
    log(f"Reshoot guide: {len(steps)} areas")
    return steps


def _video_fps(run_dir):
    path = os.path.join(run_dir, "frames", "frames.json")
    if os.path.exists(path):
        with open(path) as f:
            return float(json.load(f)["fps"])
    return 30.0


def draw(path, run_dir, clean, analysis, targets, need, steps):
    """Top-view map (seen space, red holes, numbered areas, where to stand and look) and the
    reference frame of each step."""
    grid, occupied, v = analysis["grid"], analysis["occupied"], analysis["voxel"]
    n = len(steps)
    fig = plt.figure(figsize=(16, 8))
    ax = fig.add_axes([0.02, 0.12, 0.55 if n else 0.96, 0.82])
    ext = [grid.lo[0], grid.lo[0] + grid.shape[0] * v, grid.lo[1], grid.lo[1] + grid.shape[1] * v]
    ax.imshow(occupied.any(axis=2).T, origin="lower", extent=ext, cmap="Greys", vmin=0, vmax=2.5,
              interpolation="nearest")
    if need.any():
        ax.scatter(targets[need, 0], targets[need, 1], c="#e00000", s=4, marker="s", linewidths=0, alpha=0.15)
    path_c = camera_centers(clean["extrinsic"].astype(np.float64))
    ax.plot(path_c[:, 0], path_c[:, 1], "-", color="#3b7dd8", lw=1, alpha=0.6, label="video path")
    ax.plot(path_c[0, 0], path_c[0, 1], "o", color="#2aa84a", ms=8, label="video start")
    arrow = 0.5 * analysis["cam_h"]
    for s in steps:
        g = np.array(s["voxel_ids"])
        ax.scatter(targets[g, 0], targets[g, 1], c="#e00000", s=9, marker="s", linewidths=0)
        cx, cy = s["centre"][:2]
        ax.annotate(str(s["area"]), (cx, cy), color="white", fontsize=13, weight="bold", ha="center", va="center",
                    bbox=dict(boxstyle="circle", fc="#e00000", ec="white"))
        E = np.array(s["camera_extrinsic"])
        p = camera_centers(E[None])[0]
        f = camera_forward_vectors(E[None])[0][:2]
        f = f / max(np.linalg.norm(f), 1e-9)
        ax.plot([p[0], cx], [p[1], cy], "--", color="#7b2cbf", lw=1.2)  # which area this spot films
        ax.plot(p[0], p[1], "o", color="#7b2cbf", ms=16, mec="white")
        ax.annotate("", (p[0] + arrow * f[0], p[1] + arrow * f[1]), (p[0], p[1]),
                    arrowprops=dict(arrowstyle="-|>", color="#7b2cbf", lw=2.5))
        ax.annotate(str(s["area"]), (p[0], p[1]), color="white", fontsize=10, weight="bold",
                    ha="center", va="center")
    if steps and "route_start_frame" in steps[0]:  # the walk: start (star) -> 1 -> 2 -> ...
        s0 = path_c[steps[0]["route_start_frame"]]
        way = [s0[:2]] + [camera_centers(np.array(s["camera_extrinsic"])[None])[0][:2] for s in steps]
        way = np.array(way)
        ax.plot(way[:, 0], way[:, 1], "-", color="#ff8c00", lw=3, alpha=0.85, zorder=1, label="walk this route")
        ax.plot(s0[0], s0[1], "*", color="#ff8c00", ms=24, mec="black", zorder=5, label="start recording here")
    ax.plot([], [], "o", color="#7b2cbf", label="stop here (arrow = look this way, dashes = area)")
    ax.scatter([], [], c="#e00000", marker="s", label="hole to film")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.01), ncol=3, fontsize=9, frameon=False)  # off the map
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([])
    ax.set_title("Where to film again (top view)" if n else "No areas to film again")

    frames_dir = os.path.join(run_dir, "frames")
    panels = []
    if steps and "route_start_frame" in steps[0]:
        panels.append((steps[0]["route_start_frame"], "START: begin recording here"))
    panels += [(s["reference_frame"], f"{s['area']}: near here (video {s['reference_time_s']:.0f} s)") for s in steps]
    for i, (frame, title) in enumerate(panels[:6]):
        a = fig.add_axes([0.60 + (i % 2) * 0.2, 0.66 - (i // 2) * 0.31, 0.19, 0.27])
        img_path = os.path.join(frames_dir, os.path.basename(str(clean["image_paths"][frame])))
        if os.path.exists(img_path):
            a.imshow(Image.open(img_path))
        a.set_title(title, fontsize=10, color="#d35400" if i == 0 and title.startswith("START") else "black")
        a.axis("off")
    plt.savefig(path, dpi=90)
    plt.close(fig)


# ---------------------------------------------------------------- merging a re-filmed video

MAX_FRAMES = 80  # what VGGT fits on a 16 GB GPU in one pass (anchors + candidates when locating)
# Frames in a run in total. A merge never runs them all through VGGT (only 20 anchors + the new
# frames), so this is not the GPU limit; cleaning and fusing grow with it, and RAM is tight here.
MAX_TOTAL_FRAMES = 120


def _register(anchor_ext_new, anchor_ext_old, cam_h, rounds=2):
    """Similarity (s, R, t) taking the new pass's frame to the run's frame, from the anchor
    cameras' centres; plus the RMS mismatch of the anchors kept, in camera heights. Anchors far
    off the first fit (over 2.5x the median residual) are dropped and the fit redone, so one or
    two badly placed anchors do not skew the rest."""
    from room_recon.eval_tum import umeyama

    src, dst = camera_centers(anchor_ext_new), camera_centers(anchor_ext_old)
    keep = np.ones(len(src), bool)
    for _ in range(rounds + 1):
        s_, R, t = umeyama(src[keep], dst[keep])
        res = np.linalg.norm(s_ * src @ R.T + t - dst, axis=1)
        new_keep = res <= max(2.5 * np.median(res[keep]), 0.02 * cam_h)
        if new_keep.sum() < max(4, len(src) // 2) or (new_keep == keep).all():
            break
        keep = new_keep
    rms = float(np.sqrt(np.mean(res[keep] ** 2))) / cam_h
    return s_, R, t, rms


def fits_room(analysis, points, conf, stride=4):
    """Per frame: (share of its confident 3D points that land in space the run saw as empty,
    share that lands on surfaces the run saw). A frame placed in the wrong spot (a different
    room, or a clip with nothing in common) puts walls and furniture into seen empty space."""
    grid, free, occupied = analysis["grid"], analysis["free"], analysis["occupied"]
    near = ndimage.binary_dilation(occupied, iterations=1)
    in_free, on_seen = [], []
    for P, c in zip(points, conf):
        P, c = P[::stride, ::stride].reshape(-1, 3), c[::stride, ::stride].reshape(-1)
        ok = np.isfinite(P).all(axis=1) & (c >= np.median(c))
        ijk, inb = grid.index(P[ok])
        if inb.sum() < 50:
            in_free.append(1.0)  # lands outside the room box altogether
            on_seen.append(0.0)
            continue
        idx = tuple(ijk[inb].T)
        in_free.append(float(free[idx].mean()))
        on_seen.append(float(near[idx].mean()))
    return np.array(in_free), np.array(on_seen)


def pick_refilm_frames(clean, analysis, cand_ext, cand_intr, budget, views_per_hole=2):
    """Candidates (already in the run's frame) that see the most hole voxels, greedily; returns
    (chosen indices, holes each sees, hole voxels covered)."""
    from room_recon.fill_holes import choose_frames, pose_similarity

    targets, _ = hole_targets(analysis)
    hw = tuple(int(x) for x in clean["image_hw"])
    vis = visibility(targets, cand_ext, cand_intr, hw, analysis)
    chosen, cover = choose_frames(vis, budget, views_per_hole,
                                  too_similar=pose_similarity(cand_ext, cand_ext, analysis["cam_h"]))
    return chosen, vis.sum(axis=1), int((cover > 0).sum())


def photos_to_frames(photos, out_dir, max_photos=40, aspect=None):
    """Copy photos into out_dir as frame_<i>.jpg (upright, as the phone showed them), up to
    max_photos spread over the list, centre-cropped to `aspect` (width / height) if given.
    Returns the saved paths.

    The crop matters: VGGT gets every image at the same size, and phone photos (4:3) next to
    video frames (16:9) came out padded and threw the whole registration off."""
    from PIL import ImageOps

    os.makedirs(out_dir, exist_ok=True)
    photos = list(photos)
    if len(photos) > max_photos:
        photos = [photos[i] for i in np.linspace(0, len(photos) - 1, max_photos).round().astype(int)]
    saved = []
    for i, src in enumerate(photos):
        try:
            with Image.open(src) as im:
                im = ImageOps.exif_transpose(im).convert("RGB")
        except Exception as e:
            raise ValueError(f"讀不了照片 {os.path.basename(str(src))}（{e}）。iPhone 的 HEIC 照片請到"
                             "「設定 → 相機 → 格式」改成「最相容」再拍，或改傳 JPG。")
        if im.width < im.height:
            raise ValueError(f"照片 {os.path.basename(str(src))} 是直拍的。請橫拿手機拍（和錄影一樣），"
                             "直拍的照片上下會被裁掉，常常剛好裁掉地板。")
        if aspect and abs(im.width / im.height - aspect) > 0.01:
            if im.width / im.height < aspect:  # too tall: crop top and bottom
                h = round(im.width / aspect)
                top = (im.height - h) // 2
                im = im.crop((0, top, im.width, top + h))
            else:
                w = round(im.height * aspect)
                left = (im.width - w) // 2
                im = im.crop((left, 0, left + w, im.height))
        if im.width > 1920:  # VGGT uses 518 px wide; smaller files load faster
            im = im.resize((1920, round(im.height * 1920 / im.width)), Image.LANCZOS)
        dst = os.path.join(out_dir, f"frame_{i:06d}.jpg")
        im.save(dst, quality=95)
        saved.append(dst)
    return saved


def merge(run_dir, video, num_frames=20, model=None, log=print, max_candidates=40, max_anchors=20,
          max_mismatch=0.25, max_free=0.25, min_on_seen=0.2, max_clip_free=0.3, min_fitting=3, photos=None,
          hole_radius=1.2, min_filled=5):
    """Add what a re-filmed clip (or photos) shows of the holes to a run, without touching the rest.

    The clip need not match the original video in time or order. Steps:
      1. take up to max_candidates sharp, spread-out frames from the clip (or the photos,
         cropped to the run's aspect ratio);
      2. run VGGT once on them plus up to max_anchors of the run's frames ("anchors"), and move
         the candidates into the run's frame with the similarity that best maps the anchors'
         cameras onto their known positions;
      3. a candidate fits the room if few of its points land in space the run saw as empty
         and some land on seen surfaces (VGGT places every frame somewhere, even one of
         another room); stop if fewer than min_fitting fit or most of the clip lands in empty
         space;
      4. keep at most num_frames fitting candidates, those that see the most hole voxels;
      5. add them, with their depth from step 2, to the run's own frames, which stay exactly as
         they were: the new frames are cleaned against them (points they see through go),
         snapped onto their surfaces (refine.align_refilmed) and keep only what lies in areas
         the run had not seen and within hole_radius hole cells of one of its holes
         (refine.holes_only): the room's edge does not grow, so no new holes appear.
    Rebuilding everything jointly instead laid slightly shifted second copies of desks and
    monitors over the original ones and even degraded the original frames.
    The result goes to run_dir/reshoot<k>/ and is accepted when at least min_filled of the
    original hole cells (and 1 %) are filled and hardly any new ones appear. Returns a report dict.
    """
    import glob
    import shutil

    import torch

    from room_recon import clean_walls, extract_frames, refine, run_vggt

    src = os.path.join(run_dir, "frames")
    existing = sorted(glob.glob(os.path.join(src, "*.jpg")))
    budget = min(int(num_frames), MAX_TOTAL_FRAMES - len(existing))
    if budget < 1:
        raise ValueError(f"已經用了 {len(existing)} 張畫面，到上限 {MAX_TOTAL_FRAMES} 張了，不能再加。")
    k = 1
    while os.path.exists(os.path.join(run_dir, f"reshoot{k}")):
        k += 1
    out = os.path.join(run_dir, f"reshoot{k}")
    cand_dir = os.path.join(out, "candidates")
    base = load_clean(run_dir)
    hw = tuple(int(x) for x in base["image_hw"])
    n_anchor = min(max_anchors, len(existing), MAX_FRAMES - max_candidates)
    n_cand = min(max_candidates, MAX_FRAMES - n_anchor)
    if photos:
        with Image.open(existing[0]) as im:
            aspect = im.width / im.height
        cands = photos_to_frames(photos, cand_dir, n_cand, aspect=aspect)
        info = {"photos": [os.path.basename(str(p)) for p in photos], "used": len(cands)}
        log(f"{len(cands)} photos")
    else:
        info = extract_frames.extract(video, cand_dir, n_cand, log=log)
        cands = sorted(glob.glob(os.path.join(cand_dir, "*.jpg")))
    with open(os.path.join(out, "reshoot_video.json"), "w") as fh:
        json.dump(info, fh, indent=1)

    from room_recon.fill_holes import hole_limit, surface_holes

    # The same holes the run shows: its own limit (after an earlier re-film) and the holes still
    # open in its fused surface.
    analysis = analyse(base, limit_to=hole_limit(run_dir), surface_holes=surface_holes(run_dir, base))
    names = [os.path.basename(str(p)) for p in base["image_paths"]]
    # Anchors from the original video only: frames added by an earlier re-film come from another
    # VGGT pass and sit a little off, which skewed the registration of the next re-film.
    orig = np.flatnonzero([is_video_frame(n) for n in names])
    pool = orig if len(orig) >= 4 else np.arange(len(names))
    anchor_idx = pool[np.unique(np.linspace(0, len(pool) - 1, min(n_anchor, len(pool))).round().astype(int))]
    anchors = [os.path.join(src, names[i]) for i in anchor_idx]

    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = model or run_vggt.load_model(device)
    log(f"Locating {len(cands)} re-filmed frames with {len(anchors)} anchor frames")
    probe = run_vggt.predict(model, anchors + cands, device, log=log)
    na = len(anchors)
    report = {"out": out, "candidates": len(cands), "added_frames": 0, "total_frames": len(existing),
              "before": None, "after": None, "accepted": False, "steps": [], "reason": None,
              "checks": None, "warnings": []}
    if tuple(probe["depth"].shape[1:]) != hw:
        report["reason"] = "not_registered"
        log(f"Re-filmed frames come out {probe['depth'].shape[1:]} but the run's are {hw}: different aspect ratio")
        return _finish(report)
    s_, R, t, mismatch = _register(probe["extrinsic"][:na].astype(np.float64),
                                   base["extrinsic"][anchor_idx].astype(np.float64), analysis["cam_h"])
    _, cand_ext = apply_similarity(None, probe["extrinsic"][na:].astype(np.float64), s_, R, t)
    cand_pts = s_ * probe["world_points"][na:].astype(np.float64) @ R.T + t
    in_free, on_seen = fits_room(analysis, cand_pts, probe["depth_conf"][na:])
    del cand_pts
    cand = {"depth": probe["depth"][na:] * np.float32(s_), "conf": probe["depth_conf"][na:],
            "images": probe["images"][na:], "intr": probe["intrinsic"][na:]}
    del probe
    run_vggt.free_memory()
    report["anchor_mismatch"] = round(mismatch, 3)
    # TUM fr1_room re-film vs a clip of another room: median share in seen empty space 0.01 vs
    # 0.61; misplaced frames of the right room sit at 0.45-0.8, good ones under 0.25.
    fits = (in_free < max_free) & (on_seen > min_on_seen)
    report.update({"fitting_candidates": int(fits.sum()), "median_in_free": round(float(np.median(in_free)), 3)})
    log(f"Anchor mismatch {mismatch:.2f} camera heights; {fits.sum()} of {len(cands)} frames fit the room "
        f"(median share in seen empty space {np.median(in_free):.2f})")
    # A single photo of a hole is fine: then one fitting frame is enough.
    if mismatch > max_mismatch or fits.sum() < min(min_fitting, len(cands)) or np.median(in_free) > max_clip_free:
        report["reason"] = "not_registered"
        return _finish(report)
    keep_c = np.flatnonzero(fits)
    chosen, sees, covered = pick_refilm_frames(base, analysis, cand_ext[keep_c], cand["intr"][keep_c].astype(np.float64),
                                               budget)
    chosen = [int(keep_c[i]) for i in chosen]
    report.update({"holes_seen_by_candidates": int(covered), "useful_candidates": int((sees > 0).sum())})
    cam_h = analysis["cam_h"]
    hole_centres, hole_voxel = hole_targets(analysis)[0], float(analysis["voxel"])
    del analysis
    if not chosen:
        report["reason"] = "no_holes_seen"
        log("No re-filmed frame sees a hole")
        return _finish(report)
    log(f"Keeping {len(chosen)} of {len(cands)} re-filmed frames; they see {covered} hole voxels")

    frames = os.path.join(out, "frames")
    os.makedirs(frames)
    for f in existing:
        shutil.copy2(f, frames)
    if os.path.exists(os.path.join(src, "frames.json")):  # the original video, for 自動補洞
        shutil.copy2(os.path.join(src, "frames.json"), frames)
    new_paths = []
    # Numbered after earlier re-films (also those of the parent runs), so no frame is overwritten.
    tag = 1 + max([int(m.group(1)) for m in (re.match(r"extra(\d+)_", os.path.basename(f)) for f in existing) if m],
                  default=0)
    for i in chosen:
        dst = os.path.join(frames, f"extra{tag}_{frame_index_of(cands[i]):06d}.jpg")
        shutil.copy2(cands[i], dst)
        new_paths.append(os.path.abspath(dst))

    # The run's frames as they are, plus the chosen ones placed in the run's frame.
    nb = len(base["extrinsic"])
    data = {
        "extrinsic": np.concatenate([base["extrinsic"], cand_ext[chosen].astype(np.float32)]),
        "intrinsic": np.concatenate([base["intrinsic"], cand["intr"][chosen]]),
        "depth": np.concatenate([base["grid_depth"], cand["depth"][chosen]]),
        "depth_conf": np.concatenate([base["grid_conf"].astype(np.float32), cand["conf"][chosen]]),
        "images": np.concatenate([base["grid_colors"], cand["images"][chosen]]),
        "image_paths": np.concatenate([base["image_paths"], np.array(new_paths)]),
        "transform": base["transform"],
    }
    del cand
    from room_recon.geometry import unproject

    data["world_points"] = unproject(data["depth"], data["extrinsic"], data["intrinsic"])
    cleaned = clean_walls.clean(data, turn_walls=False)  # new frames are filtered against the old
    c = cleaned["clean"]
    c["grid_keep"][:nb] = base["grid_keep"]  # the run's own frames stay exactly as they were
    c["world_points"], c["colors"] = c["grid_points"][c["grid_keep"]], c["grid_colors"][c["grid_keep"]]
    c["depth_conf"] = c["grid_conf"][c["grid_keep"]]
    del base
    new = np.arange(nb, nb + len(chosen))  # earlier re-films' frames stay as they are
    snap = refine.align_refilmed(cleaned["clean"], cam_h, new_frames=new, log=log)
    seen_pts, seen_nrm = measured_surface(run_dir)
    kept_share = refine.holes_only(cleaned["clean"], cam_h, targets=hole_centres,
                                   radius=hole_radius * hole_voxel, seen_points=seen_pts, seen_normals=seen_nrm,
                                   new_frames=new, log=log)
    voxel = cleaned["transform"]["report"]["voxel_size"]
    cleaned["down_points"], cleaned["down_colors"] = clean_walls.voxel_downsample(
        cleaned["clean"]["world_points"].astype(np.float64), cleaned["clean"]["colors"], voxel)
    clean_walls.write_outputs(os.path.join(out, "clean"), data, cleaned)
    del data, cleaned
    run_vggt.free_memory()

    before_path = os.path.join(run_dir, "holes", "holes.json")
    before = json.load(open(before_path)) if os.path.exists(before_path) else None
    from room_recon import pipeline

    pipeline.slim(out)
    from room_recon.fill_holes import HOLE_LIMIT

    np.savez(os.path.join(out, HOLE_LIMIT), centres=hole_centres)  # holes may shrink, never spread
    fin = pipeline.finish(out, log=log)  # fuse, holes, patches, guide, export (same as a first run)
    after, planes, steps = fin["holes"], fin["planes"], fin["steps"]
    # The run's own frames are untouched and the new ones only add points in the old holes, so
    # count which of those holes are filled now. Accept when some are and no new ones appeared
    # beyond a few cells of TSDF noise at the patch edges.
    after_centres = np.load(os.path.join(out, "holes", "markers.npz"))["centres"]
    filled, new = hole_change(hole_centres, after_centres, hole_voxel)
    accepted = filled >= max(min_filled, 0.01 * len(hole_centres)) and new <= max(5, 0.1 * filled)
    report.update({"original_holes": int(len(hole_centres)), "filled_holes": int(filled), "new_holes": int(new)})
    log(f"Filled {filled} of {len(hole_centres)} original hole cells, {new} new ones")
    report.update({"added_frames": len(chosen), "total_frames": nb + len(chosen), "before": before, "after": after,
                   "accepted": bool(accepted), "planes": planes, "steps": steps,
                   "snapped": snap["snapped"], "dropped_misaligned": snap["dropped"],
                   "new_area_share": round(kept_share, 3), "export": fin["export"]})
    return _finish(report)


def measured_surface(run_dir):
    """(points, normals) of the measured (not inferred) vertices of a run's fused surface, or
    (None, None)."""
    path = os.path.join(run_dir, "fused", "room_fused.ply")
    mesh_path = os.path.join(run_dir, "fused", "fused.ply")
    if not os.path.exists(path) or not os.path.exists(mesh_path):
        return None, None
    import trimesh

    from room_recon.plane_fill import read_ply

    pts, _, inferred = read_ply(path)
    mesh = trimesh.load(mesh_path, process=False)
    normals = np.asarray(mesh.vertex_normals, np.float32)
    if len(normals) != len(pts):
        return pts[~inferred], None
    return pts[~inferred], normals[~inferred]


def hole_change(before, after, voxel, tol=1.0):
    """(original hole cells now filled, hole cells that are new), matching centres within tol cells."""
    from scipy.spatial import cKDTree

    if not len(before) or not len(after):
        return len(before) if not len(after) else 0, len(after) if not len(before) else 0
    still = cKDTree(after).query(before, distance_upper_bound=tol * voxel)[0] < np.inf
    old = cKDTree(before).query(after, distance_upper_bound=tol * voxel)[0] < np.inf
    return int((~still).sum()), int((~old).sum())


def _finish(report):
    out = report["out"]
    cand_dir = os.path.join(out, "candidates")
    if os.path.isdir(cand_dir):
        import shutil

        shutil.rmtree(cand_dir)
    with open(os.path.join(out, "reshoot_report.json"), "w") as fh:
        json.dump({k: v for k, v in report.items() if k not in ("steps", "export")}, fh, indent=1, ensure_ascii=False)
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True)
    ap.add_argument("--max-areas", type=int, default=5)
    ap.add_argument("--video", help="A re-filmed video to add to the run (rebuilds into D/reshoot<k>/)")
    ap.add_argument("--num-frames", type=int, default=20, help="Frames to take from --video")
    args = ap.parse_args()
    if args.video:
        r = merge(args.run, args.video, args.num_frames)
        b, a = r["before"], r["after"]
        print(f"Candidates {r['candidates']}, anchor mismatch {r['anchor_mismatch']} camera heights, "
              f"kept {r['added_frames']}" + (f", stopped: {r['reason']}" if r["reason"] else ""))
        if b and a:
            print(f"Seen surface {b['seen_surface_cells']} -> {a['seen_surface_cells']}, "
                  f"holes {b['hole_cells']} -> {a['hole_cells']}; filled {r['filled_holes']} of "
                  f"{r['original_holes']} original hole cells, {r['new_holes']} new")
        print(f"{'Accepted' if r['accepted'] else 'Not better'}: {r['out']}")
        steps = r["steps"]
    else:
        steps = guide(args.run, max_areas=args.max_areas)
    for s in steps:
        print(f"{s['area']}. {s['text']}")


if __name__ == "__main__":
    main()
