"""Generate and independently check placements against observed room geometry."""
from itertools import product

import numpy as np
from plyfile import PlyData, PlyElement
from scipy.spatial import ConvexHull, cKDTree
from scipy.spatial.transform import Rotation
from shapely import contains_xy
from shapely.affinity import rotate, translate
from shapely.geometry import Polygon

from Integrate.grounding import save

MAX_EDGE_DISTANCE = .50
MIN_CLEARANCE = .015
SURFACE_RADIUS = .065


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
        self.inserted = []
        self.mesh_hints = []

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
        self.asset_size = np.ptp(self.asset, axis=0).tolist()
        self.floor_sample = self.asset[::8]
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
        low = z <= np.quantile(z, .10)
        low_gap = gap[low]
        known = np.isfinite(low_gap)
        return {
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
        clearance = float(self.blockers.query(points)[0].min()) if self.blockers is not None else None
        contact = self.measure(points)
        supported = (contact['surface_coverage'] >= .90 and contact['contact_ratio'] >= .30
                     and contact['max_penetration_m'] is not None and contact['max_penetration_m'] <= .02)
        overhead_gap = None
        if self.relation == 'next_to':
            related = .02 <= edge <= MAX_EDGE_DISTANCE and inside_ratio < .001
        elif self.relation == 'on':
            related = inside_ratio >= .985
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

    def options(self):
        """Search the measured neighborhood from scratch, with no recorded pose inputs."""
        minx, miny, maxx, maxy = self.reference_xy.bounds
        pad = MAX_EDGE_DISTANCE + .10 if self.relation == 'next_to' else 0
        grid = product(np.arange(minx-pad, maxx+pad+.01, .085),
                       np.arange(miny-pad, maxy+pad+.01, .085))
        candidates = []
        samples = {}
        for yaw in (0., 90., 180., 270.):
            rot = Rotation.from_euler('z', yaw, degrees=True).apply(self.floor_sample)
            samples[yaw] = (rot, outline(rot), rot[rot[:,2] <= np.quantile(rot[:,2], .10)])
        for x, y in grid:
            for yaw, (rot, hull, sole) in samples.items():
                poly = translate(hull, x, y)
                if not self.boundary.covers(poly):
                    continue
                edge = poly.distance(self.reference_xy)
                if self.relation == 'next_to' and not .025 <= edge <= MAX_EDGE_DISTANCE:
                    continue
                if self.relation == 'on' and not self.reference_xy.buffer(.003).covers(poly):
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
                rank = (1-float(ratio), abs(edge-.18) if self.relation == 'next_to' else
                        float(np.linalg.norm([x-self.ref['center'][0], y-self.ref['center'][1]])))
                candidates.append((rank, pack([x, y, z, 0, 0, yaw])))
        candidates.sort(key=lambda pair: pair[0])
        options = []
        for _, pose in candidates:
            if any(np.linalg.norm(np.asarray(pose['center'])-o['pose']['center']) < .055 for o in options):
                continue
            if self.validate(pose, quick=True)['pass']:
                verified = self.validate(pose)
                if verified['pass']:
                    options.append({'pose': pose, 'validation': verified})
            if len(options) == 4:
                break
        return options, len(candidates)

    def describe(self):
        return {'room_boundary_xy_m': list(self.scene.room.exterior.coords)[:-1],
                'floor_z_m': self.scene.floor_z, 'reference': self.ref,
                'asset_size_xyz_m': self.asset_size, 'relation': self.relation,
                'max_beside_edge_distance_m': MAX_EDGE_DISTANCE,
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


def plan(llm, parse_pose, instruction, item, obj, logs, out):
    import json
    core = ('Predict a single canonical asset placement for this room in scan-world XYZ metres, Z up. '
            'Positions are the center, not the bottom. Rotation degrees are XYZ roll, pitch, yaw. '
            'Return a flat JSON list [x,y,z,roll,pitch,yaw]. Do not repeat the reference center. '
            + '\nOriginal command: ' + instruction + '\nAction: ' + json.dumps(item)
            + '\nMeasured scene: ' + json.dumps(concise(obj.describe()), ensure_ascii=False))
    previous = None
    for attempt in (1, 2):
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
    menu = {i+1: concise(c) for i, c in enumerate(candidates)}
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
            entry.update(pose=result['pose'], validation=checked)
    logs.append(entry)
    save(out / 'inferences.json', logs)
    if 'pose' in entry:
        return {'pose': entry['pose'], 'validation': entry['validation'], 'mode': 'llm_selected_geometry_candidate'}
    return None
