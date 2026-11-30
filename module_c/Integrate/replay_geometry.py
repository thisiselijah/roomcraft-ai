"""Reproduce and revalidate the archived placement poses."""
import json
import time

import numpy as np
from plyfile import PlyData, PlyElement
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation
from shapely.geometry import MultiPoint, Polygon

from Integrate.portable import CASE, GALA, read
from Integrate.scan_relations import relation_metrics

from Integrate.common import use_gala

INSTRUCTION = '椅子靠進去桌子底下，並且鯊魚跟狗放在床上。依驗證器的回饋迭代修正。'
RULES = {
    'single_chair': 'Face +X (yaw 0). Tuck the seat at least 0.09 m inside the desk front, with the backrest outside by 0.025 m or more, seat under the apron by 0.035 m or more, collision clearance 0.015 m and all four feet on the floor. Keep level. Prefer a deeper, collision-free straight approach.',
    'shark': 'Place flat on the scanned mattress, dorsal fin up, in the high-Y half to leave the low-Y half for the dog. Stay inside the mattress and in good contact with no points more than 0.02 m below the measured surface.',
    'dog': 'Keep the dog upright, 0.40 m tall, on the low-Y half of the mattress, separate from the shark by at least 0.05 m in XY. Keep the whole footprint inside and in contact with no points more than 0.02 m below the measured surface.',
}


def vertices(path):
    raw = PlyData.read(path)['vertex'].data
    return raw, np.column_stack([raw[k] for k in 'xyz']).astype(float)


def pose(center, rotation):
    return {'center': list(map(float, center)), 'rotation': list(map(float, rotation))}


