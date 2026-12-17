"""Metres from an A4 sheet lying on the floor (29.7 x 21 cm).

How to film: put a sheet of A4 paper flat on the floor (a floor that is not white), start the
video looking down at it for 2-3 seconds with all four corners in view, then walk the room.

How it works, per frame:
  1. find bright four-cornered shapes in the full-resolution frame (Otsu threshold, contours,
     polygon fit), corners refined to sub-pixel accuracy;
  2. map the corners to VGGT's pixel grid (frames were resized per axis to 518 px wide) and cast
     rays from the camera; where they meet the floor (z = 0 after align_floor) is the corner
     in 3D, in model units;
  3. keep it only if, in 3D, the shape is a rectangle (corners 90 +- 8 degrees) with the A4
     ratio 1.414 +- 7 % (a whiteboard, a poster or a door is rejected) and lies on the floor;
  4. metres per unit = mean of 0.297 / long side and 0.210 / short side.
The median over frames is used when at least `min_frames` frames found the sheet and they agree
(spread under 4 %); otherwise None, and the export falls back to the phone height.

Usage:
    python -m room_recon.a4_scale --run D
"""
import argparse
import json
import os

import cv2
import numpy as np

from room_recon.geometry import camera_centers

A4 = (0.297, 0.210)
RATIO = A4[0] / A4[1]


def quads(image, min_area=0.002, max_area=0.3):
    """Bright convex quadrilaterals in an RGB image: list of (4, 2) float corner arrays (pixels)."""
    gray = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    _, mask = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    h, w = gray.shape
    out = []
    for c in contours:
        area = cv2.contourArea(c)
        if not (min_area * h * w <= area <= max_area * h * w):
            continue
        poly = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True)
        if len(poly) != 4 or not cv2.isContourConvex(poly):
            continue
        pts = poly.reshape(4, 2).astype(np.float32)
        if (pts[:, 0] <= 2).any() or (pts[:, 0] >= w - 3).any() or (pts[:, 1] <= 2).any() or (pts[:, 1] >= h - 3).any():
            continue  # cut by the image border: corners unknown
        cv2.cornerSubPix(gray, pts.reshape(-1, 1, 2), (5, 5), (-1, -1),
                         (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.01))
        out.append(pts.reshape(4, 2).astype(np.float64))
    return out


def corners_on_floor(px, ext, K):
    """Pixel corners (VGGT grid) -> 3D points where their rays meet the floor z = 0, or None."""
    R, t = ext[:, :3], ext[:, 3]
    c = -R.T @ t
    rays = np.column_stack([(px[:, 0] - K[0, 2]) / K[0, 0], (px[:, 1] - K[1, 2]) / K[1, 1], np.ones(len(px))]) @ R
    if (rays[:, 2] >= -1e-9).any():
        return None  # a ray that does not go down never meets the floor
    s = -c[2] / rays[:, 2]
    return c + s[:, None] * rays


def measure(P, max_angle=8.0, ratio_tol=0.07):
    """(metres per unit, long side, short side) if the 3D quad P is an A4-shaped rectangle, else None."""
    sides = np.roll(P, -1, axis=0) - P
    lengths = np.linalg.norm(sides, axis=1)
    if lengths.min() <= 0:
        return None
    for i in range(4):
        a, b = -sides[i - 1], sides[i]
        ang = np.degrees(np.arccos(np.clip(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)), -1, 1)))
        if abs(ang - 90) > max_angle:
            return None
    long_, short = (lengths[0] + lengths[2]) / 2, (lengths[1] + lengths[3]) / 2
    if long_ < short:
        long_, short = short, long_
    if abs(long_ / short / RATIO - 1) > ratio_tol:
        return None
    return 0.5 * (A4[0] / long_ + A4[1] / short), long_, short


def find(clean, images, depth=None, floor_tol=0.05, log=print):
    """Scale from every frame. `images`: full-resolution RGB arrays (or None to use VGGT's own
    frames). Returns per-frame detections [(frame, metres per unit, corners 3D)]."""
    h, w = (int(x) for x in clean["image_hw"])
    ext = clean["extrinsic"].astype(np.float64)
    K = clean["intrinsic"].astype(np.float64)
    cam_h = float(np.median(camera_centers(ext)[:, 2]))
    found = []
    for f in range(len(ext)):
        img = images[f] if images is not None and images[f] is not None else clean["grid_colors"][f]
        sx, sy = w / img.shape[1], h / img.shape[0]
        for q in quads(img):
            px = q * [sx, sy]
            P = corners_on_floor(px, ext[f], K[f])
            if P is None:
                continue
            if depth is not None:  # the sheet must really lie on the floor: depth there agrees
                u = np.clip(px[:, 0].round().astype(int), 0, w - 1)
                v = np.clip(px[:, 1].round().astype(int), 0, h - 1)
                cam = P @ ext[f][:, :3].T + ext[f][:, 3]
                d = depth[f][v, u]
                if (np.abs(d - cam[:, 2]) > floor_tol * cam[:, 2] + 0.02 * cam_h).sum() > 1:
                    continue
            m = measure(P)
            if m is not None:
                found.append((f, m[0], P))
    return found


def estimate(found, min_frames=3, max_spread=0.04):
    """(metres per unit or None, report)."""
    if not found:
        return None, {"frames": 0, "reason": "no A4 sheet found"}
    s = np.array([x[1] for x in found])
    med = float(np.median(s))
    good = np.abs(s / med - 1) < 0.1  # drop outliers
    s = s[good]
    spread = float(np.std(s) / np.mean(s)) if len(s) > 1 else 1.0
    rep = {"frames": int(len(s)), "metres_per_unit": float(np.median(s)), "spread": round(spread, 4)}
    if len(s) < min_frames:
        rep["reason"] = f"A4 found in only {len(s)} frames (need {min_frames})"
        return None, rep
    if spread > max_spread:
        rep["reason"] = f"A4 measurements disagree ({spread * 100:.1f} % spread)"
        return None, rep
    return rep["metres_per_unit"], rep


def run(run_dir, log=print):
    """Scale of a run from an A4 sheet: (metres per unit or None, report). Writes clean/a4.json."""
    from room_recon.clean_walls import load

    clean = load(os.path.join(run_dir, "clean", "clean.npz"))
    images = []
    for p in clean["image_paths"]:
        path = os.path.join(run_dir, "frames", os.path.basename(str(p)))
        im = cv2.imread(path) if os.path.exists(path) else None
        images.append(None if im is None else cv2.cvtColor(im, cv2.COLOR_BGR2RGB))
    found = find(clean, images, depth=clean.get("grid_depth"), log=log)
    scale, rep = estimate(found)
    with open(os.path.join(run_dir, "clean", "a4.json"), "w") as f:
        json.dump(rep, f, indent=2)
    log(f"A4: {rep}")
    return scale, rep


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True)
    args = ap.parse_args()
    run(args.run)


if __name__ == "__main__":
    main()
