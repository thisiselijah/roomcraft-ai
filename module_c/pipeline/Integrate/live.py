"""Offline Chinese instructions to SpatialLM references and verified 3D placements."""
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import time

import numpy as np

from Integrate.grounding import detector_categories, file_hash, interpret, inventory, read, resolve, save
from Integrate.live_outputs import export
from Integrate.placement import Placement, Scene, plan, position, vertices
from Integrate.portable import CASE, ROOT
from Integrate.prepare import build_demo_assets, convert, prepare_demo_room
from Integrate.run_placement import load_llm, parse
from Integrate.targets import first_free


DEMO_ROOM = CASE / 'points/room_filled.ply'
DEFAULT_CACHE = ROOT / 'outputs/scene_cache/demo'


def get_cache(args, scan):
    cache = args.cache or (args.output / 'scene_cache' if args.room else DEFAULT_CACHE)
    if cache.exists():
        if args.room and file_hash(args.room) != file_hash(cache / '01_spatiallm/room_original.ply'):
            raise ValueError('The supplied --room differs from --cache; choose a new cache path.')
        if args.layout:
            raise ValueError('--layout requires a new cache path')
        return cache, 0
    if not args.room and cache != DEFAULT_CACHE:
        raise ValueError('A new --cache needs the source --room')
    cache.parent.mkdir(parents=True, exist_ok=True)
    calls = 0
    with TemporaryDirectory(dir=cache.parent, prefix='.building-') as temp:
        build = Path(temp) / 'scene'
        if args.room:
            raw = build / '01_spatiallm'
            raw.mkdir(parents=True)
            room = raw / 'room_original.ply'
            layout = raw / 'layout.txt'
            shutil.copy2(args.room, room)
            if args.layout:
                shutil.copy2(args.layout, layout)
            else:
                log = args.output / 'spatiallm.log'
                scan(room, layout, args.spatial_python, args.spatial_model, args.spatial_seed, log)
                shutil.copy2(log, raw / 'spatiallm.log')
                calls = 1
            convert(room, layout, build / '02_converted')
        else:
            prepare_demo_room(build)
        meta_path = build / '02_converted/spatiallm_metadata.json'
        meta = read(meta_path)
        meta['layout_path'] = str(cache / '01_spatiallm/layout.txt')
        save(meta_path, meta)
        try:
            build.rename(cache)
        except OSError:
            if not cache.is_dir() or file_hash(build / '01_spatiallm/room_original.ply') != file_hash(cache / '01_spatiallm/room_original.ply'):
                raise
    return cache, calls


def process(llm, instruction, out, scene, catalog, objects, meta, categories, cache, room_hash, builtins, render,
            export_outputs=True, verbose=True, prepared=None):
    """`prepared` is (action, reference boxes) when the caller already knows what goes where: the
    instruction isn't interpreted, and the first reference with a free spot is used."""
    started = time.perf_counter()
    out.mkdir()
    log = []
    report = {'instruction': instruction, 'scene_cache': str(cache), 'room_sha256': room_hash,
              'spatiallm_calls_this_instruction': 0,
              'model': llm.info, 'actions': [], 'accepted': []}

    def finish(status):
        report.update(status=status, semantic_calls=sum(r['stage'] == 'semantics' for r in log),
                      placement_calls=sum(r['stage'] == 'placement' for r in log),
                      instruction_wall_seconds=time.perf_counter() - started,
                      total_inference_seconds=sum(r['inference_seconds'] for r in log))
        save(out / 'summary.json', report)
        if verbose:
            print(status, instruction, out, flush=True)
        return status

    ready = None
    if prepared:
        action, refs = prepared
        ready = first_free(scene, refs, action['relation'], catalog[action['asset']])
        target = ready[0] if ready else refs[0]
        report['actions'].append({**action, 'grounding_status': 'resolved', 'target': target, 'candidates': refs})
        if not ready:
            return finish('no_verified_pose')
    actions = [] if prepared else interpret(llm, instruction, catalog, categories, log, out)
    if not actions and not prepared:
        return finish('unsupported_or_invalid_instruction')
    items = [({**action, 'reference': ready[0]['category']}, ready[0])] if prepared else []
    for action in actions:
        status, ref, options = resolve(action, objects, meta)
        info = {**action, 'grounding_status': status, 'target': ref, 'candidates': options}
        report['actions'].append(info)
        if status != 'resolved':
            return finish(status)
        if action['relation'] == 'within':
            return finish('reference_interior_geometry_required')
        items.append((action, ref))
    save(out / 'grounding.json', {'instruction': instruction, 'actions': report['actions']})
    pending = []
    checkpoint = len(scene.inserted)
    completed = False
    try:
        for action, target in items:
            if verbose:
                print(f"Resolved {action['asset']} {action['relation']} {target['category']} #{target['id']}", flush=True)
            placement = ready[1] if ready else Placement(scene, target, action['relation'], catalog[action['asset']])
            selected = plan(llm, parse, instruction, action, placement, log, out, free=not prepared)
            if not selected:
                return finish('no_verified_pose')
            placed = position(placement.asset, selected['pose'])
            pending.append((action, target, selected))
            hint = {'builtin': action['asset'], 'pose': selected['pose']} if builtins else None
            scene.add(placed, placement.colors, hint)
        if export_outputs:  # PLY/PNG/HTML/RRD; the HTTP service only needs summary.json
            export(out, cache, scene, pending[-1][1])
        if render:
            try:
                render(out, cache, scene)
            except (OSError, RuntimeError, ValueError) as error:
                report['render_error'] = str(error)
        completed = True
    finally:
        if not completed:
            scene.discard_after(checkpoint)
    report['accepted'] = [
        {**action, 'target_id': target['id'], 'target_provenance': target['provenance'], **data}
        for action, target, data in pending]
    report['inserted_point_counts'] = [len(p) for p, _ in scene.inserted]
    report['render_mesh_hints'] = scene.mesh_hints.copy()
    return finish('render_failed' if 'render_error' in report else 'success')


