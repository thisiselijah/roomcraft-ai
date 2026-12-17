"""Measure a module A run against TUM RGB-D ground truth (camera trajectory and Kinect depth).

The run must come from a video made from a TUM sequence (frame k of the video = line k of
rgb.txt), e.g. output/datasets/tum/fr1_room.mp4 with its fr1_room_frames.json.

Reported:
  - trajectory: our camera centres are aligned to the ground truth with the best similarity
    transform (rotation, translation, scale; Umeyama). ATE = RMS position error in metres.
  - scale: metres per VGGT unit from that alignment, versus the camera-height guess
    (phone held at --assumed-height metres), the fallback planned for the A4 step.
  - depth: VGGT depth times that scale versus Kinect depth (AbsRel, share within 25%).

Usage:
    python -m room_recon.eval_tum --run output/tum_fr1_room --sequence output/datasets/tum/rgbd_dataset_freiburg1_room \
        --frames-json output/datasets/tum/fr1_room_frames.json
"""
import argparse
import json
import os

import cv2
import numpy as np
from scipy.spatial.transform import Rotation

from room_recon.fill_holes import frame_index_of, is_video_frame
from room_recon.geometry import camera_centers


def read_list(path):
    return [line.split() for line in open(path) if line.strip() and not line.startswith("#")]


def nearest(ts_list, t):
    i = int(np.argmin(np.abs(ts_list - t)))
    return i, abs(ts_list[i] - t)


def umeyama(src, dst):
    """s, R, t minimising |dst - (s R src + t)|^2."""
    mu_s, mu_d = src.mean(0), dst.mean(0)
    xs, xd = src - mu_s, dst - mu_d
    cov = xd.T @ xs / len(src)
    U, D, Vt = np.linalg.svd(cov)
    S = np.eye(3)
    if np.linalg.det(U) * np.linalg.det(Vt) < 0:
        S[2, 2] = -1
    R = U @ S @ Vt
    s = np.trace(np.diag(D) @ S) / xs.var(0).sum()
    return s, R, mu_d - s * R @ mu_s


def evaluate(run_dir, sequence, frames_json, assumed_height=1.4):
    stamps = np.array(json.load(open(frames_json))["timestamps"])
    gt = np.array([[float(x) for x in r] for r in read_list(os.path.join(sequence, "groundtruth.txt"))])
    depth_rows = read_list(os.path.join(sequence, "depth.txt"))
    depth_ts = np.array([float(r[0]) for r in depth_rows])

    from room_recon.clean_walls import load

    clean = load(os.path.join(run_dir, "clean", "clean.npz"))
    aligned = dict(np.load(os.path.join(run_dir, "aligned", "aligned.npz")))
    ext = clean["extrinsic"].astype(np.float64)
    ours = camera_centers(ext)
    # Re-filmed frames (extra*_*.jpg) have no ground truth: NaN time, skipped below.
    frame_t = np.array([stamps[frame_index_of(p)] if is_video_frame(p) else np.nan for p in clean["image_paths"]])

    keep, gt_c, gt_R = [], [], []
    for i, t in enumerate(frame_t):
        if not np.isfinite(t):
            continue
        j, dt = nearest(gt[:, 0], t)
        if dt < 0.02:
            keep.append(i)
            gt_c.append(gt[j, 1:4])
            gt_R.append(Rotation.from_quat(gt[j, 4:8]).as_matrix())  # camera-to-world
    keep = np.array(keep)
    gt_c, gt_R = np.array(gt_c), np.array(gt_R)
    s, R, t = umeyama(ours[keep], gt_c)
    err = np.linalg.norm((s * ours[keep] @ R.T + t) - gt_c, axis=1)
    est_R = np.transpose(ext[keep, :, :3], (0, 2, 1))  # camera-to-world, ours
    rot_err = [np.degrees(Rotation.from_matrix(Rg.T @ (R @ Re)).magnitude()) for Rg, Re in zip(gt_R, est_R)]

    cam_h = float(np.median(ours[:, 2]))
    s_guess = assumed_height / cam_h

    # Depth: aligned.npz depth is in the same units as clean (alignment only rotates and moves).
    absrel, within = [], []
    h, w = aligned["depth"].shape[1:]
    for i in keep:
        j, dt = nearest(depth_ts, frame_t[i])
        if dt > 0.03:
            continue
        kd = cv2.imread(os.path.join(sequence, depth_rows[j][1]), cv2.IMREAD_UNCHANGED).astype(np.float64) / 5000.0
        kd = cv2.resize(kd, (w, h), interpolation=cv2.INTER_NEAREST)  # same stretch as VGGT's input
        pred = aligned["depth"][i].astype(np.float64) * s
        valid = (kd > 0.3) & (kd < 5.0) & np.isfinite(pred)
        r = np.abs(pred[valid] - kd[valid]) / kd[valid]
        absrel.append(np.mean(r))
        within.append(np.mean(np.maximum(pred[valid] / kd[valid], kd[valid] / pred[valid]) < 1.25))

    return {
        "frames_evaluated": int(len(keep)),
        "trajectory_length_m": float(np.linalg.norm(np.diff(gt_c, axis=0), axis=1).sum()),
        "ate_rmse_m": float(np.sqrt(np.mean(err ** 2))),
        "ate_max_m": float(err.max()),
        "rotation_error_median_deg": float(np.median(rot_err)),
        "metres_per_unit_true": float(s),
        "camera_height_m_true": cam_h * float(s),
        "metres_per_unit_from_assumed_height": float(s_guess),
        "scale_error_of_height_guess_pct": float(100 * (s_guess / s - 1)),
        "depth_absrel": float(np.mean(absrel)) if absrel else None,
        "depth_within_25pct": float(np.mean(within)) if within else None,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True)
    ap.add_argument("--sequence", required=True, help="Extracted TUM sequence folder")
    ap.add_argument("--frames-json", required=True, help="Timestamps written when the video was made")
    ap.add_argument("--assumed-height", type=float, default=1.4)
    args = ap.parse_args()
    print(json.dumps(evaluate(args.run, args.sequence, args.frames_json, args.assumed_height), indent=2))


if __name__ == "__main__":
    main()
