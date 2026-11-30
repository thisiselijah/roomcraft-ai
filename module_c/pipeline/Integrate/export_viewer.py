"""Export an offline, first-person point-cloud viewer and an editable Rerun recording."""
import argparse
import base64
import json
from pathlib import Path

import numpy as np
from plyfile import PlyData


def points(path):
    vertices = PlyData.read(path)['vertex'].data
    xyz = np.column_stack([vertices[key] for key in 'xyz']).astype('<f4')
    rgb = np.column_stack([vertices[key] for key in ('red','green','blue')]).astype('uint8')
    return xyz, rgb


def export(result, dest):
    layers = {
        'original': points(result / '01_spatiallm/room_original.ply'),
        'converted': points(result / '02_converted/room_crops_world.ply'),
        'chair': points(result / '06_final/single_chair_world.ply'),
        'shark': points(result / '06_final/shark_world.ply'),
        'dog': points(result / '06_final/dog_world.ply'),
    }
    export_layers(layers, dest)


def export_layers(layers, dest, config=None):
    added = tuple(name for name in layers if name not in ('original', 'converted'))
    count = {name: len(layer[0]) for name, layer in layers.items()}
    assert all(n and np.isfinite(layers[name][0]).all() for name, n in count.items())
    blobs = {name: base64.b64encode(np.asarray(xyz, dtype='<f4').tobytes() + np.asarray(rgb, dtype='uint8').tobytes()).decode('ascii')
             for name, (xyz, rgb) in layers.items()}
    template = Path(__file__).with_name('viewer_template.html').read_text()
    rendered = template.replace('__POINT_BLOBS__', json.dumps(blobs))
    (dest / 'room_walkthrough.html').write_text(
        rendered.replace('__VIEWER_CONFIG__', json.dumps(config or {}, ensure_ascii=True)), encoding='utf-8')
    print('HTML layers:', count, flush=True)

    import rerun as rr
    rr.init('MiniCPM5 – Room Point Clouds', recording_id='minicpm5-room-trial')
    rr.save(dest / 'room_pointcloud.rrd')
    rr.log('room', rr.ViewCoordinates.RIGHT_HAND_Z_UP, static=True)
    # A timeline keeps stages disjoint instead of showing two copies of the room.
    for step, names in enumerate([('original',), ('converted',), ('original', *added)], 1):
        rr.set_time_sequence('stage', step)
        for name in layers:
            key = f'room/{name}'
            if name in names:
                xyz, rgb = layers[name]
                rr.log(key, rr.Points3D(xyz, colors=rgb, radii=.0038))
            else:
                rr.log(key, rr.Clear(recursive=False))
    rr.disconnect()
    print('Rerun stages:', '1=original, 2=converted, 3=final', flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('result', type=Path)
    p.add_argument('dest', type=Path)
    args = p.parse_args()
    args.dest.mkdir(parents=True, exist_ok=True)
    export(args.result, args.dest)
