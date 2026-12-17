"""Generate and independently check placements against observed room geometry."""
from itertools import product
from pathlib import Path

import numpy as np
from plyfile import PlyData, PlyElement
from scipy.spatial import ConvexHull, cKDTree
from scipy.spatial.transform import Rotation
from shapely import contains_xy
from shapely.affinity import rotate, translate
from shapely.geometry import LineString, MultiPoint, Point, Polygon

from Integrate.grounding import read, save

MAX_EDGE_DISTANCE = .50
MIN_CLEARANCE = .015
CLEARANCE_SEEN = .05  # farther obstacles count as this far: measuring them exactly is slow
SURFACE_RADIUS = .065
FOOT_HEIGHT = .05
FAR_EDGE_DISTANCE = .60  # still beside, when nothing nearer is free
WALL_GAPS = (.02, .04, .07, .10, .14, .18, .25, .33, .41, .48)  # tried between a back and its wall
AGAINST_WALL = .20  # a back at most this far from the wall stands against it
DOOR_DEPTH = .80  # kept free in front of a door when possible
TRIES = 600  # spots checked in full before a place counts as taken
TALL = 1.2  # furniture this high belongs against a wall wherever it goes
# The side of an asset that goes to the wall, in its own frame. One not listed here has its long sides.
BACKS = read(Path(__file__).with_name('asset_backs.json'))
SIDES = {'+x': 0., '+y': 90., '-x': 180., '-y': 270.}


def vertices(path):
    raw = PlyData.read(path)['vertex'].data
    xyz = np.column_stack([raw[k] for k in 'xyz']).astype(float)
    rgb = np.column_stack([raw[k] for k in ('red','green','blue')])
    if not len(xyz) or not np.isfinite(xyz).all():
        raise ValueError(f'Empty or malformed RGB point cloud: {path}')
    return xyz, rgb, raw


def write_cloud(path, xyz, rgb):
    arr = np.empty(len(xyz), dtype=[(k,'<f4') for k in 'xyz'] + [(k,'u1') for k in ('red','green','blue')])
    for i, key in enumerate(('x','y','z','red','green','blue')):
        arr[key] = xyz[:, i] if i < 3 else rgb[:, i-3]
    PlyData([PlyElement.describe(arr, 'vertex')]).write(path)


def footprint(obj):
    half = np.asarray(obj['size'][:2]) / 2
    corners = np.array([[-1,-1], [1,-1], [1,1], [-1,1]]) * half
    raw = rotate(Polygon(corners), obj['rotation'][2], origin=(0,0))
    return translate(raw, *obj['center'][:2])


def outline(points):
    xy = points[:, :2]
    return Polygon(xy[ConvexHull(xy).vertices])


def position(points, pose):
    return Rotation.from_euler('xyz', pose['rotation'], degrees=True).apply(points) + pose['center']


def pack(values):
    return {'center': list(map(float, values[:3])), 'rotation': list(map(float, values[3:]))}


def standing_on(z):
    """The points an asset stands on: its lowest tenth, or just its feet when that reaches
    higher (a bed or table on legs, whose underside hangs well above the floor)."""
    return z <= min(np.quantile(z, .10), z.min() + FOOT_HEIGHT)


class Surface:
    def __init__(self, points):
        self.points = points
        self.tree = cKDTree(points[:, :2]) if len(points) >= 3 else None

    def heights(self, xy):
        if self.tree is None:
            return np.full(len(xy), np.nan)
        dist, idx = self.tree.query(xy, k=3)
        z = np.median(self.points[idx, 2], axis=1)
        z[dist[:, 2] > SURFACE_RADIUS] = np.nan
        return z


