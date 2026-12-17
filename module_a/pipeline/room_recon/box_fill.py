"""Close the unseen faces of box-shaped furniture (bed, cabinet, sofa base, desk top).

Most furniture is a box standing square to the walls. Where its top or sides were filmed only
in part, the rest of the box is inferred from the part that was seen, as plane_fill does for
the floor and walls: no model, only the shape. Chairs, plants and lamps are not boxes and are
left alone (only re-filming can fill those).

How it works, on the voxel grid of the hole analysis (fill_holes.analyse, ~7 cm cells):
  - furniture: occupied cells above the floor, inside the room's outline, without the walls and
    the columns that reach most of the way to the ceiling (walls, wardrobes against them);
    connected cells are one piece;
  - a piece is a box when most of its top lies at one height (the top of a bed or cabinet);
    the box is its extent along the walls' directions, from the floor to that height;
  - its top is closed where nothing was measured at that height; its sides only when the
    piece's sides were mostly seen as solid (a cabinet, a bed base; not a table on legs), and
    not along a wall (the back of a cabinet against the wall can never be seen);
  - nothing is added where a camera saw through (free space): under a desk, in front of an
    open shelf;
  - each square takes the colour of the measured points on that face of the box.

Squares are returned like plane_fill.patches (corners, colours, names "furniture N").
"""
import numpy as np
from scipy import ndimage

from room_recon.fill_holes import SIDES


def pieces(analysis, min_cells=20, tall=0.6):
    """Labelled furniture cells (int grid, 0 = none) and their count."""
    occ = analysis["occupied"].copy()
    occ[:, :, 0] = False  # the floor
    nz = occ.shape[2]
    grid, v = analysis["grid"], analysis["voxel"]
    for name, axis, high in SIDES:  # the walls
        w = analysis["walls"][name]
        if w is None:
            continue
        k = int(np.floor((w - grid.lo[axis]) / v))
        sl = [slice(None)] * 3
        sl[axis] = slice(max(k - 1, 0), k + 2)
        occ[tuple(sl)] = False
    tall_cols = analysis["occupied"][:, :, 1:].sum(axis=2) >= tall * max(nz - 1, 1)
    occ &= ~tall_cols[:, :, None]
    if "footprint" in analysis:
        occ &= analysis["footprint"][:, :, None]
    labels, n = ndimage.label(occ, structure=np.ones((3, 3, 3), bool))
    if not n:
        return labels, 0
    sizes = np.bincount(labels.ravel())
    small = sizes < min_cells
    small[0] = False
    labels[small[labels]] = 0
    labels, n = ndimage.label(labels > 0, structure=np.ones((3, 3, 3), bool))
    return labels, n


def fit(cells, min_top_layer=2, min_area=6, min_fill=0.6, rounds=4):
    """Boxes in a piece (cell indices (n, 3)): a list of (lo_ij, hi_ij, top layer).

    Pieces touching each other are one piece (a chair pushed against a desk, a bed beside a
    cabinet), so the piece is split by height: the most common top layer over its columns,
    and the 2D-connected columns ending there (within one layer), make a box when they fill
    most of their rectangle; the rest of the piece is searched again."""
    cols = {}
    for i, j, k in cells:
        cols[(i, j)] = max(cols.get((i, j), -1), k)
    ij = np.array(list(cols.keys()))
    tops = np.array(list(cols.values()))
    lo_all = ij.min(axis=0)
    shape = ij.max(axis=0) - lo_all + 1
    top_map = np.full(shape, -1)
    top_map[tuple((ij - lo_all).T)] = tops
    boxes = []
    for _ in range(rounds):
        left = top_map >= min_top_layer
        if left.sum() < min_area:
            break
        top = int(np.bincount(top_map[left]).argmax())
        at = left & (np.abs(top_map - top) <= 1)
        labels, n = ndimage.label(at, structure=np.ones((3, 3), bool))
        for r, sl in enumerate(ndimage.find_objects(labels), start=1):
            region = labels[sl] == r
            if region.sum() < min_area or min(region.shape) < 2:
                continue
            if region.mean() < min_fill:  # not rectangular: an L of two things, a chair
                continue
            lo = lo_all + np.array([sl[0].start, sl[1].start])
            hi = lo_all + np.array([sl[0].stop - 1, sl[1].stop - 1])
            boxes.append((lo, hi, top))
        top_map[at] = -1  # done with this height, boxed or not
    return boxes


def patches(clean, analysis, solid_share=0.4, wall_gap=2):
    """Squares closing the unseen faces of box-shaped furniture: corners (n, 4, 3), colours
    (n, 3), names (n,)."""
    grid, v = analysis["grid"], analysis["voxel"]
    occ, free = analysis["occupied"], analysis["free"]
    labels, n = pieces(analysis)
    pts = clean["world_points"].astype(np.float64)
    cols = clean["colors"]
    corners, colours, names = [], [], []
    wall_idx = {}
    for name, axis, high in SIDES:
        w = analysis["walls"][name]
        if w is not None:
            wall_idx[name] = int(np.floor((w - grid.lo[axis]) / v))
    for p, sl in enumerate(ndimage.find_objects(labels), start=1):
        if sl is None:
            continue
        cells = np.argwhere(labels[sl] == p) + np.array([s.start for s in sl])
        for b, box in enumerate(fit(cells)):
            c, col = _close_box(box, grid, v, occ, free, wall_idx, pts, cols, solid_share, wall_gap)
            if len(c):
                corners.append(c)
                colours.append(col)
                names += [f"furniture {p}.{b}"] * len(c)
    if not corners:
        return np.zeros((0, 4, 3)), np.zeros((0, 3), np.uint8), np.array([], str)
    return np.vstack(corners), np.vstack(colours), np.array(names)


