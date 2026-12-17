"""The whole module A in one place: video in, hand-off files and a quality report out.

    reconstruct(video, run_dir)   frames -> VGGT -> level the floor -> clean -> finish
    finish(run_dir)               fuse -> holes -> floor/wall patches -> smooth fill -> reshoot guide
                                  -> metres + export + quality report

The Module A service (module_a/service/app.py) and the command line both call these, so there is one pipeline to maintain.
finish() is also what runs after 自動補洞 (fill_holes.run) and after a re-film (reshoot.merge).

Main steps (modules):            extract_frames, run_vggt, align_floor, clean_walls, fuse,
                                 fill_holes (hole analysis), plane_fill, smooth_fill, reshoot (guide),
                                 a4_scale, export, quality
Optional, on a kept run folder:  fill_holes.run (more frames from the same video),
                                 reshoot.merge + refine (add a re-filmed clip or photos)
Tools:                           eval_tum (accuracy against TUM ground truth), viz (3D view)

Usage:
    python -m room_recon.pipeline --video room.mp4 --out output/myroom [--frames 60] [--phone-height 1.4]
"""
import argparse
import glob
import os
from contextlib import nullcontext

import numpy as np

from room_recon import align_floor, clean_walls, export, extract_frames, fill_holes, fuse, plane_fill, reshoot, run_vggt, smooth_fill


def _progress(progress, frac, text):
    if progress is not None:
        progress(frac, desc=text)


def clean_step(run_dir):
    """clean_walls on run_dir/aligned -> run_dir/clean. Returns its report."""
    data = dict(np.load(os.path.join(run_dir, "aligned", "aligned.npz")))
    result = clean_walls.clean(data)
    clean_walls.write_outputs(os.path.join(run_dir, "clean"), data, result)
    return result["transform"]["report"]


def slim(run_dir):
    """Drop aligned.npz once clean.npz exists: later steps only read clean.npz (saves ~200 MB)."""
    path = os.path.join(run_dir, "aligned", "aligned.npz")
    if os.path.exists(path) and os.path.exists(os.path.join(run_dir, "clean", "clean.npz")):
        os.remove(path)


def finish(run_dir, phone_height=None, log=print, progress=None, extras=True, gpu=nullcontext):
    """Everything after cleaning. Returns {holes, planes, steps, n_walls, export}.
    extras=False skips the COLMAP model, dense cloud and zips (see export.run). gpu: see reconstruct."""
    _progress(progress, 0.76, "把所有畫面融合成一層表面")
    with gpu():
        fuse.run(run_dir, log=log)
        run_vggt.free_memory()
    _progress(progress, 0.82, "找破洞、補地板和牆、規劃補拍")
    holes, clean, analysis = fill_holes.inspect(run_dir, log=log, return_analysis=True)
    planes = plane_fill.run(run_dir, log=log, clean=clean, analysis=analysis)
    try:
        planes["smooth_faces"] = smooth_fill.run(run_dir, analysis["cam_h"], log=log)
    except Exception as e:  # display only: a failure must not lose the reconstruction
        log(f"Smooth fill failed: {e}")
    steps = reshoot.guide(run_dir, clean=clean, analysis=analysis, log=log)
    n_walls = sum(v is not None for v in analysis["walls"].values())
    del clean, analysis
    run_vggt.free_memory()
    _progress(progress, 0.9, "換算成公尺、品質報告、匯出檔案")
    try:
        exp = export.run(run_dir, phone_height, log=log, extras=extras)
    except Exception as e:  # a failed export must not lose the reconstruction
        log(f"Export failed: {e}")
        exp = None
    run_vggt.free_memory()
    return {"holes": holes, "planes": planes, "steps": steps, "n_walls": n_walls, "export": exp}


def reconstruct(video, run_dir, num_frames=60, phone_height=None, get_model=None, log=print, progress=None,
                keep_video=False, extras=True, gpu=nullcontext):
    """Video -> run_dir with everything. Returns finish()'s dict plus frames, checks, warnings,
    clean_report. Raises align_floor.FloorNotFound when no floor is seen.

    keep_video copies the video into run_dir/input/ first (自動補洞 needs the video to fetch more
    frames). extras=False skips what only a local run needs (dense cloud, COLMAP model, zips).
    get_model returns a loaded VGGT (default: load one). gpu() is entered around each step that
    uses the GPU (VGGT, fusion), so a service can share the GPU with others in between."""
    os.makedirs(run_dir, exist_ok=True)
    if keep_video:
        import shutil

        os.makedirs(os.path.join(run_dir, "input"), exist_ok=True)
        kept = os.path.join(run_dir, "input", os.path.basename(str(video)))
        shutil.copy2(video, kept)
        video = kept
    _progress(progress, 0.05, "從影片挑出清楚的畫面")
    extract_frames.extract(video, os.path.join(run_dir, "frames"), int(num_frames), log=log)
    frames = sorted(glob.glob(os.path.join(run_dir, "frames", "*.jpg")))

    _progress(progress, 0.25, "重建 3D（約 10-20 秒）")
    device = run_vggt.device()
    with gpu():
        model = get_model() if get_model else run_vggt.load_model(device)
        preds = run_vggt.predict(model, frames, device, log=log)
        del model

    _progress(progress, 0.6, "找地板、放平")
    result = align_floor.align(preds)
    del preds
    align_floor.write_outputs(os.path.join(run_dir, "aligned"), result, ply=False)
    checks, warnings = result["transform"]["checks"], result["transform"]["warnings"]
    del result
    run_vggt.free_memory()

    _progress(progress, 0.7, "清掉雜點、把房間轉正")
    clean_report = clean_step(run_dir)
    slim(run_dir)

    out = finish(run_dir, phone_height, log=log, progress=progress, extras=extras, gpu=gpu)
    out.update({"frames": frames, "checks": checks, "warnings": warnings, "clean_report": clean_report})
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--video", required=True)
    ap.add_argument("--out", required=True, help="Run folder to create")
    ap.add_argument("--frames", type=int, default=60)
    ap.add_argument("--phone-height", type=float, default=None, help="Metres (default 1.4); an A4 sheet wins")
    args = ap.parse_args()
    r = reconstruct(args.video, args.out, args.frames, args.phone_height)
    q = (r["export"] or {}).get("quality", {})
    print(f"Done: {args.out}  quality {q.get('overall')}  {q.get('metrics')}")
    if r["export"]:
        print("Hand-off zips:", ", ".join(os.path.basename(z) for z in r["export"]["zips"].values()))


if __name__ == "__main__":
    main()