class Scene:
    def __init__(self, world, meta, objects, room_path):
        self.points, self.colors, raw = vertices(room_path)
        observed = raw['inferred'] == 0 if 'inferred' in raw.dtype.names else np.ones(len(raw), dtype=bool)
        self.observed = self.points[observed]
        self.room = Polygon(world['boundary'])
        self.floor_z = meta['floor_z']
        self.ceiling_z = self.floor_z + world['scene_height']
        z = self.observed[:, 2]
        self.floor = Surface(self.observed[(z >= self.floor_z-.11) & (z <= self.floor_z+.095)])
        self.foreground = self.observed[(z > self.floor_z+.095) & (z < self.ceiling_z)]
        self.objects = {i: (obj, footprint(obj)) for i, obj in objects.items() if obj['category'] != 'carpet'}
        self.doorways = [self._doorway(d) for d in meta.get('doors') or []]
        self.inserted = []
        self.mesh_hints = []

    def _doorway(self, door):
        """The floor in front of a door (and behind it, which no furniture reaches)."""
        corners = list(self.room.exterior.coords)
        at = Point(door['position_x'], door['position_y'])
        a, b = min(zip(corners, corners[1:]), key=lambda side: LineString(side).distance(at))
        along = np.subtract(b, a) / max(np.linalg.norm(np.subtract(b, a)), 1e-9) * door['width'] / 2
        return LineString([np.subtract((at.x, at.y), along), np.add((at.x, at.y), along)]).buffer(DOOR_DEPTH, cap_style='flat')

    def add(self, points, colors, mesh_hint=None):
        self.inserted.append((points, colors))
        self.mesh_hints.append(mesh_hint)

    def discard_after(self, index):
        del self.inserted[index:]
        del self.mesh_hints[index:]