def restore(scene, previous, room_hash):
    saved = read(previous / 'summary.json')
    if saved.get('status') not in {'success', 'render_failed'} or saved.get('room_sha256') != room_hash:
        raise ValueError('Resume needs a successful result from the same room SHA-256')
    counts = saved['inserted_point_counts']
    xyz, rgb, _ = vertices(previous / '03_room_with_objects.ply')
    n = len(scene.points)
    if (not counts or any(type(c) is not int or c <= 0 for c in counts)
            or n + sum(counts) != len(xyz)
            or not np.array_equal(xyz[:n], scene.points.astype('<f4'))):
        raise ValueError('Saved point cloud does not match its scene and asset counts')
    hints = saved.get('render_mesh_hints', [None] * len(counts))
    if len(hints) != len(counts):
        raise ValueError('Saved mesh descriptions do not match the asset counts')
    for count, hint in zip(counts, hints):
        scene.add(xyz[n:n+count], rgb[n:n+count], hint)
        n += count


def run(args, scan, render=None):
    started = time.perf_counter()
    args.output.mkdir(parents=True)
    cache, build_calls = get_cache(args, scan)
    room = cache / '01_spatiallm/room_original.ply'
    content_hash = file_hash(room)
    world, meta, by_id = inventory(cache)
    scene = Scene(world, meta, by_id, room)
    if args.resume:
        restore(scene, args.resume, content_hash)
    categories = detector_categories() | {v['category'] for v in by_id.values()}
    asset_dir = args.assets
    if asset_dir is None:
        asset_dir = args.output / 'canonical'
        build_demo_assets(asset_dir)
    catalog = {a.stem: a for a in asset_dir.glob('*.ply') if a.is_file()}
    if not catalog:
        raise FileNotFoundError(f'No canonical PLY assets in {asset_dir}')
    save(args.output / 'room_inventory.json', {'cache': str(cache), 'room_sha256': content_hash,
                                               'objects': list(by_id.values()), 'detector_calls_this_run': build_calls})
    llm = load_llm(getattr(args, 'llm', 'transformers'), getattr(args, 'llama_server', None))
    statuses = []
    for i, instruction in enumerate(args.instruction, 1):
        target = args.output / f'{i:02d}'
        statuses.append(process(llm, instruction, target, scene, catalog, by_id, meta, categories,
                                cache, content_hash, args.assets is None, render))
    save(args.output / 'session.json', {'room_cache': str(cache), 'spatiallm_calls': build_calls,
                                       'model_loaded_once': True, 'statuses': statuses,
                                       'resumed_from': str(args.resume) if args.resume else None,
                                       'wall_seconds': time.perf_counter() - started})
    return 0 if all(s == 'success' for s in statuses) else 2
