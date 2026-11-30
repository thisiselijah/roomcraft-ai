"""Re-validate each physics output against the same observed surfaces."""
import argparse
from pathlib import Path
import time

import numpy as np

from Integrate.portable import dump, read
from Integrate.replay_geometry import Geometry

STAGES = ('placement', 'bullet', 'xpbd')


def run(output):
    started = time.perf_counter()
    geom = Geometry(output)
    summary = read(output / '03_gala/summary.json')
    initial = {row['object']['category']: row['pose_world'] for row in summary['objects']}
    baked = read(output / '04_blender/baked_world_poses.json')
    bullet = {name: baked[str(req['id'])] for name, req in geom.requests.items()}
    xpbd = {row['object']['category']: row['pose_world'] for row in read(output / '05_xpbd/summary.json')['objects']}
    stages = dict(zip(STAGES, (initial, bullet, xpbd)))

    def assess(poses):
        results = {name: geom.validate(name, placement, {k: v for k, v in poses.items() if k != name})
                   for name, placement in poses.items()}
        if 'refinement' in summary:
            dog = results['dog']
            gap = dog['bottom_median_gap_m']
            dog['refined_acceptance_pass'] = bool(gap is not None
                and gap <= summary['refinement']['dog_maximum_bottom_median_gap_m']
                and dog['contact_ratio'] >= summary['refinement']['dog_minimum_contact_ratio'])
            dog['pass'] = bool(dog['pass'] and dog['refined_acceptance_pass'])
        return results

    assessments = {stage: assess(poses) for stage, poses in stages.items()}
    stage_paths = {'bullet': output / '04_blender', 'xpbd': output / '05_xpbd'}
    for stage, path in stage_paths.items():
        geom.export(path, stages[stage], f'room_with_{stage}_objects.ply')
        dump(path / f'{stage}_assessment.json', assessments[stage])
    names = list(initial)
    if summary.get('mode') != 'replay_from_recorded_inference':
        raise ValueError('Physics replay requires recorded poses')
    sources = ('placement',) * len(names)
    final = initial
    checks = assessments['placement']
    if not all(row['pass'] for row in checks.values()):
        raise RuntimeError('The archived final poses failed scan revalidation')

    directory = output / '06_final'
    count = geom.export(directory, final, 'room_with_objects.ply')
    final_rows = [
        {**item, 'pose_world': final[name], 'pose_scene': geom.scene_pose(final[name]),
         'source_stage': stage, 'assessment': checks[name],
         'center_delta_from_placement_m': (np.array(final[name]['center']) - initial[name]['center']).tolist()}
        for (name, stage), item in zip(zip(names, sources), summary['objects'])]
    dump(directory / 'summary.json', {**summary, 'combined_points': count, 'objects': final_rows,
          'stage_assessments': assessments, 'final_validation_seconds': time.perf_counter()-started})
    for row in final_rows:
        name = row['object']['category']
        print(name, 'selected:', row['source_stage'], 'pass by stage:',
              {stage: assessments[stage][name]['pass'] for stage in STAGES}, 'pose:', row['pose_world'])


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('output', type=Path)
    run(p.parse_args().output.resolve())
