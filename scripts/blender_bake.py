"""Runs inside Blender (see scripts/bake_lighting.py): bakes lighting per vertex.

    blender -b --factory-startup --python scripts/blender_bake.py -- job.json

job.json: {
  "samples": int, "ao_distance": m, "world": strength,
  "lights": [{"location": [x,y,z], "rotation": [rx,ry,rz], "size": [sx,sy], "power": W}],
  "parts": [{"ply": path, "out": prefix, "vertices": n}, ...]
}
Every part is imported as is (with its vertex colors as the material color, so
light bounces pick them up) and they all occlude and light each other. Each
part is baked with Cycles to float POINT color attributes:
  <out>_ao.npy     ambient occlusion (0 = occluded, 1 = open)
  <out>_light.npy  diffuse lighting, direct + indirect, without the surface's
                   own color (RGB, linear)
Reconstructed faces aren't consistently wound, so each is baked from both
sides and the brighter side is kept (the side facing open space).
"""

import json
import sys

import bpy
import numpy as np


def use_gpu(scene) -> str:
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for kind in ("OPTIX", "CUDA", "METAL", "HIP", "ONEAPI"):
        try:
            prefs.compute_device_type = kind
        except TypeError:
            continue
        prefs.get_devices()
        if any(d.type != "CPU" for d in prefs.devices):
            for d in prefs.devices:
                d.use = True
            scene.cycles.device = "GPU"
            return kind
    scene.cycles.device = "CPU"
    return "CPU"


def vertex_color_material(obj, name: str):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    bsdf = nodes.get("Principled BSDF")
    bsdf.inputs["Roughness"].default_value = 0.9
    bsdf.inputs["Specular IOR Level"].default_value = 0.2
    if obj.data.color_attributes:
        color = nodes.new("ShaderNodeVertexColor")
        color.layer_name = obj.data.color_attributes[0].name
        material.node_tree.links.new(color.outputs["Color"], bsdf.inputs["Base Color"])
    obj.data.materials.append(material)


def bake_both_sides(obj, attribute: str, bake_type: str, **options) -> np.ndarray:
    """Bakes into `attribute` from both sides; keeps the brighter side per vertex."""
    obj.data.color_attributes.active_color = obj.data.color_attributes[attribute]
    sides = []
    for _ in range(2):
        bpy.ops.object.bake(type=bake_type, target="VERTEX_COLORS", **options)
        values = np.empty(len(obj.data.vertices) * 4, np.float32)
        obj.data.color_attributes[attribute].data.foreach_get("color", values)
        sides.append(values.reshape(-1, 4)[:, :3])
        obj.data.flip_normals()
    luminance = [s @ np.array([0.2126, 0.7152, 0.0722], np.float32) for s in sides]
    return np.where((luminance[0] >= luminance[1])[:, None], sides[0], sides[1])


def main() -> None:
    job = json.load(open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8"))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    device = use_gpu(scene)
    scene.cycles.samples = int(job["samples"])
    world = bpy.data.worlds.new("bake")
    world.use_nodes = True
    background = world.node_tree.nodes["Background"]
    background.inputs["Color"].default_value = (1, 1, 1, 1)  # the default is a dark gray
    background.inputs["Strength"].default_value = float(job["world"])
    world.light_settings.distance = float(job["ao_distance"])
    scene.world = world
    for index, spec in enumerate(job["lights"]):
        data = bpy.data.lights.new(f"area_{index}", "AREA")
        data.shape = "RECTANGLE"
        data.size, data.size_y = spec["size"]
        data.energy = spec["power"]
        light = bpy.data.objects.new(f"area_{index}", data)
        light.location = spec["location"]
        light.rotation_euler = spec["rotation"]
        scene.collection.objects.link(light)
    print(f"bake: {len(job['parts'])} parts, {device}, {job['samples']} samples", flush=True)

    parts = []
    for part in job["parts"]:
        bpy.ops.wm.ply_import(filepath=part["ply"], forward_axis="Y", up_axis="Z",
                              merge_verts=False, import_colors="SRGB")
        obj = bpy.context.view_layer.objects.active
        if len(obj.data.vertices) != part["vertices"]:
            raise RuntimeError(f"{part['ply']}: Blender read {len(obj.data.vertices)} vertices, "
                               f"expected {part['vertices']}")
        vertex_color_material(obj, f"mat_{len(parts)}")
        for name in ("AO", "LIGHT"):
            obj.data.color_attributes.new(name, "FLOAT_COLOR", "POINT")
        parts.append((obj, part))

    for obj, part in parts:
        bpy.ops.object.select_all(action="DESELECT")
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        ao = bake_both_sides(obj, "AO", "AO")
        light = bake_both_sides(obj, "LIGHT", "DIFFUSE", pass_filter={"DIRECT", "INDIRECT"})
        np.save(part["out"] + "_ao.npy", ao[:, 0])
        np.save(part["out"] + "_light.npy", light)
        print(f"bake: {obj.name} {len(obj.data.vertices):,} vertices", flush=True)


main()