class Placement:
    def __init__(self, scene, ref, relation, asset_path):
        self.scene = scene
        self.ref = ref
        self.relation = relation
        self.asset, self.colors, _ = vertices(asset_path)
        self.reference_xy = footprint(ref)
        self.boundary = scene.room.buffer(-.004)
        self.far = False  # looking farther and closer together, after the usual places were all taken
        lo, hi = ref['center'][2] - ref['size'][2]/2, ref['center'][2] + ref['size'][2]/2
        self.reference_top = hi
        z = scene.observed[:, 2]
        inside = contains_xy(self.reference_xy.buffer(.007), scene.observed[:,0], scene.observed[:,1])
        self.top = Surface(scene.observed[inside & (z >= (lo + hi)/2) & (z <= hi+.07)])
        foreground = scene.foreground
        if relation == 'on':
            # Contact with the named support is handled by surface checks.
            on_reference = contains_xy(self.reference_xy.buffer(.01), foreground[:,0], foreground[:,1])
            foreground = foreground[~(on_reference & (foreground[:,2] <= hi+.07)
                                     & (foreground[:,2] >= lo-.03))]
        cloud_parts = [foreground] + [pts for pts, _ in scene.inserted]
        foreground = np.vstack(cloud_parts)
        self.blockers = cKDTree(foreground) if len(foreground) else None
        self.solid_objects = [(i, o, p) for i, (o, p) in scene.objects.items()
                              if i != ref['id'] or relation == 'next_to']
        self.support = self.top if relation == 'on' else scene.floor
        self._options = None
        self.asset_size = np.ptp(self.asset, axis=0).tolist()
        self.floor_sample = self.asset[::8]
        width, depth = self.asset_size[:2]
        back = BACKS.get(Path(asset_path).stem)
        self.backs = ([SIDES[back]] if back else [90., 270.] if width > 1.3 * depth else
                      [0., 180.] if depth > 1.3 * width else list(SIDES.values()))
        self.to_wall = ref['category'] == 'wall' and relation == 'next_to'
        self.wants_wall = self.to_wall or (relation == 'next_to' and self.asset_size[2] >= TALL)
        self.added_boxes = [(outline(p), float(p[:,2].min()), float(p[:,2].max()))
                            for p, _ in scene.inserted]

    def fits(self, poly, zlo, zhi):
        if not self.boundary.covers(poly) or zhi > self.scene.ceiling_z:
            return False
        for _, obj, p in self.solid_objects:
            top = obj['center'][2] + obj['size'][2]/2
            bottom = obj['center'][2] - obj['size'][2]/2
            if zhi > bottom+.02 and zlo < top-.02 and poly.intersection(p).area > .0004:
                return False
        return all(zhi <= bottom + .02 or zlo >= top - .02 or poly.intersection(p).area <= .0004
                   for p, bottom, top in self.added_boxes)

    def measure(self, posed):
        z = posed[:,2]
        surface = self.support.heights(posed[:, :2])
        gap = z - surface
        low = standing_on(z)
        low_gap = gap[low]
        known = np.isfinite(low_gap)
        hull = outline(posed)
        x0, y0, x1, y1 = hull.bounds
        cells = np.array(np.meshgrid(np.arange(x0, x1, .04), np.arange(y0, y1, .04))).reshape(2, -1).T
        cells = cells[contains_xy(hull, cells[:, 0], cells[:, 1])]
        # Something under the furniture on every side of its middle, or it would tip over.
        touching = cells[z.min() - np.nan_to_num(self.support.heights(cells), nan=-9.) <= .05]
        return {
            'balanced': bool(len(touching) >= 3 and MultiPoint(touching).convex_hull.buffer(.02).covers(hull.centroid)),
            'surface_coverage': float(known.mean()),
            'contact_ratio': float(((low_gap >= -.015) & (low_gap <= .05)).mean()),
            'max_penetration_m': float(max(0.0, -float(np.nanmin(gap)))) if np.isfinite(gap).any() else None,
            'median_bottom_gap_m': float(np.nanmedian(low_gap)) if known.any() else None,
        }

    def validate(self, pose, quick=False):
        points = position(self.floor_sample if quick else self.asset, pose)
        poly = outline(points)
        lo, hi = float(points[:,2].min()), float(points[:,2].max())
        edge = float(poly.distance(self.reference_xy))
        inside_ratio = float(poly.intersection(self.reference_xy).area / poly.area)
        fit = self.fits(poly, lo, hi)
        upright = bool(max(map(abs, pose['rotation'][:2])) <= 8)
        clearance = (float(min(CLEARANCE_SEEN, self.blockers.query(
            points, distance_upper_bound=CLEARANCE_SEEN, workers=-1)[0].min())) if self.blockers is not None else None)
        contact = self.measure(points)
        supported = (contact['surface_coverage'] >= .90 and contact['contact_ratio'] >= .30 and contact['balanced']
                     and contact['max_penetration_m'] is not None and contact['max_penetration_m'] <= .02)
        overhead_gap = None
        if self.relation == 'next_to':
            related = .02 <= edge <= self.reach and inside_ratio < .001
        elif self.relation == 'on':
            related = inside_ratio >= (.75 if self.far else .985)
        else:
            top = self.top.heights(points[:, :2])
            known = np.isfinite(top) & contains_xy(self.reference_xy, points[:,0], points[:,1])
            if known.sum() >= len(points) * .45:
                overhead_gap = float(np.quantile(top[known], .10) - hi)
            related = inside_ratio >= .55 and overhead_gap is not None and overhead_gap >= .04
        return {'pass': bool(fit and upright and supported and related and clearance is not None
                             and clearance >= MIN_CLEARANCE),
                'inside_room_and_clear_of_other_boxes': fit, 'upright': upright,
                'relation_pass': bool(related), 'reference_edge_distance_m': edge,
                'reference_footprint_fraction': inside_ratio, 'support_pass': bool(supported),
                'observed_obstacle_clearance_m': clearance, 'overhead_gap_m': overhead_gap, **contact}

    @property
    def reach(self):
        return FAR_EDGE_DISTANCE if self.far else MAX_EDGE_DISTANCE

    def options(self, far=None):
        """Search the measured neighborhood from scratch, with no recorded pose inputs. `far` looks
        again with smaller steps, more angles and a little farther away; what collides stays the same."""
        if far is not None and far != self.far:
            self.far, self._options = far, None
        if self._options is None:
            self._options = self._search()
        return self._options

    def best(self):
        """(blocks a door, how its back stands) of the best spot, lower is better: 0 against a wall
        or needn't be, 1 facing one, 2 farther off, 3 its front to the wall. None without a free spot."""
        found = self.options()[0]
        return tuple(found[0]['kind']) if found else None

    def _room_behind(self, poly, yaw):
        """How far it is from the back to the wall it faces, and from the front to the opposite one."""
        x, y = poly.centroid.coords[0]
        outline_xy, edge = np.asarray(poly.exterior.coords), self.scene.room.exterior

        def space(angle):
            d = np.array([np.cos(angle), np.sin(angle)])
            own = float(((outline_xy - [x, y]) @ d).max())
            return Point(x, y).distance(LineString([(x, y), (x + 99 * d[0], y + 99 * d[1])]).intersection(edge)) - own

        # With two possible backs, the one nearer to a wall is the back.
        return min((space(np.radians(yaw + b)), space(np.radians(yaw + b + 180))) for b in self.backs)

    def _wall_spots(self):
        """(x, y, yaw, kind) with the back to a wall: the one asked for, or any wall near the reference."""
        corners = np.asarray(self.scene.room.exterior.coords)
        turn = 1 if self.scene.room.exterior.is_ccw else -1
        for a, b in zip(corners[:-1], corners[1:]):
            length = float(np.linalg.norm(b - a))
            if length < .3:
                continue
            along = (b - a) / length
            out = np.array([along[1], -along[0]]) * turn
            if self.to_wall and Point((a + b) / 2).distance(Point(self.ref['center'][:2])) > .05:
                continue
            for back in self.backs:
                yaw = float((np.degrees(np.arctan2(out[1], out[0])) - back) % 360)
                points = Rotation.from_euler('z', yaw, degrees=True).apply(self.floor_sample)[:, :2]
                deep, side = float((points @ out).max()), points @ along
                for t in np.arange(-side.min(), length - side.max(), .06):
                    for gap in WALL_GAPS:
                        yield (*(a + along * t - out * (deep + gap)), yaw, 0 if gap <= AGAINST_WALL else 1)

    def _search(self):
        minx, miny, maxx, maxy = self.reference_xy.bounds
        # The grid holds the asset's center, which stands half its size away from the edge.
        pad = self.reach + max(.10, max(self.asset_size[:2]) / 2) if self.relation == 'next_to' else 0
        step = .045 if self.far else .085
        yaws = np.arange(0., 360., 45. if self.far else 90.)
        spots = [(x, y, yaw, 2 if self.wants_wall else 0) for x, y in product(np.arange(minx-pad, maxx+pad+.01, step),
                                                        np.arange(miny-pad, maxy+pad+.01, step)) for yaw in yaws]
        if self.wants_wall:
            spots += self._wall_spots()
        candidates = []
        samples = {}
        for yaw in {spot[2] for spot in spots}:
            rot = Rotation.from_euler('z', yaw, degrees=True).apply(self.floor_sample)
            samples[yaw] = (rot, outline(rot), rot[standing_on(rot[:,2])])
        for x, y, yaw, back in spots:
            rot, hull, sole = samples[yaw]
            poly = translate(hull, x, y)
            if not self.boundary.covers(poly):
                continue
            edge = poly.distance(self.reference_xy)
            if self.relation == 'next_to' and not .025 <= edge <= self.reach:
                continue
            if self.relation == 'on' and not (poly.intersection(self.reference_xy).area >= .75 * poly.area
                                              if self.far else self.reference_xy.buffer(.003).covers(poly)):
                continue
            if self.relation == 'under' and poly.intersection(self.reference_xy).area / poly.area < .55:
                continue
            dz = self.support.heights(sole[:, :2] + [x, y]) - sole[:,2]
            known = np.isfinite(dz)
            if known.mean() < .90:
                continue
            z = float(max(np.quantile(dz[known], .65), np.max(dz[known])-.015))
            if not self.fits(poly, float(rot[:,2].min()+z), float(rot[:,2].max()+z)):
                continue
            gap = z - dz
            ratio = ((gap >= -.015) & (gap <= .05)).mean()
            if ratio < .30:
                continue
            behind = 0
            if back == 2:
                behind, front = self._room_behind(poly, yaw)
                back += behind > front  # its front to the wall is worst
            kind = (any(poly.intersection(d).area > .01 for d in self.scene.doorways), back)
            rank = (kind, round(behind / .25), 1-float(ratio), abs(edge-.18) if self.relation == 'next_to' else
                    float(np.linalg.norm([x-self.ref['center'][0], y-self.ref['center'][1]])))
            candidates.append((rank, pack([x, y, z, 0, 0, yaw]), kind))
        candidates.sort(key=lambda pair: pair[0])
        options = []
        tries = 0
        for _, pose, kind in candidates:
            if options and list(kind) != options[0]['kind']:
                break  # only the better kind is offered
            if any(np.linalg.norm(np.asarray(pose['center'])-o['pose']['center']) < .055 for o in options):
                continue
            if self.validate(pose, quick=True)['pass']:
                verified = self.validate(pose)
                if verified['pass']:
                    options.append({'pose': pose, 'validation': verified, 'kind': list(kind)})
            tries += 1
            if len(options) == 4 or tries >= TRIES * (1 + len(options)):
                break
        return options, len(candidates)

    def describe(self):
        return {'room_boundary_xy_m': list(self.scene.room.exterior.coords)[:-1],
                'floor_z_m': self.scene.floor_z, 'reference': self.ref,
                'asset_size_xyz_m': self.asset_size, 'relation': self.relation,
                'max_beside_edge_distance_m': self.reach,
                'min_obstacle_clearance_m': MIN_CLEARANCE,
                'minimum_contact_ratio': .30, 'minimum_surface_coverage': .90,
                'support_surface_z_m_range': [float(np.quantile(self.support.points[:,2], p))
                                              for p in (.10, .50, .90)] if self.support.tree is not None else []}


