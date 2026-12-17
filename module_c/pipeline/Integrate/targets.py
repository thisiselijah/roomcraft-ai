"""What a structured placement action can refer to, as reference boxes: a recognized object, a
window, a wall, or an object placed before."""
from collections import Counter

import numpy as np

from Integrate.placement import Placement

# Not places to put furniture beside when suggesting another spot.
FLAT = {'carpet', 'curtain', 'painting', 'wall_decoration', 'mirror', 'illumination', 'chandelier',
        'air_conditioner', 'tv'}
PER_KIND = 8


def _thin(key, category, a, b, z, height):
    a, b = np.asarray(a, float), np.asarray(b, float)
    along = b - a
    return {'id': key, 'category': category, 'provenance': 'spatiallm',
            'center': [*((a + b) / 2).tolist(), float(z)], 'size': [float(np.hypot(*along)), .02, float(height)],
            'rotation': [0, 0, float(np.degrees(np.arctan2(along[1], along[0])))]}


def walls(meta, height):
    corners = meta['world_boundary']
    return [_thin(f'wall:{i}', 'wall', a, b, meta['floor_z'] + height / 2, height)
            for i, (a, b) in enumerate(zip(corners, corners[1:] + corners[:1]))]


def windows(meta, height):
    """Windows as thin boxes along the room edge they are on."""
    sides = walls(meta, height)
    found = []
    for i, item in enumerate(meta.get('windows') or []):
        at = np.array([item['position_x'], item['position_y']], float)

        def distance(side):
            turn = np.radians(side['rotation'][2])
            along = np.array([np.cos(turn), np.sin(turn)])
            offset = at - side['center'][:2]
            t = np.clip(offset @ along, -side['size'][0] / 2, side['size'][0] / 2)
            return float(np.linalg.norm(offset - t * along))

        turn = np.radians(min(sides, key=distance)['rotation'][2])
        half = np.array([np.cos(turn), np.sin(turn)]) * item['width'] / 2
        found.append(_thin(f'window:{i}', 'window', at - half, at + half, item['position_z'], item['height']))
    return found


def find(kind, index, objects, meta, height, placed):
    """The reference box of a target, or None when the room has no such thing."""
    if kind == 'object':
        return objects.get(index)
    boxes = {'window': windows, 'wall': walls}[kind](meta, height) if kind != 'placed' else placed
    return boxes[index] if 0 <= index < len(boxes) else None


def first_free(scene, refs, relation, asset_path, far=True):
    """The reference with the best verified free spot (Placement.best; the first of equals), as
    (ref, placement), or None. `far`: look again farther and closer together before giving up."""
    looked = [(ref, Placement(scene, ref, relation, asset_path)) for ref in refs]
    for again in (False, True) if far else (False,):
        best = None
        for found in looked:
            found[1].options(far=again)
            kind = found[1].best()
            if kind == (False, 0):
                return found
            if kind and (best is None or kind < best[1].best()):
                best = found
        if best:
            return best
    return None


def alternatives(scene, objects, meta, height, asset_path, tried, limit=3):
    """Other places where the asset does fit: beside furniture first, then a window, then a wall."""
    beside = [o for o in objects.values() if o['category'] not in FLAT]
    found, looked = [], Counter()
    for ref in [*beside, *windows(meta, height), *walls(meta, height)]:
        # One of each kind is enough, and a room with a hundred chairs must not take minutes.
        if (ref['id'] in tried or looked[ref['category']] == PER_KIND
                or any(ref['category'] == f['category'] for f in found)):
            continue
        looked[ref['category']] += 1
        if first_free(scene, [ref], 'next_to', asset_path, far=False):
            found.append({'id': ref['id'], 'category': ref['category'], 'relation': 'next_to'})
        if len(found) == limit:
            break
    return found
