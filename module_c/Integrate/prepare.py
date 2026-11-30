"""Bridge official SpatialLM layouts to the scan geometry consumed by GALA."""
from copy import deepcopy
from pathlib import Path
import shutil

import numpy as np

from Integrate.config import Config
from Integrate.pointcloud_utils import crop_object, extract_floor, load_cloud, save_cloud
from Integrate.portable import CASE, dump, read
from Integrate.spatiallm_adapter import convert_layout


def convert(cloud_path, layout_path, target, desk=None, boundary=None, floor_z=None, scene_height=None):
    target.mkdir(parents=True, exist_ok=False)
    config = Config()
    scene, meta = convert_layout(layout_path, target, config, boundary_override=boundary,
                                 floor_z=floor_z, scene_height=scene_height)
    world_scene = read(target / 'scene_world.json')
    offset = np.asarray(meta['world_to_scene_translation'])
    room = load_cloud(cloud_path, estimate_normals=True, thresholds=config.thresholds)
    if desk:
        desk_id = max([14] + [o['id'] for o in scene['existing_objects']]) + 1
        desk = {**desk, 'id': desk_id}
        world_scene['existing_objects'].append(desk)
        scene['existing_objects'].append({**desk, 'center': (np.asarray(desk['center']) + offset).tolist()})
    floor = extract_floor(room, meta['world_boundary'], meta['floor_z'], config.thresholds).translate(offset)
    save_cloud(target / 'floor.ply', floor)
    merged = deepcopy(floor)
    for obj in world_scene['existing_objects']:
        if desk and obj['id'] == desk['id']:
            xyz = np.asarray(room.points)
            mask = ((xyz >= [-.32, 1.765, .08]) & (xyz <= [.37, 3.065, 1.22])).all(axis=1)
            chunk = room.select_by_index(np.flatnonzero(mask))
        else:
            chunk = crop_object(room, obj, config.thresholds)
        chunk.translate(offset)
        save_cloud(target / f"object_{obj['id']}.ply", chunk)
        merged += chunk
    save_cloud(target / 'room_crops_gala.ply', merged)
    save_cloud(target / 'room_crops_world.ply', merged.translate(-offset))
    if desk:
        dump(target / 'scene_with_manual_desk.json', scene)
    print(f'Converted {len(room.points):,} scan points into {len(merged.points):,} cropped points', flush=True)


def build_demo_assets(canonical):
    canonical.mkdir(parents=True)
    for name, asset in read(CASE / 'geometry.json')['assets'].items():
        cloud = load_cloud(CASE / 'points' / f'{name}.ply')
        cloud.transform(np.asarray(asset['source_to_canonical']))
        if cloud.has_normals():
            cloud.normalize_normals()
        np.testing.assert_allclose(np.ptp(np.asarray(cloud.points), axis=0), asset['size'], atol=1e-7, rtol=0)
        save_cloud(canonical / f'{name}.ply', cloud)


def prepare_demo_room(output):
    output.mkdir(parents=True)
    spatial = output / '01_spatiallm'
    spatial.mkdir()
    shutil.copy2(CASE / 'points/room_filled.ply', spatial / 'room_original.ply')
    shutil.copy2(CASE / 'layout.txt', spatial / 'layout.txt')
    geom = read(CASE / 'geometry.json')
    convert(spatial / 'room_original.ply', spatial / 'layout.txt', output / '02_converted', geom['desk_world'])


def prepare_demo(output, rebuild_meshes=False):
    prepare_demo_room(output)
    build_demo_assets(output / '03_gala/canonical')
    if rebuild_meshes:
        from Integrate.build_meshes import main
        main(output)
    else:
        shutil.copytree(CASE / 'meshes', output / '04_blender/meshes')


def clone_demo(base, output):
    output.mkdir(parents=True)
    for stage in ('01_spatiallm', '02_converted', '03_gala/canonical', '04_blender/meshes'):
        shutil.copytree(base / stage, output / stage)
    path = output / '02_converted/spatiallm_metadata.json'
    meta = read(path)
    meta['layout_path'] = str(output / '01_spatiallm/layout.txt')
    dump(path, meta)
