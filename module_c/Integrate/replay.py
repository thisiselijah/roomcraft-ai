"""Rebuild geometry from saved model poses without invoking a model."""
from Integrate.prepare import clone_demo, prepare_demo
from Integrate.portable import CASE, dump, read
from Integrate.replay_geometry import Geometry, INSTRUCTION


def run(output, base=None, rebuild_meshes=False):
    if base is None:
        prepare_demo(output, rebuild_meshes=rebuild_meshes)
    else:
        clone_demo(base, output)
    geom = Geometry(output)
    phase = 'refined' if base else 'first'
    poses = read(CASE / 'recorded_poses.json')[phase]
    chosen = {name: info['pose'] for name, info in poses.items()}
    rows = []
    for name, item in poses.items():
        placement = item['pose']
        val = geom.validate(name, placement, {n: p for n, p in chosen.items() if n != name})
        if not val['pass']:
            raise RuntimeError(f'Recorded {phase} pose for {name} failed validation: {val}')
        rows.append({'object': geom.requests[name], 'selected_attempt': item['round'],
                     'selected_mode': item['selection'], 'pose_world': placement,
                     'pose_scene': geom.scene_pose(placement), 'assessment': val})
    count = geom.export(output / '03_gala', chosen, 'room_with_minicpm5_objects.ply')
    report = {'instruction': INSTRUCTION, 'mode': 'replay_from_recorded_inference',
              'model_calls_this_run': 0, 'objects': rows, 'boundary_world': geom.boundary,
              'desk_world': geom.reference['desk_world'], 'bed_world': geom.reference['bed_world'],
              'bed_id': geom.bed_id, 'room_original_points': len(geom.xyz), 'combined_points': count}
    if base:
        report['refinement'] = {'dog_minimum_contact_ratio': .75, 'dog_maximum_bottom_median_gap_m': .025,
                                'source': 'recorded_iteration_4'}
    dump(output / '03_gala/summary.json', report)
