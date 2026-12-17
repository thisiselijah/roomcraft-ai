"""Step 1: pick sharp, non-redundant frames from a phone video.

How it works:
  1. Decode candidates at --sample-fps and measure on small grayscale copies:
     - sharpness: variance of the Laplacian (low = blurry);
     - change: median optical-flow motion from the previous candidate (low = duplicate).
  2. Drop blurry candidates: sharpness below --blur-ratio times the local median sharpness.
     A relative threshold works across bright/dark and textured/plain rooms.
  3. Split the video into --num-frames segments of equal *visual change*, not equal time,
     so standing still yields few frames and turning quickly yields more. Take the sharpest
     candidate in each segment.
  4. Save the chosen frames at full resolution, plus frames.json describing every candidate
     (timestamp, sharpness, change) so later steps can add frames by timestamp.

File names sort in time order, which run_vggt relies on.

Usage:
    python -m room_recon.extract_frames --video data/room1/video.mp4 --out data/room1/frames --num-frames 20
"""
import argparse
import json
import os
import shutil

import cv2
import numpy as np

ANALYSIS_WIDTH = 320
FLOW_WIDTH = 160


def to_gray(frame, width):
    h, w = frame.shape[:2]
    small = cv2.resize(frame, (width, max(1, round(h * width / w))), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)


def analyse(video_path, sample_fps):
    """Decode every frame once, keep every k-th as a candidate, and measure it."""
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise ValueError(f"Cannot open video {video_path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    step = max(1, round(fps / sample_fps))
    candidates, prev_flow_gray, index = [], None, 0
    size = None
    while True:
        ok = cap.grab()
        if not ok:
            break
        if index % step == 0:
            ok, frame = cap.retrieve()
            if not ok:
                break
            size = frame.shape[1], frame.shape[0]
            gray = to_gray(frame, ANALYSIS_WIDTH)
            flow_gray = to_gray(frame, FLOW_WIDTH)
            change = 0.0
            if prev_flow_gray is not None:
                flow = cv2.calcOpticalFlowFarneback(prev_flow_gray, flow_gray, None, 0.5, 3, 15, 3, 5, 1.2, 0)
                change = float(np.median(np.linalg.norm(flow, axis=2))) / FLOW_WIDTH  # fraction of image width
            candidates.append({
                "frame_index": index,
                "time_s": round(index / fps, 4),
                "sharpness": float(cv2.Laplacian(gray, cv2.CV_64F).var()),
                "change": change,
            })
            prev_flow_gray = flow_gray
        index += 1
    cap.release()
    if not candidates:
        raise ValueError("No frames decoded from the video")
    return candidates, fps, index, size


def mark_blurry(candidates, blur_ratio, window=9):
    sharp = np.array([c["sharpness"] for c in candidates])
    half = window // 2
    for i, c in enumerate(candidates):
        local = np.median(sharp[max(0, i - half): i + half + 1])
        c["blurry"] = bool(sharp[i] < blur_ratio * local)


def select(candidates, num_frames):
    """Equal-change segments; the sharpest non-blurry candidate in each."""
    cum = np.cumsum([c["change"] for c in candidates])
    total = cum[-1]
    if total <= 0:
        raise ValueError("The video shows no motion; walk around while recording.")
    edges = np.linspace(0, total, num_frames + 1)
    chosen = []
    for k in range(num_frames):
        lo, hi = edges[k], edges[k + 1]
        idx = [i for i in range(len(candidates)) if lo <= cum[i] <= hi and not candidates[i]["blurry"]]
        if not idx:  # every candidate in this segment is blurry; fall back to the sharpest one
            idx = [i for i in range(len(candidates)) if lo <= cum[i] <= hi]
        if idx:
            best = max(idx, key=lambda i: candidates[i]["sharpness"])
            if best not in chosen:
                chosen.append(best)
    return sorted(chosen)


def frame_name(c):
    return f"frame_{c['frame_index']:06d}.jpg"


def save_frames(video_path, candidates, chosen, out_dir):
    targets = {candidates[i]["frame_index"]: candidates[i] for i in chosen}
    cap = cv2.VideoCapture(video_path)
    index, saved = 0, 0
    last = max(targets)
    while index <= last:
        ok = cap.grab()
        if not ok:
            break
        if index in targets:
            ok, frame = cap.retrieve()
            if ok:
                cv2.imwrite(os.path.join(out_dir, frame_name(targets[index])), frame, [cv2.IMWRITE_JPEG_QUALITY, 95])
                saved += 1
        index += 1
    cap.release()
    return saved


def extract(video, out_dir, num_frames=20, sample_fps=3.0, blur_ratio=0.6, log=print):
    """Select and save frames; returns the frames.json content. out_dir is replaced if it exists."""
    candidates, fps, total_frames, size = analyse(video, sample_fps)
    mark_blurry(candidates, blur_ratio)
    chosen = select(candidates, num_frames)

    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)
    saved = save_frames(video, candidates, chosen, out_dir)
    for i, c in enumerate(candidates):
        c["selected"] = i in chosen
        c["file"] = frame_name(c) if c["selected"] else None

    info = {
        "video": os.path.abspath(video),
        "fps": fps,
        "total_frames": total_frames,
        "duration_s": round(total_frames / fps, 2),
        "width": size[0],
        "height": size[1],
        "sample_fps": sample_fps,
        "blur_ratio": blur_ratio,
        "candidates": candidates,
    }
    with open(os.path.join(out_dir, "frames.json"), "w") as f:
        json.dump(info, f, indent=1)

    n_blurry = sum(c["blurry"] for c in candidates)
    log(f"Video {info['duration_s']}s at {fps:.1f} fps, {size[0]}x{size[1]}")
    if size[1] > size[0]:
        log("WARNING: portrait video; VGGT crops the top and bottom (often the floor). Record landscape.")
    log(f"{len(candidates)} candidates, {n_blurry} marked blurry, {saved} frames saved to {out_dir}")
    log(f"Selected times (s): {[candidates[i]['time_s'] for i in chosen]}")
    return info


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--video", required=True)
    ap.add_argument("--out", required=True, help="Output folder for frames (replaced if it exists)")
    ap.add_argument("--num-frames", type=int, default=20)
    ap.add_argument("--sample-fps", type=float, default=3.0, help="Candidate rate for analysis")
    ap.add_argument("--blur-ratio", type=float, default=0.6, help="Blurry if sharpness < ratio * local median")
    args = ap.parse_args()
    try:
        extract(args.video, args.out, args.num_frames, args.sample_fps, args.blur_ratio)
    except ValueError as e:
        raise SystemExit(str(e))


if __name__ == "__main__":
    main()
