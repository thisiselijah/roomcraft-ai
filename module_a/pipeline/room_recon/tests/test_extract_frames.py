"""Synthetic check for extract_frames: a panning video with a pause and injected blur.

The camera pans across a large image for 6 s, stands still for 6 s, then pans again for 8 s.
Every 5th frame is motion-blurred. Selection must skip blurred frames, take at most one
frame from the pause, and spread the rest over both pans.

Run from the repository root:
    python -m room_recon.tests.test_extract_frames
"""
import glob
import json
import os
import subprocess
import sys
import tempfile

import cv2
import numpy as np

FPS = 30
W, H = 640, 360


def motion_blur(img, k=21):
    kernel = np.zeros((k, k), np.float32)
    kernel[k // 2, :] = 1.0 / k
    return cv2.filter2D(img, -1, kernel)


def make_video(path):
    src = cv2.imread(sorted(glob.glob("examples/kitchen/images/*"))[0])
    big = cv2.resize(src, (2600, int(2600 * src.shape[0] / src.shape[1])))
    y0 = (big.shape[0] - H) // 2
    # Crop x position over time: pan, pause, pan.
    xs = np.concatenate([
        np.linspace(0, 900, 6 * FPS),
        np.full(6 * FPS, 900.0),
        np.linspace(900, big.shape[1] - W, 8 * FPS),
    ]).round().astype(int)
    writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    blurred = set()
    for i, x in enumerate(xs):
        frame = big[y0:y0 + H, x:x + W].copy()
        if i % 5 == 2:
            frame = motion_blur(frame)
            blurred.add(i)
        writer.write(frame)
    writer.release()
    return blurred, len(xs)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        video = os.path.join(tmp, "pan.mp4")
        blurred, n = make_video(video)
        out = os.path.join(tmp, "frames")
        subprocess.run([sys.executable, "-m", "room_recon.extract_frames", "--video", video, "--out", out,
                        "--num-frames", "12", "--sample-fps", "10"], check=True)
        with open(os.path.join(out, "frames.json")) as f:
            info = json.load(f)
        files = sorted(glob.glob(os.path.join(out, "*.jpg")))

    chosen = [c for c in info["candidates"] if c["selected"]]
    idx = [c["frame_index"] for c in chosen]
    in_pause = [i for i in idx if 6 * FPS + 5 <= i < 12 * FPS]
    first_pan = [i for i in idx if i < 6 * FPS]
    second_pan = [i for i in idx if i >= 12 * FPS]
    candidate_blurred = [c for c in info["candidates"] if c["frame_index"] in blurred]
    flagged = sum(c["blurry"] for c in candidate_blurred)

    results = {
        "no blurred frame selected": not set(idx) & blurred,
        "blurred candidates flagged (>= 80%)": flagged >= 0.8 * len(candidate_blurred),
        "at most 1 frame from the 6 s pause": len(in_pause) <= 1,
        "frames in both pans (each >= 3)": len(first_pan) >= 3 and len(second_pan) >= 3,
        "files saved == selected": len(files) == len(idx),
    }
    print(f"selected frame indices: {idx}")
    print(f"pause frames {in_pause}, blurred candidates flagged {flagged}/{len(candidate_blurred)}")
    for name, passed in results.items():
        print(f"  {'PASS' if passed else 'FAIL'}  {name}")
    if not all(results.values()):
        raise SystemExit(1)
    print("ALL PASSED")


if __name__ == "__main__":
    main()
