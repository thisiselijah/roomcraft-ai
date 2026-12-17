"""Complete the room's walls along its outline, from the floor up to one height ("doll's house").

Walls are vertical planes standing on the floor. The camera, held at about 1.4 m and looking
down, films each stretch of wall to a different height and misses the foot of the wall behind
a bed or cabinet. The wall is inferred from the part that was seen: no model, only the shape.

How it works, on the voxel grid of the hole analysis (fill_holes.analyse, ~7 cm cells):
  - the room's outline: the cells just outside its footprint (where the cameras could reach
    without crossing a wall). The room need not be a rectangle; each stretch of outline facing
    the room along x or y is a wall candidate (clean_walls turned the walls onto x / y);
  - a stretch is a wall where something was measured on it above furniture height (1 m), and
    between such columns across gaps up to 1.2 m (behind a wardrobe); stretches where the seen
    floor just ends are not walls, nor those under ~20 cm (the side of a doorway);
  - each stretch's plane: the median of the points measured on it (the found box wall when
    that is within one cell);
  - the wall is closed from the floor up to the room's wall height (the 75th percentile of
    where the walls' measured tops end), where nothing was measured on the plane and no camera
    looked through (an open door, a window seen through);
  - colour: as plane_fill, the nearest points measured on that stretch, fading to its typical colour.

Squares are returned like plane_fill.patches (corners, colours, names "wall x0" ... named by
the side of the room the wall stands on, as fill_holes.SIDES).
"""
import numpy as np
from scipy import ndimage

from room_recon.fill_holes import SIDES

FURNITURE_TOP_M = 1.0  # beds, desks, cabinets are lower; wall measured above this is wall
BRIDGE_M = 1.2  # unseen stretches of wall between seen ones up to this long are closed
TOP_PERCENTILE = 75
MIN_CELLS = 3  # shorter stretches (~20 cm) are the side of a doorway or a jog of the outline, not a wall
SEEN_CELLS = 2  # surface this many cells in front of or behind a wall's plane counts as that wall


def _runs(mask):
    """(start, stop) of the True runs in a 1D bool array."""
    d = np.diff(np.r_[0, mask.astype(np.int8), 0])
    return list(zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)))


def _bridge(evidence, gap):
    """evidence (1D bool) with False runs shorter than gap between two True cells set True."""
    out = evidence.copy()
    idx = np.flatnonzero(evidence)
    for a, b in zip(idx[:-1], idx[1:]):
        if 1 < b - a <= gap + 1:
            out[a:b] = True
    return out


