"""Fuse all frames' depth into one surface (TSDF), instead of stacking one mesh per frame.

Why: the per-frame view stacks a slightly different copy of each surface from every frame that
saw it, so a desk seen by a dozen frames is a dozen slightly shifted layers, with fuzzy edges.
A truncated signed distance field (TSDF) averages them: the room is cut into voxels (camera
height / 70, about 2 cm at 1.4 m), every frame tells each voxel near its surface how far in
front of or behind that surface it is, the values are averaged over frames, and the zero
crossing is extracted as one mesh (marching cubes). Free space seen through by any frame also
votes, so points floating in mid-air are averaged away.

Input: clean.npz (cleaned depth per frame, cameras, colours; z up, floor at z = 0).
Outputs (D/fused/):
  fused.ply        coloured triangle mesh, for display; holes up to ~25 cm across closed
                   (mesh_holes.py)
  room_fused.ply   its vertices as a point cloud (one layer per surface), for SpatialLM;
                   field `inferred` = 1 for the vertices that close small holes

Usage:
    python -m room_recon.fuse --run D
"""
import argparse
import os
import time

import numpy as np
import trimesh

from room_recon.geometry import camera_centers


def _bounds(points, voxel, margin=3):
    lo = np.percentile(points, 0.2, axis=0) - margin * voxel
    hi = np.percentile(points, 99.8, axis=0) + margin * voxel
    return lo, hi


