"""The judge. Written apart from module_c's own checker and using none of its code or thresholds:
it fills the furniture into 3 cm voxels and looks for scanned points inside, and it tests balance
(centre over what is touched) rather than counting contact points."""
from pathlib import Path

import numpy as np
from plyfile import PlyData
from scipy import ndimage
from scipy.spatial import ConvexHull, cKDTree
from shapely import contains_xy
from shapely.geometry import LineString, MultiPoint, Polygon
from shapely.affinity import rotate, translate

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "module_c/service/data"
VOXEL = .03
DEEP_VOXELS = 5      # scanned voxels more than 3 cm inside the furniture that make a collision
TOUCH = .05          # a surface this close below the furniture holds it
NEAR = .60           # "beside": at most this far from edge to edge
SOLID = {"bed", "nightstand", "bookcase"}  # scanned from outside only, so their inside has no points


def cloud(path):
    v = PlyData.read(path)["vertex"].data
    xyz = np.column_stack([v[k] for k in "xyz"]).astype(float)
    return xyz[v["inferred"] == 0] if "inferred" in v.dtype.names else xyz


def asset(name):
    return cloud(next(p for p in (DATA / "canonical" / f"{name}.ply", DATA / "furniture" / f"{name}.ply") if p.exists()))


def box(o):
    w, d = o["size"][0] / 2, o["size"][1] / 2
    return translate(rotate(Polygon([(-w, -d), (w, -d), (w, d), (-w, d)]), o["rotation"][2], origin=(0, 0)), *o["center"][:2])