def patches(clean, analysis, surface=None):
    """Squares completing the walls: corners (n, 4, 3), colours (n, 3), names (n,).

    surface ((n, 3) points, optional): the surface shown to the user (fused/room_fused.ply). A
    wall cell counts as measured only where that surface has points: VGGT's scattered points
    there, which fuse left as a hole, would leave the hole open in what is shown."""
    from room_recon.plane_fill import DEFAULT_COLOUR, _plane_colours

    grid, v = analysis["grid"], analysis["voxel"]
    empty = np.zeros((0, 4, 3)), np.zeros((0, 3), np.uint8), np.array([], str)
    if "footprint" not in analysis or not analysis["footprint"].any():
        return empty
    per_m = analysis["cam_h"] / 1.4  # model units per metre (phone held at about 1.4 m)
    # One cell of margin around the grid, so a wall on the grid's edge still has outline cells.
    occ = np.pad(analysis["occupied"], ((1, 1), (1, 1), (0, 0)))
    free = np.pad(analysis["free"], ((1, 1), (1, 1), (0, 0)))
    fp = np.pad(analysis["footprint"], 1)
    lo = grid.lo - np.array([v, v, 0.0])
    nz = occ.shape[2]
    ring = ndimage.binary_dilation(fp, structure=ndimage.generate_binary_structure(2, 1)) & ~fp
    k_furn = min(int(np.ceil(FURNITURE_TOP_M * per_m / v)), max(nz // 2, 1))
    high_occ = occ[:, :, k_furn:].any(axis=2)
    # Wall measured on the outline cell or one cell further out (the plane can lie on their border).
    evidence2d = high_occ.copy()
    for d in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        evidence2d |= np.roll(high_occ, d, axis=(0, 1)) & ring
    evidence2d &= ring
    if not evidence2d.any():
        return empty
    tops = np.array([np.flatnonzero(c).max() for c in occ[evidence2d] if c.any()])
    top = int(min(np.percentile(tops, TOP_PERCENTILE), nz - 1)) if len(tops) else nz - 1
    gap = int(round(BRIDGE_M * per_m / v))

    # Only points near the outline matter (millions of points otherwise, per stretch).
    near_ring = ndimage.binary_dilation(ring, structure=np.ones((3, 3), bool))

    def by_ring(p):
        ij = np.floor((p[:, :2] - lo[:2]) / v).astype(int)
        inb = np.all((ij >= 0) & (ij < np.array(fp.shape)), axis=1)
        keep = np.zeros(len(p), bool)
        keep[inb] = near_ring[ij[inb, 0], ij[inb, 1]]
        return keep

    pts = np.asarray(clean["world_points"])
    keep = by_ring(pts)
    pts, cols = pts[keep].astype(np.float64), clean["colors"][keep]
    surf = pts if surface is None else np.asarray(surface, np.float64)[by_ring(np.asarray(surface))]

    # Typical wall colour, for stretches with too few points of their own.
    ij = np.floor((pts[:, :2] - lo[:2]) / v).astype(int)
    on_ring = ring[ij[:, 0], ij[:, 1]] & (pts[:, 2] > v)
    wall_col = np.median(cols[on_ring], axis=0) if on_ring.sum() >= 12 else DEFAULT_COLOUR.astype(float)

    corners, colours, names = [], [], []
    for name, axis, high in SIDES:
        other = 1 - axis
        # Outline cells with the room on their inner side: for "x1" (the wall at high x) the room
        # lies at lower x.
        step = [0, 0]
        step[axis] = -1 if high else 1
        inner = np.roll(fp, tuple(-np.array(step)), axis=(0, 1))  # inner[c] = fp[c + step]
        facing = ring & inner
        stretches = []  # (line, s0, s1, plane position)
        for line in range(facing.shape[axis]):
            sel = [slice(None)] * 2
            sel[axis] = line
            f1 = facing[tuple(sel)]
            if not f1.any():
                continue
            ev1 = evidence2d[tuple(sel)] & f1
            for a, b in _runs(f1):
                ev = _bridge(ev1[a:b], gap)
                for s0, s1 in _runs(ev):
                    if s1 - s0 >= MIN_CELLS:
                        s0, s1 = a + s0, a + s1
                        stretches.append([line, s0, s1, _position(axis, other, line, s0, s1, top, lo, v, pts)])
        for line, s0, s1, pos in _one_plane(stretches, v, analysis["walls"][name]):
            c, col = _stretch(axis, other, line, s0, s1, pos, top, lo, v, free, pts, cols, surf, wall_col,
                              _plane_colours)
            if len(c):
                corners.append(c)
                colours.append(col)
                names += [f"wall {name}"] * len(c)
    if not corners:
        return empty
    return np.vstack(corners), np.vstack(colours), np.array(names)


def _position(axis, other, line, s0, s1, top, lo, v, pts):
    """The plane of a stretch of outline (cells line, s0..s1-1): the median of the points on it,
    from its upper part when there are enough (lower down, furniture stands in front)."""
    cell_lo = lo[axis] + line * v
    s_lo, s_hi = lo[other] + s0 * v, lo[other] + s1 * v
    near = (pts[:, axis] > cell_lo - 0.5 * v) & (pts[:, axis] < cell_lo + 1.5 * v) \
        & (pts[:, other] >= s_lo) & (pts[:, other] < s_hi) & (pts[:, 2] > v)
    upper = near & (pts[:, 2] > 0.5 * top * v)
    use = upper if upper.sum() >= 20 else near
    return float(np.median(pts[use, axis])) if use.sum() >= 5 else cell_lo + 0.5 * v


def _one_plane(stretches, v, box_wall, merge=1.5):
    """Stretches facing the same way whose planes lie within merge cells of each other get one
    plane (their median, by length): where the outline steps by a cell, two stretches of one wall
    got planes a few cm apart, and the step between them showed as a white slit."""
    if not stretches:
        return []
    order = sorted(range(len(stretches)), key=lambda i: stretches[i][3])
    groups, cur = [], [order[0]]
    for i in order[1:]:
        if stretches[i][3] - stretches[cur[0]][3] < merge * v:  # the whole group, not a chain
            cur.append(i)
        else:
            groups.append(cur)
            cur = [i]
    groups.append(cur)
    for g in groups:
        pos = np.array([stretches[i][3] for i in g])
        w = np.array([stretches[i][2] - stretches[i][1] for i in g], float)
        o = np.argsort(pos)
        plane = float(pos[o][np.searchsorted(np.cumsum(w[o]), 0.5 * w.sum())])
        if box_wall is not None and abs(plane - box_wall) < v:
            plane = box_wall
        for i in g:
            stretches[i][3] = plane
    return stretches


def _stretch(axis, other, line, s0, s1, pos, top, lo, v, free, pts, cols, surf, wall_col, plane_colours):
    """Squares closing one straight stretch of wall on the plane pos: outline cells line (along
    axis), s0..s1-1 (along the other axis), from the floor to layer top."""
    s_lo, s_hi = lo[other] + s0 * v, lo[other] + s1 * v

    # Surface shown on the plane, or a camera looked through the outline cell: leave it.
    S, K = np.meshgrid(np.arange(s0, s1), np.arange(0, top + 1), indexing="ij")
    S, K = S.ravel(), K.ravel()
    # Within two cells of the plane: VGGT's walls lean by a few cm over their height, and a
    # square beside the shown wall (instead of in its hole) doubles it.
    on = (np.abs(surf[:, axis] - pos) < SEEN_CELLS * v) & (surf[:, other] >= s_lo) & (surf[:, other] < s_hi)
    # Seen: at least 3 of the cell's 4 quarters hold surface. A cell the shown wall only reaches
    # into (its ragged top, the edge of a door frame) is closed too: left open, the sliver beside
    # the wall's edge showed as a white slit.
    quarters = np.zeros((2 * (s1 - s0), 2 * (top + 1)), bool)
    if on.any():
        si = np.floor((surf[on, other] - lo[other]) / (v / 2)).astype(int) - 2 * s0
        ki = np.floor((surf[on, 2] - lo[2]) / (v / 2)).astype(int)
        ok = (si >= 0) & (si < quarters.shape[0]) & (ki >= 0) & (ki < quarters.shape[1])
        quarters[si[ok], ki[ok]] = True
    seen = quarters.reshape(s1 - s0, 2, top + 1, 2).sum(axis=(1, 3)) >= 3
    idx = [None, None, K]
    idx[axis], idx[other] = np.full(len(S), line), S
    gap = ~seen[S - s0, K] & ~free[tuple(idx)]
    if not gap.any():
        return np.zeros((0, 4, 3)), np.zeros((0, 3), np.uint8)
    S, K = S[gap], K[gap]
    sa = lo[other] + S * v
    za = lo[2] + K * v
    n = len(S)

    def corner(s, z):
        p = np.zeros((n, 3))
        p[:, axis], p[:, other], p[:, 2] = pos, s, z
        return p

    c = np.stack([corner(sa, za), corner(sa + v, za), corner(sa + v, za + v), corner(sa, za + v)], 1)
    uv = np.stack([sa + v / 2, za + v / 2], 1)
    own = (np.abs(pts[:, axis] - pos) < 0.5 * v) & (pts[:, 2] > v) \
        & (pts[:, other] > s_lo - 5 * v) & (pts[:, other] < s_hi + 5 * v)
    if own.sum() >= 12:
        col = plane_colours(pts, cols, own, uv, [other, 2], v)
    else:
        col = np.repeat(np.round(wall_col).astype(np.uint8)[None], n, 0)
    return c, col
