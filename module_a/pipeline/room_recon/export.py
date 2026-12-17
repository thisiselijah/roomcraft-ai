"""Hand-off folder for the other modules: everything in metres, z up, floor at z = 0.

    D/export/
      room_filled.ply      for SpatialLM: fused surface points + floor/wall patches
                           (field `inferred`: 0 = measured, 1 = patch, 2 = smooth fill)
      room_fused.ply       measured points only (one layer per surface)
      colmap/              for 3DGS and other tools that read COLMAP models
        images/            the frames, full resolution
        sparse/0/          cameras.txt, images.txt, points3D.txt (text format)
      scale.json           metres per model unit and how it was obtained
      README.txt
    D/room_for_spatiallm.zip, D/room_for_3dgs.zip, D/room_all.zip   zipped, to send by mail
                           (mail renames .ply to .bin; Gmail takes at most 25 MB)

Scale: VGGT's units are arbitrary. If an A4 sheet lies on the floor in view (a4_scale.py), metres
come from it (about 1-2 %). Otherwise from the height the phone was held at (default 1.4 m):
metres per unit = phone height / median camera height, 5-6 % off on three TUM sequences.

COLMAP conventions match ours already (world-to-camera, x right, y down, z forward). VGGT saw
the frames resized to 518 px wide, so its intrinsics are scaled back to the full-resolution
frames, per axis. Each frame gets its own PINHOLE camera (VGGT estimates them per frame).

Usage:
    python -m room_recon.export --run D [--phone-height 1.4]
"""
import argparse
import json
import os
import shutil

import numpy as np
from PIL import Image
from scipy.spatial.transform import Rotation

from room_recon.geometry import camera_centers

DEFAULT_HEIGHT = 1.4


def height_for(run_dir):
    """Phone height used for a run: its own scale.json, or that of the run it was derived from
    (filled/, reshoot<k>/ live inside the original run's folder)."""
    d = os.path.abspath(run_dir)
    for _ in range(4):
        path = os.path.join(d, "export", "scale.json")
        if os.path.exists(path):
            with open(path) as f:
                return float(json.load(f).get("phone_height_m", DEFAULT_HEIGHT))
        d = os.path.dirname(d)
    return DEFAULT_HEIGHT


def write_colmap(out, clean, scale, frames_dir, points, colours, log=print):
    """COLMAP text model + images. Returns the number of images written."""
    img_dir = os.path.join(out, "images")
    sparse = os.path.join(out, "sparse", "0")
    os.makedirs(img_dir)
    os.makedirs(sparse)
    h, w = (int(x) for x in clean["image_hw"])
    ext = clean["extrinsic"].astype(np.float64)
    intr = clean["intrinsic"].astype(np.float64)
    cams, imgs = [], []
    for i, path in enumerate(clean["image_paths"]):
        if not clean["grid_keep"][i].any():  # a re-filmed frame dropped as misplaced: its pose is not trusted
            continue
        name = os.path.basename(str(path))
        src = os.path.join(frames_dir, name)
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(img_dir, name))
            with Image.open(src) as im:
                W, H = im.size
        else:  # frame file gone: save the image as VGGT saw it
            Image.fromarray(clean["grid_colors"][i]).save(os.path.join(img_dir, name), quality=95)
            W, H = w, h
        sx, sy = W / w, H / h
        K = intr[i]
        cam_id = len(cams) + 1
        cams.append(f"{cam_id} PINHOLE {W} {H} {K[0, 0] * sx:.6f} {K[1, 1] * sy:.6f} {K[0, 2] * sx:.6f} {K[1, 2] * sy:.6f}")
        q = Rotation.from_matrix(ext[i, :, :3]).as_quat()  # x y z w
        t = ext[i, :, 3] * scale
        imgs.append(f"{cam_id} {q[3]:.9f} {q[0]:.9f} {q[1]:.9f} {q[2]:.9f} {t[0]:.9f} {t[1]:.9f} {t[2]:.9f} {cam_id} {name}\n")
    with open(os.path.join(sparse, "cameras.txt"), "w") as f:
        f.write("# Camera list with one line of data per camera:\n#   CAMERA_ID, MODEL, WIDTH, HEIGHT, PARAMS[]\n")
        f.write(f"# Number of cameras: {len(cams)}\n" + "\n".join(cams) + "\n")
    with open(os.path.join(sparse, "images.txt"), "w") as f:
        f.write("# Image list with two lines of data per image:\n"
                "#   IMAGE_ID, QW, QX, QY, QZ, TX, TY, TZ, CAMERA_ID, NAME\n#   POINTS2D[] as (X, Y, POINT3D_ID)\n")
        f.write(f"# Number of images: {len(imgs)}\n" + "\n".join(imgs) + "\n")
    with open(os.path.join(sparse, "points3D.txt"), "w") as f:
        f.write("# 3D point list with one line of data per point:\n"
                "#   POINT3D_ID, X, Y, Z, R, G, B, ERROR, TRACK[] as (IMAGE_ID, POINT2D_IDX)\n")
        f.write(f"# Number of points: {len(points)}\n")
        for j, (p, c) in enumerate(zip(points, colours), 1):
            f.write(f"{j} {p[0]:.5f} {p[1]:.5f} {p[2]:.5f} {int(c[0])} {int(c[1])} {int(c[2])} 0\n")
    log(f"COLMAP model: {len(imgs)} images, {len(points):,} points")
    return len(imgs)