def integrate(clean, voxel_rel=1 / 70, trunc_vox=4.0, trunc_rel=0.05, max_voxels=48_000_000, device=None, log=print):
    """Build the TSDF. Returns (tsdf float32, weight uint8 = number of views, capped at 255) as numpy
    arrays, the grid origin and voxel size. Colours come later, from the best single view.

    VGGT's frames disagree on where a surface is by about 2 % of the viewing distance (5 cm
    median, 10 cm for the worst tenth on an 85 s office walk). With a fixed 8 cm truncation two
    such copies cancel instead of averaging, punching holes in desks. So the truncation grows
    with distance (trunc_rel of the depth, at least trunc_vox voxels), and nearer views, which
    are more accurate, weigh more (weight = camera height / depth)."""
    import torch

    dev = device or ("cuda" if torch.cuda.is_available() else "cpu")
    ext = clean["extrinsic"].astype(np.float64)
    cam_h = float(np.median(camera_centers(ext)[:, 2]))
    voxel = voxel_rel * cam_h
    lo, hi = _bounds(clean["world_points"].astype(np.float64), voxel)
    dims = np.ceil((hi - lo) / voxel).astype(int)
    if dims.prod() > max_voxels:  # a large space: coarser voxels rather than running out of memory
        voxel *= float((dims.prod() / max_voxels) ** (1 / 3))
        dims = np.ceil((hi - lo) / voxel).astype(int)
    trunc_min = trunc_vox * voxel
    log(f"TSDF: {dims[0]}x{dims[1]}x{dims[2]} voxels of {voxel / cam_h * 140:.1f} cm on {dev}")

    if "grid_depth" in clean:
        depth_np = clean["grid_depth"]
    else:  # older clean.npz: depth = camera z of the grid points
        gp = clean["grid_points"].astype(np.float64)
        depth_np = np.einsum("nhwj,nj->nhw", gp, ext[:, 2, :3]) + ext[:, 2, 3][:, None, None]
    depth = torch.as_tensor(np.where(clean["grid_keep"], depth_np, 0.0), dtype=torch.float32, device=dev)
    n, h, w = depth.shape
    R = torch.as_tensor(ext[:, :, :3], dtype=torch.float32, device=dev)
    t = torch.as_tensor(ext[:, :, 3], dtype=torch.float32, device=dev)
    K = torch.as_tensor(clean["intrinsic"].astype(np.float64), dtype=torch.float32, device=dev)

    tsdf = torch.ones(int(dims.prod()), dtype=torch.float32, device=dev)
    weight = torch.zeros_like(tsdf)  # sum of view weights
    count = torch.zeros(len(tsdf), dtype=torch.uint8, device=dev)  # number of views
    lo_t = torch.as_tensor(lo, dtype=torch.float32, device=dev)
    ny, nz = int(dims[1]), int(dims[2])
    chunk = 4_000_000
    for start in range(0, len(tsdf), chunk):
        idx = torch.arange(start, min(start + chunk, len(tsdf)), device=dev)
        ijk = torch.stack([idx // (ny * nz), (idx // nz) % ny, idx % nz], dim=1).float()
        centres = lo_t + (ijk + 0.5) * voxel
        ts, wt, cn = tsdf[idx], weight[idx], count[idx]
        for f in range(n):
            cam = centres @ R[f].T + t[f]
            z = cam[:, 2]
            zs = z.clamp(min=1e-6)
            u = torch.round(K[f, 0, 0] * cam[:, 0] / zs + K[f, 0, 2]).long()
            v = torch.round(K[f, 1, 1] * cam[:, 1] / zs + K[f, 1, 2]).long()
            ok = (z > 1e-6) & (u >= 0) & (u < w) & (v >= 0) & (v < h)
            d = torch.zeros_like(z)
            d[ok] = depth[f, v[ok], u[ok]]
            sdf = d - z
            trunc = torch.clamp(trunc_rel * d, min=trunc_min)
            ok &= (d > 0) & (sdf > -trunc)  # behind a surface by more than trunc: unknown, leave it
            if not ok.any():
                continue
            val = torch.clamp(sdf[ok] / trunc[ok], max=1.0)
            w_new = torch.clamp(cam_h / d[ok], max=2.0)
            w_old = wt[ok]
            ts[ok] = (ts[ok] * w_old + val * w_new) / (w_old + w_new)
            wt[ok] = w_old + w_new
            cn[ok] = torch.clamp(cn[ok].int() + 1, max=255).to(torch.uint8)
        tsdf[idx], weight[idx], count[idx] = ts, wt, cn
    out = (tsdf.reshape(*dims).cpu().numpy(), count.reshape(*dims).cpu().numpy())
    del tsdf, weight, count, depth
    if dev == "cuda":
        torch.cuda.empty_cache()
    return out, lo, voxel


def bridge_gaps(tsdf, seen, iters=2):
    """Give unobserved voxels next to observed ones the mean of their observed neighbours, iters
    voxels deep; returns the grown seen mask (tsdf is changed in place).

    Where only two or three frames saw a floor, about a fifth of the voxels beside the surface
    were observed by none (their pixel was cleaned away, or every frame just missed them), and
    the corner check in extract() then dropped about 80 % of the surface there, leaving
    holes the size of a rug. Averages of neighbours only continue surfaces that are there; large
    unseen areas stay unobserved, so no walls are invented at the edge of what was filmed."""
    from scipy.ndimage import uniform_filter

    for _ in range(iters):
        s = seen.astype(np.float32)
        den = uniform_filter(s, size=3, mode="constant")
        new = ~seen & (den > 0)
        if not new.any():
            break
        num = uniform_filter(np.where(seen, tsdf, 0).astype(np.float32), size=3, mode="constant")
        tsdf[new] = num[new] / den[new]
        seen = seen | new
        del s, den, num, new
    return seen


def extract(tsdf, weight, lo, voxel, min_weight=1, min_component=200, bridge=2, support=None, max_support=2_000_000):
    """Marching cubes on the TSDF; drops faces touching unobserved voxels (false walls at the
    edge of what was seen) and small floating pieces. With support (the measured points),
    small gaps in what was observed are bridged first (bridge_gaps), and a face that needed the
    bridge is kept only within 1.5 voxels of a measured point: in a hole the points are there,
    while beside an object's outline (seen-empty space next to its inside) the bridge would
    invent a skirt. Returns a coloured trimesh or None."""
    from skimage.measure import marching_cubes

    seen = weight >= min_weight
    strict = seen
    if bridge and support is not None and len(support):
        seen = bridge_gaps(tsdf, seen.copy(), bridge)
    if seen.sum() < 8 or tsdf[seen].min() > 0 or tsdf[seen].max() < 0:
        return None
    verts, faces, _, _ = marching_cubes(tsdf, level=0.0, mask=seen)
    verts = verts.astype(np.float64)
    # Every cell corner of a face must have been observed.
    cell = np.floor(verts).astype(int)
    cell = np.clip(cell, 0, np.array(tsdf.shape) - 2)
    corner_ok = np.ones(len(verts), bool)
    strict_ok = np.ones(len(verts), bool)
    for dx in (0, 1):
        for dy in (0, 1):
            for dz in (0, 1):
                corner_ok &= seen[cell[:, 0] + dx, cell[:, 1] + dy, cell[:, 2] + dz]
                if strict is not seen:
                    strict_ok &= strict[cell[:, 0] + dx, cell[:, 1] + dy, cell[:, 2] + dz]
    keep = corner_ok[faces].all(axis=1)
    if strict is not seen:
        from scipy.spatial import cKDTree

        bridged = keep & ~strict_ok[faces].all(axis=1)
        if bridged.any():
            pts = np.asarray(support, np.float32)
            if len(pts) > max_support:
                pts = pts[np.random.default_rng(0).choice(len(pts), max_support, replace=False)]
            centre = lo + (verts[faces[bridged]].mean(axis=1) + 0.5) * voxel
            near = cKDTree(pts).query(centre, distance_upper_bound=1.5 * voxel)[0] < np.inf
            keep[np.flatnonzero(bridged)[~near]] = False
    faces = faces[keep]
    if not len(faces):
        return None
    cols = np.full((len(verts), 3), 160, np.uint8)  # grey until colour_from_best_view
    world = lo + (verts + 0.5) * voxel
    mesh = trimesh.Trimesh(world, faces, vertex_colors=np.column_stack([cols, np.full(len(cols), 255, np.uint8)]),
                           process=False)
    mesh.remove_unreferenced_vertices()
    # Drop small floating pieces (leftover noise).
    labels = trimesh.graph.connected_component_labels(mesh.face_adjacency, node_count=len(mesh.faces))
    sizes = np.bincount(labels)
    mesh.update_faces(sizes[labels] >= min_component)
    mesh.remove_unreferenced_vertices()
    return mesh


def colour_from_best_view(mesh, clean, depth_np, voxel, device=None, only=None, all_pixels=False, tol_vox=2.0):
    """Recolour the mesh vertices from the single best frame each: the nearest one that actually
    sees the vertex (its depth there agrees within tol_vox voxels). The averaged voxel colour is
    blurred, as frames differ in exposure and focus; one sharp view looks much better.

    only: bool mask of the vertices to recolour (default all). all_pixels: also use pixels that
    cleaning dropped (low confidence, edge): for closed holes, which are mostly spots the video
    did film but whose depth was too unsure to make a surface; the photo there is still real.
    Returns the mesh and a bool mask of the vertices that got a colour from a frame."""
    sel = np.ones(len(mesh.vertices), bool) if only is None else np.asarray(only, bool)
    all_cols = np.asarray(mesh.visual.vertex_colors)[:, :3].copy()
    cols, seen = best_view_colours(np.asarray(mesh.vertices)[sel], all_cols[sel], clean, depth_np, voxel,
                                   device=device, all_pixels=all_pixels, tol_vox=tol_vox)
    all_cols[sel] = cols
    mesh.visual.vertex_colors = np.column_stack([all_cols, np.full(len(all_cols), 255, np.uint8)])
    got = np.zeros(len(sel), bool)
    got[sel] = seen
    return mesh, got


def best_view_colours(points, colours, clean, depth_np, voxel, device=None, all_pixels=False, tol_vox=2.0):
    """Colours of points (n, 3) from the nearest frame that sees each (as colour_from_best_view);
    points no frame sees keep colours. Returns (colours, seen mask)."""
    import torch

    dev = device or ("cuda" if torch.cuda.is_available() else "cpu")
    V = torch.as_tensor(np.asarray(points), dtype=torch.float32, device=dev)
    ext = clean["extrinsic"].astype(np.float64)
    R = torch.as_tensor(ext[:, :, :3], dtype=torch.float32, device=dev)
    t = torch.as_tensor(ext[:, :, 3], dtype=torch.float32, device=dev)
    K = torch.as_tensor(clean["intrinsic"].astype(np.float64), dtype=torch.float32, device=dev)
    depth = torch.as_tensor(depth_np if all_pixels else np.where(clean["grid_keep"], depth_np, 0.0),
                            dtype=torch.float32, device=dev)
    img = torch.as_tensor(clean["grid_colors"], dtype=torch.uint8, device=dev)
    n, h, w = depth.shape
    best = torch.full((len(V),), float("inf"), device=dev)
    col = torch.as_tensor(np.asarray(colours, np.uint8), dtype=torch.uint8, device=dev).clone()
    for f in range(n):
        cam = V @ R[f].T + t[f]
        z = cam[:, 2]
        zs = z.clamp(min=1e-6)
        u = torch.round(K[f, 0, 0] * cam[:, 0] / zs + K[f, 0, 2]).long()
        v = torch.round(K[f, 1, 1] * cam[:, 1] / zs + K[f, 1, 2]).long()
        ok = (z > 1e-6) & (u >= 0) & (u < w) & (v >= 0) & (v < h)
        d = torch.zeros_like(z)
        d[ok] = depth[f, v[ok], u[ok]]
        ok &= (d > 0) & ((d - z).abs() < torch.clamp(0.04 * d, min=tol_vox * voxel)) & (z < best)
        best[ok] = z[ok]
        col[ok] = img[f, v[ok], u[ok]]
    return col.cpu().numpy(), torch.isfinite(best).cpu().numpy()


def run(run_dir, clean=None, log=print, small_hole_m=0.25, flat_hole_m=1.2, flat_rms_m=0.02, **kw):
    """Fuse a run (clean/clean.npz) into run_dir/fused/fused.ply and room_fused.ply. Returns a report."""
    from room_recon.clean_walls import load
    from room_recon.plane_fill import write_ply

    if clean is None:
        clean = load(os.path.join(run_dir, "clean", "clean.npz"))
    t0 = time.time()
    (tsdf, weight), lo, voxel = integrate(clean, log=log, **kw)
    mesh = extract(tsdf, weight, lo, voxel, support=clean["world_points"])
    del tsdf, weight
    if mesh is not None:
        if "grid_depth" in clean:
            depth_np = clean["grid_depth"]
        else:
            ext = clean["extrinsic"].astype(np.float64)
            depth_np = np.einsum("nhwj,nj->nhw", clean["grid_points"].astype(np.float64), ext[:, 2, :3]) \
                + ext[:, 2, 3][:, None, None]
        mesh, _ = colour_from_best_view(mesh, clean, depth_np, voxel)
    out = os.path.join(run_dir, "fused")
    os.makedirs(out, exist_ok=True)
    if mesh is None:
        log("TSDF: no surface found")
        return {"faces": 0}
    # Close small holes (up to ~25 cm across) and flat ones (up to ~1.2 m: floor, wall, desk top);
    # their vertices are flagged inferred.
    from room_recon.mesh_holes import fill_small_holes

    cam_h = float(np.median(camera_centers(clean["extrinsic"].astype(np.float64))[:, 2]))
    m_unit = cam_h / 1.4  # model units per metre (phone at about 1.4 m)
    mesh, added, closed = fill_small_holes(mesh, max_size=small_hole_m * m_unit,
                                           max_flat_size=flat_hole_m * m_unit, flat_rms=flat_rms_m * m_unit,
                                           spacing=voxel, layer=0.15 * m_unit)
    photo = 0
    if closed:  # closed holes the video did film take the photo's colour, not the rim's average
        mesh, got = colour_from_best_view(mesh, clean, depth_np, voxel, only=added, all_pixels=True, tol_vox=4.0)
        photo = int(got.sum())
    mesh.export(os.path.join(out, "fused.ply"))
    cols = np.asarray(mesh.visual.vertex_colors)[:, :3]
    write_ply(os.path.join(out, "room_fused.ply"), np.asarray(mesh.vertices), cols, added.astype(np.uint8))
    log(f"TSDF: {len(mesh.faces):,} faces, {len(mesh.vertices):,} points, {closed} holes closed "
        f"({photo:,} of {int(added.sum()):,} new points coloured from a frame), "
        f"in {time.time() - t0:.1f}s")
    return {"faces": int(len(mesh.faces)), "points": int(len(mesh.vertices)), "voxel": float(voxel),
            "small_holes_closed": int(closed), "points_added": int(added.sum()),
            "points_photo_coloured": photo}


def load_mesh(run_dir):
    path = os.path.join(run_dir, "fused", "fused.ply")
    return trimesh.load(path, process=False) if os.path.exists(path) else None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True, help="Folder with clean/clean.npz")
    ap.add_argument("--voxel-rel", type=float, default=1 / 70, help="Voxel size in camera heights")
    args = ap.parse_args()
    run(args.run, voxel_rel=args.voxel_rel)


if __name__ == "__main__":
    main()
