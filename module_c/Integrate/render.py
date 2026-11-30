"""Render the room's RGB meshes with GALA's published Blender lighting setup."""
import argparse
import json
from math import hypot
from math import radians
from pathlib import Path
import sys

import bpy
from mathutils import Vector

sys.dont_write_bytecode = True
GALA = Path(__file__).resolve().parents[1] / 'GALA'
sys.path.insert(0, str(GALA/'scripts'))
from blender_scene_setup import setup_indoor_lighting_and_render
from visualize_layout import create_floor_from_boundary


def import_mesh(path, object_name):
    bpy.ops.wm.ply_import(filepath=str(path), forward_axis='Y', up_axis='Z', import_colors='SRGB')
    obj = bpy.context.view_layer.objects.active
    obj.name = object_name
    colors = obj.data.color_attributes.active_color
    if colors is None:
        raise RuntimeError(f'No RGB colors imported from {path}')
    mat = bpy.data.materials.new(object_name+'_scan_rgb')
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    color = nodes.new('ShaderNodeVertexColor')
    color.layer_name = colors.name
    bsdf=nodes.get('Principled BSDF')
    mat.node_tree.links.new(color.outputs['Color'],bsdf.inputs['Base Color'])
    bsdf.inputs['Roughness'].default_value = .82
    bsdf.inputs['Specular IOR Level'].default_value = .22
    obj.data.materials.append(mat)
    for polygon in obj.data.polygons:
        polygon.use_smooth = True
    return obj


def aim(camera, location, center, scale):
    camera.location = Vector(location)
    camera.rotation_euler = (Vector(center)-camera.location).to_track_quat('-Z','Y').to_euler()
    camera.data.type = 'ORTHO'
    camera.data.ortho_scale = scale


def save_render(scene, path):
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    if not path.is_file():
        raise RuntimeError(f'No rendering created at {path}')


def import_floor(boundary, height):
    floor = create_floor_from_boundary(boundary, height=height, texture_path=None)
    shader = floor.data.materials[0].node_tree.nodes.get('Principled BSDF')
    shader.inputs['Base Color'].default_value = (.235, .241, .251, 1)
    shader.inputs['Roughness'].default_value = .82


def configure_render(dest, engine, samples):
    setup_indoor_lighting_and_render(
        brightness=1., transparent_bg=True, render_engine=engine, output_dir=str(dest),
        resolution_x=1440, resolution_y=1240, use_gpu=False,
        cycles_samples=samples, eevee_samples=32, use_raytracing=False)
    scene = bpy.context.scene
    scene.render.threads_mode = 'FIXED'
    scene.render.threads = 8
    scene.view_settings.view_transform = 'AgX'
    return scene