def make_zips(run_dir, out):
    """Zips to send: mail programs rename .ply (an unknown type to them) to .bin, and Gmail takes
    at most 25 MB, so each teammate gets their own, smaller zip.
      room_for_spatiallm.zip   room_filled.ply, scale.json, README.txt
      room_for_3dgs.zip        colmap/ (images + sparse model), scale.json, README.txt
      room_all.zip             everything"""
    import zipfile

    def pack(name, members):
        path = os.path.join(run_dir, name)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for rel in members:
                full = os.path.join(out, rel)
                if os.path.isdir(full):
                    for root, _, files in os.walk(full):
                        for fn in sorted(files):
                            fp = os.path.join(root, fn)
                            z.write(fp, os.path.relpath(fp, out))
                elif os.path.exists(full):
                    z.write(full, rel)
        return path

    common = ["scale.json", "quality.json", "README.txt"]
    for old in ("export.zip",):  # name used before
        if os.path.exists(os.path.join(run_dir, old)):
            os.remove(os.path.join(run_dir, old))
    # room_fused.ply is room_filled.ply's points with inferred == 0: leave it out to stay small.
    # room_dense.ply (for showing the room) gets its own zip: in room_all it would pass 25 MB.
    zips = {"spatiallm": pack("room_for_spatiallm.zip", ["room_filled.ply"] + common),
            "3dgs": pack("room_for_3dgs.zip", ["colmap"] + common),
            "all": pack("room_all.zip", sorted(n for n in os.listdir(out) if n != "room_dense.ply"))}
    if os.path.exists(os.path.join(out, "room_dense.ply")):
        zips["dense"] = pack("room_dense.zip", ["room_dense.ply"] + common)
    return zips


INFERRED_TXT = (
    "                  Vertex field `inferred`: 0 = measured, 1 = patch (flat floor/wall/furniture\n"
    "                  patches, small holes closed from their rim), 2 = smooth fill (larger holes closed\n"
    "                  by a smooth Poisson surface: an approximation). Keep inferred == 0 for measured\n"
    "                  points only, or drop 2 to leave out the approximations.\n")


DENSE_TXT = (
    "room_dense.ply    for showing the room: the same completed surface sampled every ~1 cm, measured\n"
    "                  points coloured from the sharpest photo; same fields (room_dense.zip).\n")


def _dense(run_dir, scale, clean=None, log=print):
    """export/room_dense.ply; a failure must not stop the export."""
    from room_recon import dense

    try:
        return dense.write(run_dir, scale, clean=clean, log=log)
    except Exception as e:
        log(f"Dense cloud failed: {e}")
        return 0


def refresh_filled(run_dir, scale=None, zips=False, dense=True):
    """export/room_filled.ply from holes/room_filled.ply, in metres, flags kept; with zips, the
    zips are packed again (after smooth_fill was added to a run exported before it); with dense,
    room_dense.ply is written too."""
    from room_recon.plane_fill import read_ply, write_ply

    out = os.path.join(run_dir, "export")
    filled = os.path.join(run_dir, "holes", "room_filled.ply")
    if scale is None:
        path = os.path.join(out, "scale.json")
        if not os.path.exists(path):
            return False
        with open(path) as f:
            scale = json.load(f)["metres_per_unit"]
    if not os.path.exists(filled) or not os.path.isdir(out):
        return False
    fp, fc, fi = read_ply(filled, raw=True)
    write_ply(os.path.join(out, "room_filled.ply"), fp.astype(np.float64) * scale, fc, fi)
    readme = os.path.join(out, "README.txt")
    if os.path.exists(readme):  # written before the field had a third value
        with open(readme) as f:
            text = f.read()
        old = "                  Vertex field `inferred`: 0 = measured, 1 = patch (filter them if unwanted).\n"
        if old in text:
            text = text.replace(old, INFERRED_TXT)
        if DENSE_TXT not in text:  # written before room_dense.ply existed
            text = text.replace("room_fused.ply    measured", DENSE_TXT + "room_fused.ply    measured")
        with open(readme, "w") as f:
            f.write(text)
    if dense:
        _dense(run_dir, scale)
    if zips:
        make_zips(run_dir, out)
    return True


