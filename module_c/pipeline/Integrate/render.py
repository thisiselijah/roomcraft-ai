"""Render a live placement (room and asset meshes) with GALA's Blender lighting setup."""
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
    parser.add_argument('--samples',type=int,default=24)
    parser.add_argument('--live-manifest', type=Path, required=True)
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    render_live(args.live_manifest.resolve(), args.samples)