def run(output, engine, view, samples, bake, xpbd, final):
    dest = output/'04_blender'
    if xpbd:
        summary=json.loads((output/'05_xpbd/summary.json').read_text())
        boundary=json.loads((output/'03_gala/summary.json').read_text())['boundary_world']
        label='minicpm5_xpbd'
    elif final:
        summary=json.loads((output/'06_final/summary.json').read_text())
        boundary=summary['boundary_world']
        label='minicpm5_final'
    else:
        summary=json.loads((output/'03_gala/summary.json').read_text())
        boundary=summary['boundary_world']
        label='minicpm5_placement'
    bpy.ops.wm.read_factory_settings(use_empty=True)
    room = import_mesh(dest/'meshes/room.ply', 'Room RGB scanned surfaces')
    min_x=min(v.co.x for v in room.data.vertices)
    max_z=max(v.co.z for v in room.data.vertices)
    if not (-2.80<min_x<-2.68 and 1.40<max_z<1.47):
        raise RuntimeError('Imported room mesh axes or scale changed')
    import_floor(boundary, -.048)

    assets = []
    for item in summary['objects']:
        category = item['object']['category']
        obj = import_mesh(dest/'meshes'/f'{category}.ply',category)
        pose = item['pose_world']
        obj.location = pose['center']
        obj.rotation_mode='XYZ'
        obj.rotation_euler=tuple(radians(val) for val in pose['rotation'])
        obj['object_id'] = item['object']['id']
        assets.append(obj)
    if bake:
        sys.path.insert(0, str(GALA/'scripts/physics_repair'))
        from physics_repair_engine import run_physics_repair
        bpy.context.view_layer.update()
        poses = run_physics_repair(room, assets, frame_count=40, collision_mode='mesh',
                                   collision_decimate_target_faces=850,
                                   max_xy_displacement=.18, max_z_adjustment=.50, preserve_rotation=True)
        repaired = {str(key): {'center':list(val.center),'rotation':list(val.rotation)}
                    for key, val in poses.items()}
        (dest/'baked_world_poses.json').write_text(json.dumps(repaired,indent=2)+'\n')
        bpy.context.scene.frame_set(1)
        for obj in assets:
            placement = repaired[str(obj['object_id'])]
            obj.location = placement['center']
            obj.rotation_euler = tuple(radians(v) for v in placement['rotation'])
        label='minicpm5_bullet'
    bpy.context.view_layer.update()
    scene = configure_render(dest, engine, samples)
    camera = scene.camera
    if view == 'detail':
        aim(camera, (-1.65,3.12,.97), (-.24,2.66,.43), 1.56)
        save_render(scene, dest/f'{label}_desk_detail.png')
    if view in ('cutaway','both'):
        aim(camera, (3.7,-1.3,8.7), (-1.12,2.04,.40), 6.62)
        save_render(scene,dest/f'{label}_3d_cutaway.png')
        if final:
            # The imported meshes are stored in the blend file for interactive examination.
            bpy.ops.wm.save_as_mainfile(filepath=str(dest/'minicpm5_final.blend'),compress=True)
    if view in ('top','both'):
        aim(camera, (-1.13,2.05,10), (-1.13,2.05,0), 6.1)
        save_render(scene,dest/f'{label}_top.png')

def render_live(manifest, samples):
    data = json.loads(manifest.read_text(encoding='utf-8'))
    dest = manifest.parent
    bpy.ops.wm.read_factory_settings(use_empty=True)
    import_mesh(Path(data['room_mesh']), 'Room RGB scanned surfaces')
    import_floor(data['boundary'], data['floor_z'])
    for item in data['assets']:
        obj = import_mesh(Path(item['mesh']), item['name'])
        if 'pose' in item:
            obj.location = item['pose']['center']
            obj.rotation_mode = 'XYZ'
            obj.rotation_euler = tuple(radians(val) for val in item['pose']['rotation'])
    bpy.context.view_layer.update()
    scene = configure_render(dest, 'CYCLES', samples)
    coords_x, coords_y = zip(*data['boundary'])
    x = (min(coords_x) + max(coords_x)) / 2
    y = (min(coords_y) + max(coords_y)) / 2
    floor_z = data['floor_z']
    extent = max(hypot(max(coords_x)-min(coords_x), max(coords_y)-min(coords_y)), 1.)
    aim(scene.camera, (x+.8*extent, y-.59*extent, floor_z+1.43*extent),
        (x, y, floor_z+.45), extent*1.20)
    save_render(scene, dest/'3d_cutaway.png')
    bpy.ops.wm.save_as_mainfile(filepath=str(dest/'scene.blend'), compress=True)
    aim(scene.camera, (x, y, floor_z+2*extent), (x, y, floor_z), extent*1.12)
    save_render(scene, dest/'top.png')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output',type=Path)
    parser.add_argument('--engine',default='CYCLES')
    parser.add_argument('--view',choices=('both','cutaway','top','detail','none'),default='both')
    parser.add_argument('--samples',type=int,default=24)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--bake',action='store_true')
    modes.add_argument('--xpbd',action='store_true')
    modes.add_argument('--final',action='store_true')
    modes.add_argument('--live-manifest', type=Path)
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    if args.live_manifest:
        render_live(args.live_manifest.resolve(), args.samples)
    else:
        run(args.output.resolve(),args.engine,args.view,args.samples,args.bake,args.xpbd,args.final)