def _close_box(box, grid, v, occ, free, wall_idx, pts, cols, solid_share, wall_gap):
    """Squares (corners, colours) on the unseen faces of one box."""
    from room_recon.plane_fill import DEFAULT_COLOUR

    (i0, j0), (i1, j1), top = box
    sq, owner = [], []

    # Top: columns of the box with nothing measured at the top's height.
    I, J = np.meshgrid(np.arange(i0, i1 + 1), np.arange(j0, j1 + 1), indexing="ij")
    I, J = I.ravel(), J.ravel()
    near_top = occ[I, J, max(top - 1, 0):top + 2].any(axis=1)
    if near_top.mean() >= 0.5:  # most of the top was seen: the rest is the same top
        gap = ~near_top & ~free[I, J, top] & ~free[I, J, min(top + 1, occ.shape[2] - 1)]
        z = grid.lo[2] + (top + 0.5) * v  # the middle of the top's cells, where its points lie
        for i, j in zip(I[gap], J[gap]):
            x, y = grid.lo[0] + i * v, grid.lo[1] + j * v
            sq.append([[x, y, z], [x + v, y, z], [x + v, y + v, z], [x, y + v, z]])
            owner.append("top")

    # Sides: x0, x1, y0, y1 faces of the box, from the floor up to the top.
    faces = []
    for name, axis, high in SIDES:
        k = (i1 if high else i0) if axis == 0 else (j1 if high else j0)
        if name in wall_idx and abs(wall_idx[name] - k) <= wall_gap:
            continue  # against the wall: never seen, not needed
        other = (j0, j1) if axis == 0 else (i0, i1)
        S, Z = np.meshgrid(np.arange(other[0], other[1] + 1), np.arange(1, top + 1), indexing="ij")
        S, Z = S.ravel(), Z.ravel()
        inward = -1 if high else 1
        seen = np.zeros(len(S), bool)
        for d in (0, inward):  # the side layer or one cell in
            kk = np.clip(k + d, 0, occ.shape[axis] - 1)
            idx = (np.full(len(S), kk), S, Z) if axis == 0 else (S, np.full(len(S), kk), Z)
            seen |= occ[idx]
        idx = (np.full(len(S), k), S, Z) if axis == 0 else (S, np.full(len(S), k), Z)
        looked_through = free[idx]
        faces.append((name, axis, high, k, S, Z, seen, looked_through))
    side_cells = sum(len(f[4]) for f in faces)
    side_seen = sum(int(f[6].sum()) for f in faces)
    side_free = sum(int(f[7].sum()) for f in faces)
    if side_cells and side_seen >= solid_share * side_cells and side_free <= 0.1 * side_cells:
        for name, axis, high, k, S, Z, seen, looked_through in faces:
            gap = ~seen & ~looked_through
            pos = grid.lo[axis] + (k + 0.5) * v
            other = 1 - axis
            for s, zz in zip(S[gap], Z[gap]):
                s0 = grid.lo[other] + s * v
                z0 = max(grid.lo[2] + (zz - 0.5) * v, 0.0) if zz > 1 else 0.0  # up to the top, down to the floor
                z1 = grid.lo[2] + (zz + 0.5) * v
                c = np.zeros((4, 3))
                c[:, axis] = pos
                c[:, other] = [s0, s0 + v, s0 + v, s0]
                c[:, 2] = [z0, z0, z1, z1]
                sq.append(c)
                owner.append(name)
    if not sq:
        return np.zeros((0, 4, 3)), np.zeros((0, 3), np.uint8)

    # Colours: per face, the median of the measured points on that face of the box.
    lo_xyz = grid.lo + (np.array([i0, j0, 0]) + 0.5) * v
    hi_xyz = grid.lo + (np.array([i1, j1, top]) + 0.5) * v
    inside = np.all((pts > lo_xyz - 1.5 * v) & (pts < hi_xyz + 1.5 * v), axis=1)
    P, Cp = pts[inside], cols[inside]
    piece_col = np.median(Cp, axis=0) if len(Cp) else DEFAULT_COLOUR.astype(float)
    face_col = {}
    for face in set(owner):
        if face == "top":
            on = np.abs(P[:, 2] - hi_xyz[2]) < 1.5 * v
        else:
            axis = 0 if face[0] == "x" else 1
            pos = hi_xyz[axis] if face[1] == "1" else lo_xyz[axis]
            on = np.abs(P[:, axis] - pos) < 1.5 * v
        face_col[face] = np.median(Cp[on], axis=0) if on.sum() >= 10 else piece_col
    return np.array(sq, float), np.array([face_col[f] for f in owner]).round().astype(np.uint8)
