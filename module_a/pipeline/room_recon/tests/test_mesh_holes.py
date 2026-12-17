"""Small holes in a surface are closed (flat, same winding, flagged), large ones are left open
unless flat; a piece's own outer edge is never capped; rims through a shared corner are traced.

Run: python -m room_recon.tests.test_mesh_holes
"""
import numpy as np
import trimesh

from room_recon.mesh_holes import boundary_loops, fill_small_holes

FAILED = []


def check(name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'}  {name} {detail}")
    if not ok:
        FAILED.append(name)


def grid(n=60, step=0.02):
    """A flat 1.2 m square of triangles at z = 0.75 (a desk top), grey."""
    xs = np.arange(n + 1) * step
    X, Y = np.meshgrid(xs, xs, indexing="ij")
    V = np.column_stack([X.ravel(), Y.ravel(), np.full(X.size, 0.75)])
    idx = np.arange((n + 1) ** 2).reshape(n + 1, n + 1)
    a, b, c, d = idx[:-1, :-1].ravel(), idx[1:, :-1].ravel(), idx[1:, 1:].ravel(), idx[:-1, 1:].ravel()
    F = np.vstack([np.column_stack([a, b, c]), np.column_stack([a, c, d])])
    cols = np.full((len(V), 4), 200, np.uint8)
    return trimesh.Trimesh(V, F, vertex_colors=cols, process=False)


def cut(mesh, centre, radius):
    """Remove faces whose centroid is within radius of centre (x, y)."""
    cen = mesh.triangles_center[:, :2]
    keep = np.linalg.norm(cen - centre, axis=1) > radius
    out = trimesh.Trimesh(mesh.vertices, mesh.faces[keep], vertex_colors=mesh.visual.vertex_colors, process=False)
    return out


def main():
    m = grid()
    m = cut(m, np.array([0.3, 0.3]), 0.05)   # small hole, ~12 cm across
    m = cut(m, np.array([0.85, 0.8]), 0.2)   # large hole, ~44 cm across
    loops_before = boundary_loops(m.faces)
    out, added, closed = fill_small_holes(m, max_size=0.25)
    loops_after = boundary_loops(out.faces)
    check("found the outer border and two holes", len(loops_before) == 3, f"({len(loops_before)} loops)")
    check("closed exactly the small hole", closed == 1 and len(loops_after) == 2, f"(closed {closed}, left {len(loops_after)})")
    new_v = np.asarray(out.vertices)[added]
    check("patch lies flat on the surface", np.abs(new_v[:, 2] - 0.75).max() < 1e-9)
    check("patch is inside the small hole", np.linalg.norm(new_v[:, :2] - [0.3, 0.3], axis=1).max() < 0.06)
    check("same winding as the neighbours", out.is_winding_consistent)
    check("added vertices flagged", added.sum() == len(new_v) and added.sum() > 0, f"({added.sum()} vertices)")
    flat_holes()
    pinch()
    step_not_capped()
    texture_and_spacing()
    print("ALL PASSED" if not FAILED else f"FAILED: {FAILED}")
    raise SystemExit(1 if FAILED else 0)


def flat_holes():
    """With flat holes allowed up to 1.2 m: the 44 cm hole in the desk top is closed; the same
    hole in a bumpy surface is not; a separate 30 cm piece is not capped."""
    m = cut(cut(grid(), np.array([0.3, 0.3]), 0.05), np.array([0.85, 0.8]), 0.2)
    piece = grid(n=15)
    piece.vertices += [2.0, 0, 0]
    both = trimesh.util.concatenate([m, piece])
    out, added, closed = fill_small_holes(both, max_size=0.25, max_flat_size=1.2, flat_rms=0.02)
    new_v = np.asarray(out.vertices)[added]
    check("flat 44 cm hole closed too", closed == 2, f"(closed {closed})")
    check("separate piece not capped", (new_v[:, 0] < 1.5).all())
    check("winding still consistent", out.is_winding_consistent)
    bumpy = grid()
    v = np.asarray(bumpy.vertices).copy()
    v[:, 2] += 0.08 * np.sin(v[:, 0] * 12) * np.sin(v[:, 1] * 12)
    bumpy = cut(trimesh.Trimesh(v, bumpy.faces, vertex_colors=bumpy.visual.vertex_colors, process=False),
                np.array([0.6, 0.6]), 0.2)
    _, _, closed_b = fill_small_holes(bumpy, max_size=0.25, max_flat_size=1.2, flat_rms=0.02)
    check("uneven large hole left for re-filming", closed_b == 0, f"(closed {closed_b})")


def pinch():
    """Two square holes sharing one corner vertex: both rims are found and both closed."""
    m = grid()
    cen = m.triangles_center[:, :2]
    a = (np.abs(cen - [0.30, 0.30]) < 0.06).all(axis=1)  # cells 0.24-0.36
    b = (np.abs(cen - [0.42, 0.42]) < 0.06).all(axis=1)  # cells 0.36-0.48: touches a at (0.36, 0.36)
    m = trimesh.Trimesh(m.vertices, m.faces[~(a | b)], vertex_colors=m.visual.vertex_colors, process=False)
    loops = boundary_loops(m.faces)
    check("both holes through a shared corner found", len(loops) == 3, f"({len(loops)} loops)")
    out, _, closed = fill_small_holes(m, max_size=0.25)
    check("both closed", closed == 2 and len(boundary_loops(out.faces)) == 1, f"(closed {closed})")


def step_not_capped():
    """A 44 cm opening in a desk top with another surface 10 cm below it: not a hole (capping it
    would stack a third layer); the same opening with nothing below is closed."""
    m = cut(grid(), np.array([0.6, 0.6]), 0.2)
    under = grid(n=20)
    under.vertices += [0.4, 0.4, -0.10]
    kw = dict(max_size=0.25, max_flat_size=1.2, flat_rms=0.02, spacing=0.02, layer=0.15)
    _, _, alone = fill_small_holes(m, **kw)
    _, _, stacked = fill_small_holes(trimesh.util.concatenate([m, under]), **kw)
    check("empty opening closed, opening over a surface left", alone == 1 and stacked == 0,
          f"(closed {alone} and {stacked})")


def texture_and_spacing():
    """A floor of 10 cm black and white stripes with a 40 cm hole: the cap continues the stripes
    (mirrored from around the hole, not one grey average) and its points are as evenly spaced as
    the floor's (no crowded centre)."""
    from scipy.spatial import cKDTree

    m = grid()
    V = np.asarray(m.vertices)
    stripe = (np.floor(V[:, 0] / 0.1) % 2).astype(bool)
    cols = np.full((len(V), 4), 255, np.uint8)
    cols[stripe, :3] = 20
    m = trimesh.Trimesh(V, m.faces, vertex_colors=cols, process=False)
    m = cut(m, np.array([0.6, 0.6]), 0.2)
    out, added, closed = fill_small_holes(m, max_size=0.25, max_flat_size=1.0, flat_rms=0.01, spacing=0.02)
    P = np.asarray(out.vertices)[added]
    C = np.asarray(out.visual.vertex_colors)[added, :3].astype(float).mean(axis=1)
    truth = np.where(np.floor(P[:, 0] / 0.1) % 2, 20.0, 255.0)
    near = np.abs((P[:, 0] / 0.1) - np.round(P[:, 0] / 0.1)) > 0.25  # away from stripe edges
    right = float(np.mean(np.abs(C[near] - truth[near]) < 60))
    check("cap continues the stripes", closed == 1 and right > 0.7, f"({right:.0%} of points the stripe's colour)")
    d, _ = cKDTree(P).query(P, k=2)
    spread = np.percentile(d[:, 1], 10) / np.median(d[:, 1])
    check("cap points evenly spaced", spread > 0.4 and np.median(d[:, 1]) > 0.4 * 0.02,
          f"(nearest-neighbour 10th pct / median {spread:.2f}, median {np.median(d[:, 1]) * 100:.1f} cm)")
    check("winding still consistent with the texture fill", out.is_winding_consistent)


if __name__ == "__main__":
    main()