def run(run_dir, phone_height=None, colmap_points=150_000, log=print, extras=True):
    """Write run_dir/export/ and run_dir/export.zip. Returns a report (scale, room size, paths).

    extras=False writes only what the service hands on (room_filled.ply, room_fused.ply,
    scale.json, quality.json): no COLMAP model, dense cloud or zips, which take time and disk."""
    from room_recon.clean_walls import load
    from room_recon.plane_fill import read_ply, write_ply

    if phone_height is None:
        phone_height = height_for(run_dir)
    clean = load(os.path.join(run_dir, "clean", "clean.npz"))
    cam_h = float(np.median(camera_centers(clean["extrinsic"].astype(np.float64))[:, 2]))
    from room_recon import a4_scale

    try:
        a4, a4_rep = a4_scale.run(run_dir, log=log)
    except Exception as e:  # a failed detection must not stop the export
        a4, a4_rep = None, {"frames": 0, "reason": f"A4 detection failed: {e}"}
    if a4 is not None:
        scale, method = a4, "a4"
        phone_height = scale * cam_h  # what the A4 says the phone height was
    else:
        scale, method = float(phone_height) / cam_h, "phone_height"
    out = os.path.join(run_dir, "export")
    if os.path.isdir(out):
        shutil.rmtree(out)
    os.makedirs(out)

    fused = os.path.join(run_dir, "fused", "room_fused.ply")
    if os.path.exists(fused):
        pts, cols, inferred = read_ply(fused)
    else:  # no fusion: the cleaned, downsampled cloud
        import trimesh

        pc = trimesh.load(os.path.join(run_dir, "clean", "room_clean.ply"))
        pts, cols = np.asarray(pc.vertices), np.asarray(pc.colors)[:, :3].astype(np.uint8)
        inferred = np.zeros(len(pts), bool)
    pts_m = pts.astype(np.float64) * scale
    write_ply(os.path.join(out, "room_fused.ply"), pts_m, cols, inferred.astype(np.uint8))
    filled = os.path.join(run_dir, "holes", "room_filled.ply")
    if os.path.exists(filled):
        refresh_filled(run_dir, scale, dense=extras)  # writes room_dense.ply too
    elif extras:
        _dense(run_dir, scale, clean=clean, log=log)

    rng = np.random.default_rng(0)
    pick = rng.choice(len(pts_m), min(colmap_points, len(pts_m)), replace=False)
    n_img = write_colmap(os.path.join(out, "colmap"), clean, scale, os.path.join(run_dir, "frames"),
                         pts_m[pick], cols[pick], log=log) if extras else 0

    lo, hi = np.percentile(pts_m, 1, axis=0), np.percentile(pts_m, 99, axis=0)
    size = (hi - lo).round(2).tolist()
    note = (f"from an A4 sheet seen in {a4_rep['frames']} frames (about 1-2 %)" if method == "a4" else
            f"from the phone height (about 5-6 % off on TUM sequences); A4: {a4_rep.get('reason', 'not found')}")
    info = {"metres_per_unit": scale, "method": method, "phone_height_m": float(phone_height), "note": note,
            "a4": a4_rep, "extent_m": {"x": size[0], "y": size[1], "z": size[2]}, "images": n_img}
    with open(os.path.join(out, "scale.json"), "w") as f:
        json.dump(info, f, indent=2)
    from room_recon import quality

    try:
        q = quality.compute(run_dir, clean=clean, metres_per_unit=scale, scale_method=method)
        shutil.copy2(os.path.join(run_dir, "quality.json"), os.path.join(out, "quality.json"))
    except Exception as e:  # the report must not stop the export
        q = {"overall": None, "error": str(e)}
    info["quality"] = q
    with open(os.path.join(out, "README.txt"), "w") as f:
        f.write(
            "Room reconstruction (module A) hand-off\n"
            "========================================\n"
            "Coordinates: metres, right-handed, Z up, floor at z = 0, walls along x and y when found.\n"
            f"Scale: {note}.\n\n"
            "room_filled.ply   for SpatialLM: surface points + the fills closing holes (flagged, see below).\n"
            + INFERRED_TXT + DENSE_TXT +
            "room_fused.ply    measured surface points only.\n"
            "colmap/           COLMAP text model (sparse/0) + images, for 3D Gaussian Splatting etc.\n"
            "                  One PINHOLE camera per image; poses are world-to-camera as COLMAP expects.\n"
            "                  Note the world is Z up; if a tool assumes Y up, rotate or use its auto-orient.\n"
            "scale.json        metres per original model unit, and the extent of the points.\n"
            f"quality.json      quality report, overall: {q.get('overall')} (consistency = how far apart frames put\n"
            "                  the same surface; coverage = share of the room seen; floor = flatness).\n")
    if not extras:
        log(f"Export: {out} ({size[0]:.1f} x {size[1]:.1f} x {size[2]:.1f} m, {scale:.3f} m per unit)")
        info["dir"], info["zip"], info["zips"] = out, None, {}
        return info
    zips = make_zips(run_dir, out)
    log(f"Export: {out} ({size[0]:.1f} x {size[1]:.1f} x {size[2]:.1f} m, {scale:.3f} m per unit); "
        + ", ".join(f"{os.path.basename(z)} {os.path.getsize(z) / 1e6:.0f} MB" for z in zips.values()))
    info["dir"], info["zip"], info["zips"] = out, zips["all"], zips
    return info


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True)
    ap.add_argument("--phone-height", type=float, default=None, help="Metres; default 1.4 or the run's earlier value")
    args = ap.parse_args()
    run(args.run, args.phone_height)


if __name__ == "__main__":
    main()