class Geometry:
    def __init__(self, output):
        use_gala(GALA)
        from agent.placement_validator import PlacementValidator
        from utils.pointcloud import compute_pointcloud_collision
        self.collision = compute_pointcloud_collision
        self.output = output
        self.scene = read(output / '02_converted/scene_with_manual_desk.json')
        self.meta = read(output / '02_converted/spatiallm_metadata.json')
        self.offset = np.asarray(self.meta['world_to_scene_translation'])
        self.boundary = read(output / '02_converted/scene_world.json')['boundary']
        self.room_poly = Polygon(self.boundary)
        self.reference = read(CASE / 'geometry.json')
        self.assets_config = self.reference['assets']
        existing_ids = {o['id'] for o in self.scene['existing_objects']}
        new_id = max(existing_ids | {15}) + 1
        self.requests = {name: {'category': name, 'short_desc': name, 'size': item['size'],
                                'id': new_id + i, 'instruction': RULES[name]}
                         for i, (name, item) in enumerate(self.assets_config.items())}
        self.relations = self.reference['desk_measurements']
        fixtures = self.scene['existing_objects']
        self.desk_id = next(o['id'] for o in fixtures if o['short_desc'] == self.reference['desk_world']['short_desc'])
        beds = [o for o in fixtures if o['category'] == 'bed']
        if not beds:
            raise ValueError('SpatialLM layout does not contain a bed in the room demo')
        bed_center = np.asarray(self.reference['bed_world']['center']) + self.offset
        self.bed_id = min(beds, key=lambda o: np.linalg.norm(np.asarray(o['center']) - bed_center))['id']
        self.raw_room, self.xyz = vertices(output / '01_spatiallm/room_original.ply')
        self.observed = self.raw_room['inferred'] == 0
        mask = self.observed & ((self.xyz[:, 0] > -.95) & (self.xyz[:, 0] < .43)
                                & (self.xyz[:, 1] > 1.8) & (self.xyz[:, 1] < 3.13))
        self.floor = self.xyz[mask & (self.xyz[:, 2] > -.09) & (self.xyz[:, 2] < .045)]
        self.floor_tree = cKDTree(self.floor[:, :2])
        self.path_tree = cKDTree(self.xyz[mask & (self.xyz[:, 2] > .075) & (self.xyz[:, 2] < .98)])
        self.mattress = self.xyz[self.observed & ((self.xyz >= [-2.61, -.26, .48])
                                                 & (self.xyz <= [-1.58, 1.72, .96])).all(axis=1)]
        self.mattress_tree = cKDTree(self.mattress[:, :2])
        foot_data = self.assets_config['single_chair']
        matrix = np.asarray(foot_data['source_to_canonical'])
        self.feet = np.asarray(foot_data['chair_foot_tips_source']) @ matrix[:3, :3].T + matrix[:3, 3]
        self.assets = {name: vertices(output / f'03_gala/canonical/{name}.ply') for name in self.assets_config}
        points = self.assets['single_chair'][1]
        self.seat = (points[:, 0] > -.115) & (points[:, 2] >= -.015) & (points[:, 2] <= .12)
        self.chair_sample = np.unique(np.floor(points / .008).astype(int), axis=0, return_index=True)[1]
        self.static_points = {o['id']: vertices(output / f"02_converted/object_{o['id']}.ply")[1]
                              for o in self.scene['existing_objects']}
        cache = {}

        class ScanValidator(PlacementValidator):
            def _load_world_pointcloud(self, obj):
                return cache[int(obj['id'])]

        self.official = ScanValidator(asset_pointcloud_dir=output / '03_gala/canonical')
        self.cloud_cache = cache

    def placed(self, name, placement):
        rotation = Rotation.from_euler('xyz', placement['rotation'], degrees=True)
        return rotation.apply(self.assets[name][1]) + placement['center']

    def scene_pose(self, placement):
        return pose(np.asarray(placement['center']) + self.offset, placement['rotation'])

    def outline(self, points):
        return MultiPoint(points[:, :2]).convex_hull

    def validate(self, name, placement, others):
        start = time.perf_counter()
        points = self.placed(name, placement)
        outline = self.outline(points)
        checks = relation_metrics(name, points, placement, self.xyz, self.observed, self.relations)
        checks['room_boundary_ok'] = bool(self.room_poly.buffer(.01).covers(outline))
        checks['pair'] = {}
        for other, other_pose in others.items():
            other_points = self.placed(other, other_pose)
            distance = float(outline.distance(self.outline(other_points)))
            pair = self.collision(points, [other_points], voxel_size=.02)
            checks['pair'][other] = {'projected_edge_gap_m': distance,
                                     'overlap_voxels_2cm': int(pair['overlap_voxels']),
                                     'pass': bool(distance >= .05 and pair['overlap_voxels'] == 0)}
        checks['scanned_relation_pass'] = checks.pop('pass')
        if name == 'single_chair':
            rotation = Rotation.from_euler('xyz', placement['rotation'], degrees=True)
            foot = rotation.apply(self.feet) + placement['center']
            checks['foot_gap_to_observed_floor_m'] = [
                float(tip[2] - np.median(self.floor[idx, 2])) if idx else None
                for tip, idx in zip(foot, self.floor_tree.query_ball_point(foot[:, :2], .07))]
            checks['all_four_feet_within_5cm'] = all(
                gap is not None and abs(gap) <= .05 for gap in checks['foot_gap_to_observed_floor_m'])
            checks['straight_insertion'] = {'pass': False, 'minimum_sampled_clearance_m': None}
            if checks['scanned_relation_pass'] and checks['all_four_feet_within_5cm']:
                rotated = rotation.apply(self.assets[name][1])
                rim = self.relations['desk_front_x_m']
                start_x = rim - rotated[self.seat, 0].max() - .02
                length = placement['center'][0] - start_x
                n = int(np.ceil(length / .01)) + 1
                if n >= 2:
                    gap = min(float(self.path_tree.query(rotated[self.chair_sample] + [x, *placement['center'][1:]],
                                                         distance_upper_bound=.12)[0].min())
                              for x in np.linspace(start_x, placement['center'][0], n))
                    checks['straight_insertion'] = {'pass': bool(gap >= .015), 'samples': n,
                                                    'start_x_m': float(start_x),
                                                    'minimum_sampled_clearance_m': min(gap, .12)}
            extra_ok = checks['all_four_feet_within_5cm'] and checks['straight_insertion']['pass']
        else:
            low = points[points[:, 2] <= np.quantile(points[:, 2], .10)]
            dis, idx = self.mattress_tree.query(low[:, :2], k=3)
            known = dis[:, 2] <= .06
            gaps = low[known, 2] - np.median(self.mattress[idx[known], 2], axis=1)
            checks['bottom_median_gap_m'] = float(np.median(gaps)) if len(gaps) else None
            checks['bottom_min_gap_m'] = float(np.min(gaps)) if len(gaps) else None
            extra_ok = True
        checks['scan_pass'] = bool(checks['scanned_relation_pass'] and checks['room_boundary_ok'] and extra_ok
                                   and all(p['pass'] for p in checks['pair'].values()))
        self.cloud_cache.clear()
        self.cloud_cache.update(self.static_points)
        existing = [dict(o, jid=f'scan_{o["id"]}') for o in self.scene['existing_objects']]
        for other, other_pose in others.items():
            req = self.requests[other]
            existing.append({**req, **self.scene_pose(other_pose), 'jid': f'scan_{req["id"]}'})
            self.cloud_cache[req['id']] = self.placed(other, other_pose) + self.offset
        req = self.requests[name]
        target = {**req, **self.scene_pose(placement), 'jid': f'scan_{req["id"]}'}
        self.cloud_cache[req['id']] = points + self.offset
        expected = {'relative_relations': [{'type': 'under' if name == 'single_chair' else 'on',
                                           'target_id': self.desk_id if name == 'single_chair' else self.bed_id}]}
        checks['official_validator'] = self.official.validate(
            target, existing, self.scene['boundary'], self.scene['scene_height'], expected)
        checks['pass'] = bool(checks['scan_pass'] and checks.get('official_validator', {}).get('valid'))
        checks['validator_seconds'] = time.perf_counter() - start
        return checks

    def export(self, directory, poses, filename):
        directory.mkdir(parents=True, exist_ok=True)
        arrays = [self.rgb_vertices(self.raw_room, self.xyz)]
        for name, placement in poses.items():
            asset = self.rgb_vertices(self.assets[name][0], self.placed(name, placement))
            arrays.append(asset)
            self.write_cloud(directory / f'{name}_world.ply', asset)
        self.write_cloud(directory / filename, np.concatenate(arrays))
        return sum(map(len, arrays))

    @staticmethod
    def rgb_vertices(raw, points):
        arr = np.empty(len(points), dtype=[(k, '<f4') for k in 'xyz'] +
                       [(c, 'u1') for c in ('red', 'green', 'blue')])
        for i, k in enumerate('xyz'):
            arr[k] = points[:, i]
        for c in ('red', 'green', 'blue'):
            arr[c] = raw[c]
        return arr

    @staticmethod
    def write_cloud(path, data):
        PlyData([PlyElement.describe(data, 'vertex')]).write(path)
