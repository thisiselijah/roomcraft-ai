"""A dense point cloud of the completed room, for showing it (not for SpatialLM).

room_fused.ply / room_filled.ply hold the fused surface's vertices, one every ~2 cm (the TSDF's
voxel), and their colours are a voxel's average. This samples the completed surface (fused
surface + floor/wall/box patches + smooth fill) every ~1 cm instead, and colours each measured
point from the single nearest frame that sees it (fuse.best_view_colours), so textures stay
sharp. Patches keep their own colours. The shape is the same surface: more points, not more
accuracy (that is set by VGGT's depth).

Writes export/room_dense.ply: metres, x y z, colour and `inferred` (0 measured, 1 patch,
2 smooth fill), like room_filled.ply.
Usage: python -m room_recon.dense --run output/myroom
"""
import argparse
import json
import os

import numpy as np
import trimesh

from room_recon.geometry import camera_centers

SPACING_M = 0.01


def _parts(run_dir):
    """(mesh, per-face flag, per-vertex colours) of the fused surface, the patches and the smooth fill."""
    from room_recon import fuse, plane_fill, smooth_fill

    out = []
    mesh = fuse.load_mesh(run_dir)
    if mesh is None:
        return out
    flags_path = os.path.join(run_dir, "fused", "room_fused.ply")
    inferred = plane_fill.read_ply(flags_path)[2] if os.path.exists(flags_path) else None
    if inferred is None or len(inferred) != len(mesh.vertices):
        inferred = np.zeros(len(mesh.vertices), bool)
    out.append((mesh, np.where(inferred[mesh.faces].any(axis=1), 1, 0)))
    planes = plane_fill.load_mesh(run_dir)
    if planes is not None and len(planes.faces):
        out.append((planes, np.full(len(planes.faces), 1)))
    smooth = smooth_fill.load_mesh(run_dir)
    if smooth is not None and len(smooth.faces):
        out.append((smooth, np.full(len(smooth.faces), 2)))
    return out


def sample(mesh, spacing, seed=0):
    """Points spread uniformly over the mesh, about one per spacing² of area, with colours
    interpolated from the vertices. Returns points, colours, face index."""
    n = max(int(mesh.area / spacing ** 2), 1)
    pts, fi = trimesh.sample.sample_surface(mesh, n, seed=seed)
    tri = mesh.triangles[fi]
    bary = trimesh.triangles.points_to_barycentric(tri, pts)
    vc = np.asarray(mesh.visual.vertex_colors)[:, :3].astype(np.float32)[mesh.faces[fi]]
    cols = np.clip(np.einsum("nk,nkc->nc", np.nan_to_num(bary, nan=1 / 3), vc), 0, 255).astype(np.uint8)
    return pts, cols, fi


def build(run_dir, clean, scale, spacing_m=SPACING_M, log=print):
    """Dense points (metres), colours and flags of a run, or None without a fused surface."""
    from room_recon.fuse import best_view_colours

    parts = _parts(run_dir)
    if not parts:
        return None
    spacing = spacing_m / scale
    cam_h = float(np.median(camera_centers(clean["extrinsic"].astype(np.float64))[:, 2]))
    voxel = cam_h / 70  # fuse's default voxel
    if "grid_depth" in clean:
        depth = clean["grid_depth"]
    else:
        ext = clean["extrinsic"].astype(np.float64)
        depth = np.einsum("nhwj,nj->nhw", clean["grid_points"].astype(np.float64), ext[:, 2, :3]) \
            + ext[:, 2, 3][:, None, None]
    P, C, F = [], [], []
    for k, (mesh, face_flag) in enumerate(parts):
        pts, cols, fi = sample(mesh, spacing, seed=k)
        flag = face_flag[fi].astype(np.uint8)
        if k == 0:  # the fused surface: measured points (and holes closed from their rim) from the photos
            m = flag == 0
            cols[m], _ = best_view_colours(pts[m], cols[m], clean, depth, voxel)
            m = flag == 1
            if m.any():
                cols[m], _ = best_view_colours(pts[m], cols[m], clean, depth, voxel, all_pixels=True, tol_vox=4.0)
        P.append(pts); C.append(cols); F.append(flag)
    P = np.vstack(P) * scale
    return P, np.vstack(C), np.concatenate(F)


def write(run_dir, scale=None, clean=None, spacing_m=SPACING_M, log=print):
    """export/room_dense.ply; returns its number of points (0 when there is nothing to write)."""
    from room_recon.plane_fill import write_ply

    out = os.path.join(run_dir, "export")
    if scale is None:
        path = os.path.join(out, "scale.json")
        if not os.path.exists(path):
            return 0
        with open(path) as f:
            scale = json.load(f)["metres_per_unit"]
    if clean is None:
        from room_recon.clean_walls import load

        clean = load(os.path.join(run_dir, "clean", "clean.npz"))
    res = build(run_dir, clean, scale, spacing_m, log)
    if res is None:
        return 0
    os.makedirs(out, exist_ok=True)
    write_ply(os.path.join(out, "room_dense.ply"), *res)
    log(f"Dense cloud: {len(res[0]):,} points every {spacing_m * 100:.0f} cm (export/room_dense.ply)")
    return len(res[0])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True, help="Run folder (fused/, holes/, export/scale.json)")
    ap.add_argument("--spacing-cm", type=float, default=SPACING_M * 100)
    ap.add_argument("--zips", action="store_true", help="pack the zips again")
    a = ap.parse_args()
    write(a.run, spacing_m=a.spacing_cm / 100)
    if a.zips:
        from room_recon.export import make_zips

        make_zips(a.run, os.path.join(a.run, "export"))


if __name__ == "__main__":
    main()
