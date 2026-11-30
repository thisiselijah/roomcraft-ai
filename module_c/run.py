#!/usr/bin/env python3
"""Run the portable SpatialLM → Integrate → MiniCPM5 and GALA room pipeline."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from Integrate.portable import CASE, ROOT, SPATIALLM, dump, read


def filepath(value):
    return Path(value).expanduser().resolve()


def interpreter(value):
    return Path(os.path.abspath(Path(value).expanduser()))


def scan(cloud, output, python, checkpoint, seed, log=None):
    if not python.is_file() or not (checkpoint / 'config.json').is_file():
        raise FileNotFoundError('SpatialLM environment or weights missing. Run bash setup.sh --spatiallm.')
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    cmd = [python, SPATIALLM / 'inference.py', '--point_cloud', cloud, '--output', output,
           '--model_path', checkpoint, '--seed', str(seed)]
    env = os.environ.copy()
    env.pop('PYTHONPATH', None)
    execute(cmd, log, cwd=SPATIALLM, env=env)
    if not output.is_file() or not output.stat().st_size:
        raise RuntimeError(f'SpatialLM did not generate a layout at {output}')


def execute(cmd, log, cwd=ROOT, env=None):
    cmd = list(map(str, cmd))
    if log is None:
        subprocess.run(cmd, cwd=cwd, env=env, check=True)
        return
    start = time.monotonic()
    print('Running', log.stem, flush=True)
    with log.open('w', encoding='utf-8') as stream:
        stream.write('Command: ' + repr(cmd) + '\n')
        stream.flush()
        result = subprocess.run(cmd, cwd=cwd, env=env, stdout=stream, stderr=subprocess.STDOUT)
        stream.write(f'\nExit {result.returncode}; wall seconds {time.monotonic()-start:.2f}\n')
    if result.returncode:
        raise RuntimeError(f'{log.stem} failed. See {log}')


def blender_executable(explicit):
    default = ROOT / 'runtime/blender-4.5.0-linux-x64/blender'
    binary = str(explicit) if explicit else os.getenv('BLENDER_BIN') or (
        str(default) if default.is_file() else shutil.which('blender'))
    if not binary or not Path(binary).is_file():
        raise FileNotFoundError('Blender is missing. Run bash setup.sh or use --blender /path/to/blender.')
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    runtime_libraries = ROOT / 'runtime/lib/usr/lib/x86_64-linux-gnu'
    if runtime_libraries.is_dir():
        env['LD_LIBRARY_PATH'] = os.pathsep.join(filter(None, [str(runtime_libraries), env.get('LD_LIBRARY_PATH')]))
    return binary, env


def physics(output, logs, blender, reused=None):
    binary, env = blender
    render = ROOT / 'Integrate/render.py'
    execute([binary, '-b', '--threads', '8', '--python-exit-code', '1', '--python', render,
             '--', output, '--bake', '--view', 'none'], logs / 'bullet.log', env=env)
    args = [sys.executable, '-u', '-m', 'Integrate.run_xpbd', output]
    if reused:
        args.extend(['--reuse-from', reused])
    execute(args, logs / 'xpbd.log')
    execute([sys.executable, '-u', '-m', 'Integrate.finish', output], logs / 'validation.log')


def render_final(output, logs, blender, samples):
    binary, env = blender
    command = [binary, '-b', '--threads', '8', '--python-exit-code', '1', '--python',
               ROOT / 'Integrate/render.py', '--', output, '--samples', str(samples)]
    for name, options in [('final', ['--final']), ('desk', ['--final', '--view', 'detail']), ('xpbd', ['--xpbd'])]:
        execute([*command, *options], logs / f'render_{name}.log', env=env)
    execute([sys.executable, '-u', '-m', 'Integrate.render_desk_section', output], logs / 'desk_section.log')


def set_environment(output):
    needed = {'HF_HUB_OFFLINE': '1', 'TRANSFORMERS_OFFLINE': '1', 'PYTHONDONTWRITEBYTECODE': '1',
              'OMP_NUM_THREADS': '3', 'OPENBLAS_NUM_THREADS': '1',
              'MPLCONFIGDIR': str(output / 'matplotlib-cache')}
    for name, value in needed.items():
        os.environ.setdefault(name, value)
    sys.dont_write_bytecode = True


def replay_demo(args):
    set_environment(args.output)
    from Integrate import replay
    from Integrate.export_viewer import export

    binary = blender_executable(args.blender)
    if args.samples < 1:
        raise ValueError('--samples must be positive')
    target = args.output
    target.mkdir(parents=True, exist_ok=False)
    logs = target / 'logs'
    start_logs = logs / 'first_pass'
    refined_logs = logs / 'refined'
    start_logs.mkdir(parents=True)
    refined_logs.mkdir()
    first, final = target / 'first_pass', target / 'refined'

    replay.run(first, rebuild_meshes=args.rebuild_meshes)
    physics(first, start_logs, binary)
    replay.run(final, base=first)
    physics(final, refined_logs, binary, reused=first)
    render_final(final, refined_logs, binary, args.samples)
    viewer = target / 'viewer'
    viewer.mkdir()
    export(final, viewer)

    summary = read(final / '06_final/summary.json')
    actual = {row['object']['category']: row['pose_world'] for row in summary['objects']}
    expected = read(CASE / 'expected_final.json')
    if not args.rebuild_meshes and actual != expected:
        raise RuntimeError('Final replay does not match the archived pose table; inspect refined/06_final/summary.json')
    dump(target / 'result.json', {'mode': args.mode, 'final_poses_match_recorded_result': actual == expected,
                                 'objects_passed': sum(o['assessment']['pass'] for o in summary['objects']),
                                 'viewer': 'viewer/room_walkthrough.html',
                                 'cutaway': 'refined/04_blender/minicpm5_final_3d_cutaway.png',
                                 'top': 'refined/04_blender/minicpm5_final_top.png'})
    print('Complete:', target / 'result.json', flush=True)


def live_session(args):
    set_environment(args.output)
    if args.layout and not args.room:
        raise ValueError('--layout must be paired with --room and a new cache')
    if args.samples < 1:
        raise ValueError('--samples must be positive')
    render = None
    if not args.point_cloud_only:
        blender, env = blender_executable(args.blender)
        from Integrate.live_blender import build_manifest

        def render(case, cache, scene):
            manifest = build_manifest(case, cache, scene, args.output)
            script = ROOT / 'Integrate/render.py'
            execute([blender, '-b', '--threads', '8', '--python-exit-code', '1', '--python', script,
                     '--', case, '--samples', args.samples, '--live-manifest', manifest],
                    case / '04_blender/render.log', env=env)
    from Integrate.live import run
    return run(args, scan, render=render)


def add_spatial_options(parser):
    parser.add_argument('--spatial-python', type=interpreter, default=ROOT / '.venv-spatiallm/bin/python')
    parser.add_argument('--spatial-model', type=filepath, default=ROOT / 'models/spatiallm')
    parser.add_argument('--spatial-seed', type=int, default=42)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='mode', required=True)
    p = commands.add_parser('replay', help='Reconstruct the previously recorded room and physics results')
    p.add_argument('--output', type=filepath, default=ROOT / 'outputs/replay')
    p.add_argument('--blender', type=filepath)
    p.add_argument('--samples', type=int, default=24)
    p.add_argument('--rebuild-meshes', action='store_true')

    p = commands.add_parser('live', help='Parse Chinese placement instructions and ground them in a room scan')
    p.add_argument('--instruction', action='append', required=True, help='Repeat for multiple commands in one room')
    p.add_argument('--room', type=filepath, help='Original RGB PLY for a new cache')
    p.add_argument('--layout', type=filepath, help='Existing SpatialLM layout to use with a room PLY')
    p.add_argument('--cache', type=filepath, help='Reuse a room cache, or create one with --room')
    p.add_argument('--assets', type=filepath, help='Directory of custom canonical metric RGB PLY assets')
    p.add_argument('--resume', type=filepath, help='Resume from a successful placement directory, e.g. outputs/live/01')
    p.add_argument('--output', type=filepath, default=ROOT / 'outputs/live')
    p.add_argument('--blender', type=filepath)
    p.add_argument('--samples', type=int, default=24)
    p.add_argument('--point-cloud-only', action='store_true', help='Skip Blender and export RGB PLY, PNG, HTML and RRD')
    p.add_argument('--llm', choices=('transformers', 'llamacpp'), default=os.getenv('MODULE_C_LLM', 'transformers'),
                   help='transformers: local CUDA BF16 MiniCPM5; llamacpp: GGUF via llama-server (any platform)')
    p.add_argument('--llama-server', help='llama-server URL (default $LLAMA_SERVER_URL or http://127.0.0.1:8090)')
    add_spatial_options(p)

    p = commands.add_parser('scan', help='Run official SpatialLM on a PLY and save a layout')
    p.add_argument('--cloud', type=filepath, required=True)
    p.add_argument('--layout', type=filepath, required=True)
    add_spatial_options(p)
    p = commands.add_parser('convert', help='Convert a PLY and SpatialLM layout to GALA stage files')
    p.add_argument('--cloud', type=filepath, required=True)
    p.add_argument('--layout', type=filepath, required=True)
    p.add_argument('--output', type=filepath, required=True)
    p.add_argument('--boundary-json', type=filepath)
    p.add_argument('--floor-z', type=float)
    p.add_argument('--scene-height', type=float)
    args = parser.parse_args()
    if args.mode == 'scan':
        set_environment(args.layout.parent)
        scan(args.cloud, args.layout, args.spatial_python, args.spatial_model, args.spatial_seed)
    elif args.mode == 'convert':
        set_environment(args.output.parent)
        from Integrate.prepare import convert
        convert(args.cloud, args.layout, args.output, boundary=read(args.boundary_json) if args.boundary_json else None,
                floor_z=args.floor_z, scene_height=args.scene_height)
    elif args.mode == 'live':
        return live_session(args)
    else:
        replay_demo(args)
    return 0


if __name__ == '__main__':
    sys.exit(main())