def concise(data):
    if isinstance(data, dict):
        return {k: concise(v) for k, v in data.items()}
    if isinstance(data, (list, tuple)):
        return [concise(v) for v in data]
    if isinstance(data, float):
        return round(data, 4)
    return data


def plan(llm, parse_pose, instruction, item, obj, logs, out, free=True):
    """With `free` the model first proposes poses of its own, twice; then it picks a verified one."""
    import json
    core = ('Predict a single canonical asset placement for this room in scan-world XYZ metres, Z up. '
            'Positions are the center, not the bottom. Rotation degrees are XYZ roll, pitch, yaw. '
            'Return a flat JSON list [x,y,z,roll,pitch,yaw]. Do not repeat the reference center. '
            + '\nOriginal command: ' + instruction + '\nAction: ' + json.dumps(item)
            + '\nMeasured scene: ' + json.dumps(concise(obj.describe()), ensure_ascii=False))
    previous = None
    for attempt in (1, 2) if free else ():
        prompt = core if previous is None else (core + '\nActual validation of previous response: '
                                                + json.dumps(concise(previous)) + '\nAdjust the failed pose.')
        generation = llm.generate(prompt)
        pose = parse_pose(generation['output_text'])
        checked = obj.validate(pose) if pose else None
        previous = {'pose': pose, 'validation': checked} if pose else {'error': 'Expected flat finite 6D JSON pose'}
        logs.append({'stage': 'placement', 'asset': item['asset'], 'attempt': attempt, 'mode': 'free', **generation, **previous})
        save(out / 'inferences.json', logs)
        if checked and checked['pass']:
            return {'pose': pose, 'validation': checked, 'mode': 'free_pose'}
    candidates, screened = obj.options()
    if not candidates:
        return None
    menu = {i+1: concise({k: c[k] for k in ('pose', 'validation')}) for i, c in enumerate(candidates)}
    prompt = ('Select one verified geometry candidate for the original command. Return only the option number. '
              'Prefer safe clearance, physical contact, and the requested relation. '
              + '\nCommand: ' + instruction + '\nPrevious verifier feedback: ' + json.dumps(concise(previous))
              + '\nAvailable options: ' + json.dumps(menu))
    generation = llm.generate(prompt, choices=range(1, len(candidates)+1))
    choice = generation['choice']
    result = candidates[choice-1] if type(choice) is int and 1 <= choice <= len(candidates) else None
    entry = {'stage': 'placement', 'asset': item['asset'], 'attempt': 3, 'mode': 'geometry_candidates',
             'screened_positions': screened, 'candidates': candidates, **generation}
    if result:
        checked = obj.validate(result['pose'])
        if checked['pass']:
            entry.update(pose=result['pose'], validation=checked, kind=result['kind'])
    logs.append(entry)
    save(out / 'inferences.json', logs)
    if 'pose' in entry:
        return {'pose': entry['pose'], 'validation': entry['validation'], 'mode': 'llm_selected_geometry_candidate',
                'blocks_door': entry['kind'][0], 'back_to_wall': entry['kind'][1] == 0 if obj.wants_wall else None}
    return None