class Judge:
    def __init__(self, layout):
        """layout: {'objects', 'walls': corners, 'windows': [(a, b)]} in scan metres."""
        self.points = cloud(ROOT / "scene/room_filled/room_filled.ply")
        self.objects = layout["objects"]
        self.room = Polygon(layout["walls"])
        self.windows = [LineString(w) for w in layout["windows"]]
        low = self.points[np.abs(self.points[:, 2]) < .06]
        self.floor_z = float(np.median(low[:, 2]))
        self.floor = cKDTree(low[:, :2]), low[:, 2]
        self.above = self.points[self.points[:, 2] > self.floor_z + .10]  # carpets and noise are floor
        self.assets = {}
        self.tops = {o["id"]: self.measure_top(o) for o in self.objects}

    def local_floor(self, xy):
        tree, z = self.floor
        d, i = tree.query(xy, k=9)
        h = np.median(z[i], axis=1)
        return np.where(d[:, -1] < .15, h, self.floor_z)

    def grid(self, name, yaw):
        """The furniture filled in: (voxels eroded by one sideways, origin, its points), bottom at 0."""
        key = name, round(yaw, 1)
        if key not in self.assets:
            p = asset(name)
            p = p - (p.min(0) + p.max(0)) / 2
            t = np.radians(yaw)
            p = np.column_stack([p[:, 0] * np.cos(t) - p[:, 1] * np.sin(t), p[:, 0] * np.sin(t) + p[:, 1] * np.cos(t), p[:, 2] - p[:, 2].min()])
            lo = p.min(0) - 2 * VOXEL
            ijk = ((p - lo) / VOXEL).astype(int)
            v = np.zeros(ijk.max(0) + 3, bool)
            v[tuple(ijk.T)] = True
            for k in range(v.shape[2]):
                s = ndimage.binary_fill_holes(ndimage.binary_closing(v[:, :, k]) | v[:, :, k])
                v[:, :, k] = ndimage.binary_erosion(s)
            self.assets[key] = v, lo, p
        return self.assets[key]

    def judge(self, name, pose, quick=False):
        """pose: x, y of the centre, bottom height z, yaw (degrees)."""
        x, y, z, yaw = (float(v) for v in pose)
        v, lo, pts = self.grid(name, yaw)
        at = np.array([x, y, z])
        hull = Polygon((pts[:, :2] + at[:2])[ConvexHull(pts[:, :2]).vertices])
        height = float(pts[:, 2].max())

        # 1. Collision: scanned points well inside it, inside a solid piece, or through a wall.
        ijk = np.floor((self.above - at - lo) / VOXEL).astype(int)
        ok = np.all((ijk >= 0) & (ijk < v.shape), axis=1) & (self.above[:, 2] > z + .06)
        ijk = ijk[ok]
        ijk = ijk[v[tuple(ijk.T)]]
        hit = len(np.unique(ijk, axis=0))
        inside = False
        for o in self.objects:
            if o["category"] in SOLID:
                top = self.top(o)
                inside |= z < top - .10 and hull.intersection(box(o)).area > .15 * min(hull.area, box(o).area)
        wall = not self.room.buffer(.05).covers(hull)
        collision = bool(hit >= DEEP_VOXELS or inside or wall)

        if quick and collision:
            return None

        # 2. Support: floating, or sunk into the floor.
        n = np.arange(-1.6, 1.6, .05)
        cells = np.array(np.meshgrid(x + n, y + n)).reshape(2, -1).T
        cells = cells[contains_xy(hull, cells[:, 0], cells[:, 1])]
        if not len(cells):
            cells = np.array([[x, y]])
        floor = self.local_floor(cells)
        held = floor.copy()
        near = self.above[(self.above[:, 2] <= z + TOUCH) & (np.abs(self.above[:, :2] - [x, y]).max(1) < 2)]
        if len(near):
            for i, idx in enumerate(cKDTree(near[:, :2]).query_ball_point(cells, .035)):
                if idx:
                    held[i] = max(held[i], near[idx, 2].max())
        touching = cells[z - held <= TOUCH]
        balanced = len(touching) >= 3 and MultiPoint(touching).convex_hull.buffer(.02).covers(hull.centroid)
        sunk = bool(np.median(floor) - z > TOUCH)
        return {"collision": collision, "hit_voxels": hit, "in_solid": bool(inside), "through_wall": bool(wall),
                "floating": not balanced and not sunk, "sunk": sunk, "hull": hull, "z": z, "height": height}

    def top(self, o):
        return self.tops[o["id"]]

    def measure_top(self, o):
        b = box(o)
        near = self.points[np.abs(self.points[:, :2] - o["center"][:2]).max(1) < 1.6]
        near = near[contains_xy(b, near[:, 0], near[:, 1])]
        near = near[near[:, 2] < o["center"][2] + o["size"][2] / 2 + .05]
        cell = np.floor(near[:, :2] / .05).astype(int)
        _, inv = np.unique(cell, axis=0, return_inverse=True)
        return float(np.median([near[inv.ravel() == i, 2].max() for i in range(inv.max() + 1)]))

    def related(self, seen, relation, references):
        """Whether the furniture is beside, on or under one of the references."""
        hull, z = seen["hull"], seen["z"]
        shapes = []
        for r in references:
            if r == "wall":
                shapes.append((self.room.exterior, None))
            elif r == "window":
                shapes += [(w, None) for w in self.windows]
            else:
                shapes += [(box(o), o) for o in self.objects if o["category"] == r]
        for shape, o in shapes:
            if relation == "next_to":
                if hull.distance(shape) <= NEAR and (o is None or hull.intersection(shape).area < .25 * hull.area):
                    return True
            elif shape.buffer(.02).covers(hull.centroid):
                if relation == "on" and abs(z - self.top(o)) <= .25:
                    return True
                if relation == "under" and z + seen["height"] <= self.top(o) + .03:
                    return True
        return False

    def score(self, item, answer):
        """item: an EXAM row; answer: {'asset', 'pose'} or None when nothing was placed."""
        if not answer:
            return {"placed": False}
        seen = self.judge(answer["asset"], answer["pose"])
        right = answer["asset"] in item[1]
        related = self.related(seen, item[2], item[3])
        bad_support = seen["floating"] or seen["sunk"]
        out = {k: v for k, v in seen.items() if k != "hull"}
        return {"placed": True, "right_item": right, "right_place": related, "understood": right and related,
                "bad_support": bad_support, "usable": right and related and not bad_support and not seen["collision"], **out}
