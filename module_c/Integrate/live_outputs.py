"""Export cumulative world PLY, static point-cloud images and the offline viewer."""
import shutil

import numpy as np

from Integrate.export_viewer import export_layers
from Integrate.placement import vertices, write_cloud


def static_images(out, points, colors, mask):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    origin = np.mean(points, axis=0)
    for title, direction in (('3d_cutaway', [1., -1., 1.65]), ('top', [0., 0., 1.])):
        forward = np.asarray(direction, dtype=float)
        forward /= np.linalg.norm(forward)
        right = np.cross([0, 0, 1], forward) if direction[0] else np.asarray([1.,0.,0.])
        right = right / np.linalg.norm(right)
        up = np.cross(forward, right)
        relative = points[mask] - origin
        order = np.argsort(relative @ forward)
        selected = relative[order]
        fig, ax = plt.subplots(figsize=(9, 8), facecolor='#111923')
        ax.set_facecolor('#111923')
        ax.scatter(selected @ right, selected @ up, s=1.65, c=colors[mask][order]/255., linewidths=0)
        ax.set_aspect('equal')
        ax.axis('off')
        fig.tight_layout(pad=.05)
        fig.savefig(out / f'{title}.png', dpi=150, facecolor=fig.get_facecolor())
        plt.close(fig)


def export(out, cache, scene, target):
    raw = cache / '01_spatiallm/room_original.ply'
    converted = cache / '02_converted/room_crops_world.ply'
    shutil.copyfile(raw, out / '01_original.ply')
    shutil.copyfile(converted, out / '02_converted.ply')
    xyz = np.concatenate([scene.points] + [p for p, _ in scene.inserted])
    rgb = np.concatenate([scene.colors] + [c for _, c in scene.inserted])
    write_cloud(out / '03_room_with_objects.ply', xyz, rgb)
    raw_count = len(scene.points)
    mask = np.r_[scene.points[:, 2] < scene.floor_z + 1.4, np.ones(len(xyz)-raw_count, dtype=bool)]
    static_images(out, xyz, rgb, mask)

    crops, crop_rgb, _ = vertices(converted)
    layers = {'original': (scene.points, scene.colors), 'converted': (crops, crop_rgb)}
    layers.update({f'asset_{i}': pair for i, pair in enumerate(scene.inserted, 1)})
    start = scene.room.representative_point()
    x0, y0, x1, y1 = scene.room.bounds
    center = [(x0+x1)/2, (y0+y1)/2, scene.floor_z+.45]
    zoom = max(1.2, float(np.linalg.norm([x1-x0, y1-y0])) * 1.26)
    focus = target['center']
    views = {
        'room': {'target': center, 'down': -.94, 'heading': 2.54, 'radius': zoom},
        'desk': {'target': focus, 'down': -.23, 'heading': -.2, 'radius': 1.55},
        'bed': {'target': focus, 'down': -.72, 'heading': 2.55, 'radius': 1.85},
    }
    export_layers(layers, out, {'views': views, 'eye': [start.x, start.y, scene.floor_z+1.05],
                               'labels': {'desk': '看參照物', 'bed': '看參照物上方'}})
