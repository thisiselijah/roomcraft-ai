#!/usr/bin/env python3
"""Bake Blender (Cycles) lighting into the web-ui's display meshes.

For each display GLB (scripts/build_meshes.py), all its meshes are baked
together, so parts occlude and light each other, and two per-vertex attributes
are added; the vertex colors themselves are left as they are:

  _LIGHT  diffuse lighting (direct + bounced, soft shadows), RGB, scaled so its
          mean luminance is 1: the web-ui multiplies the colors by it, so the
          average brightness matches the points
  _AO     ambient occlusion (1 = open), the fallback when lighting is off

Rooms (scene/*/*.mesh.glb, Z-up) get a large area light under the ceiling and a
little ambient light; objects (object/*/mesh.glb, Y-up) a soft light from
above in an evenly lit world.

    module_c/.venv/bin/python scripts/bake_lighting.py --all
    module_c/.venv/bin/python scripts/bake_lighting.py scene/module_c_demo/module_c_demo.mesh.glb

Blender: MODULE_C_BLENDER / BLENDER_BIN, /Applications/Blender.app, or `blender`
on PATH. A GPU (Metal, CUDA, OptiX) is used when Blender finds one; the first
run compiles its kernels (minutes), later ones take seconds per mesh.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import trimesh
from scipy import sparse

ROOT = Path(__file__).resolve().parents[1]
BLENDER_SCRIPT = Path(__file__).resolve().with_name("blender_bake.py")
LUMA = np.array([0.2126, 0.7152, 0.0722])
MAX_LIGHT = 2.5
# Luminance is raised to this power (keeping its hue) before normalizing: softer
# contrast between the brightest walls and the shadows under furniture.
CONTRAST = 0.6


def find_blender() -> str:
    for candidate in (os.environ.get("MODULE_C_BLENDER"), os.environ.get("BLENDER_BIN"),
                      "/Applications/Blender.app/Contents/MacOS/Blender", shutil.which("blender")):
        if candidate and Path(candidate).is_file():
            return candidate
    sys.exit("Blender not found: install it (macOS: brew install --cask blender) or set BLENDER_BIN")


def all_meshes() -> list[Path]:
    return sorted((ROOT / "scene").glob("*/*.mesh.glb")) + sorted((ROOT / "object").glob("*/mesh.glb"))


def lighting(vertices: np.ndarray, room: bool) -> tuple[list[dict], float]:
    """Area lights and world strength, in the mesh's frame (rooms Z-up, objects Y-up)."""
    up = 2 if room else 1
    across = [a for a in range(3) if a != up]
    lo, hi = np.percentile(vertices, 2, axis=0), np.percentile(vertices, 98, axis=0)
    center = (lo + hi) / 2
    size = [max(float(hi[a] - lo[a]), 0.1) for a in across]
    location = center.copy()
    if room:
        # A ceiling panel: most of the light comes from above, as in a lit room.
        location[up] = lo[up] + 0.9 * (hi[up] - lo[up])
        light = {"size": [0.6 * s for s in size], "rotation": [0, 0, 0]}
        world = 0.4
    else:
        location[up] = hi[up] + max(size)
        light = {"size": [1.5 * s for s in size], "rotation": [-math.pi / 2, 0, 0]}
        world = 1.0
    area = light["size"][0] * light["size"][1]
    # Objects are mostly lit by the even world light, with a mild key on top.
    light.update(location=location.tolist(), power=(150.0 if room else 20.0) * area)
    return [light], world


def smooth(values: np.ndarray, faces: np.ndarray, iterations: int = 2) -> np.ndarray:
    """Averages each vertex with its neighbors (per-vertex Monte Carlo noise)."""
    n = len(values)
    edges = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    adjacency = sparse.coo_matrix((np.ones(len(edges)), (edges[:, 0], edges[:, 1])), shape=(n, n))
    adjacency = ((adjacency + adjacency.T) > 0).astype(np.float64) + sparse.identity(n)
    weights = sparse.diags(1 / np.asarray(adjacency.sum(1)).ravel()) @ adjacency
    for _ in range(iterations):
        values = weights @ values
    return values


def bake(path: Path, blender: str, samples: int) -> None:
    start = time.time()
    # process=False keeps vertex order and colors exactly as written.
    scene = trimesh.load(path, force="scene", process=False)
    room = path.name.endswith(".mesh.glb")
    with tempfile.TemporaryDirectory(prefix="bake_") as tmp:
        tmp = Path(tmp)
        parts, world_vertices = [], []
        for index, node in enumerate(scene.graph.nodes_geometry):
            transform, geom_name = scene.graph[node]
            mesh = scene.geometry[geom_name]
            if not isinstance(mesh, trimesh.Trimesh) or not len(mesh.faces):
                continue
            vertices = trimesh.transform_points(mesh.vertices, transform)
            visual = mesh.visual if mesh.visual.kind == "vertex" else mesh.visual.to_color()
            colors = visual.vertex_colors if visual.kind == "vertex" else None
            world = trimesh.Trimesh(vertices, mesh.faces, vertex_colors=colors, process=False)
            ply = tmp / f"part_{index}.ply"
            ply.write_bytes(trimesh.exchange.ply.export_ply(world, encoding="binary", include_attributes=False))
            parts.append({"ply": str(ply), "out": str(tmp / f"part_{index}"),
                          "vertices": len(mesh.vertices), "geometry": geom_name})
            world_vertices.append(vertices)
        everything = np.concatenate(world_vertices)
        extent = float(np.ptp(everything, axis=0).max())
        lights, world = lighting(everything, room)
        job = tmp / "job.json"
        job.write_text(json.dumps({
            "samples": samples, "world": world, "lights": lights, "parts": parts,
            # Rooms: contact shadows within ~half a meter; objects: a fraction of their size.
            "ao_distance": float(np.clip(extent * 0.15, 0.05, 0.6)),
        }), encoding="utf-8")
        run = subprocess.run([blender, "-b", "--factory-startup", "--python", str(BLENDER_SCRIPT), "--", str(job)],
                             capture_output=True, text=True)
        outputs = [Path(p["out"] + suffix) for p in parts for suffix in ("_ao.npy", "_light.npy")]
        if run.returncode != 0 or not all(o.is_file() for o in outputs):
            tail = "\n".join((run.stdout + run.stderr).strip().splitlines()[-15:])
            raise RuntimeError(f"Blender bake failed:\n{tail}")
        device = next((line.split(", ")[1] for line in run.stdout.splitlines() if line.startswith("bake:")), "?")

        ao = {p["geometry"]: np.clip(np.load(p["out"] + "_ao.npy"), 0, 1) for p in parts}
        light = {p["geometry"]: smooth(np.load(p["out"] + "_light.npy").astype(np.float64),
                                       scene.geometry[p["geometry"]].faces) for p in parts}
    # Scanned surfaces are bumpy, which darkens even open areas a little: the
    # 90th percentile counts as fully open.
    open_level = max(float(np.percentile(np.concatenate(list(ao.values())), 90)), 1e-3)
    for name, values in light.items():
        lum = np.maximum(values @ LUMA, 1e-6)
        light[name] = values * (lum ** (CONTRAST - 1))[:, None]
    mean_light = max(float(np.concatenate([v @ LUMA for v in light.values()]).mean()), 1e-6)
    for name in ao:
        geometry = scene.geometry[name]
        geometry.vertex_attributes["_AO"] = np.clip(ao[name] / open_level, 0, 1).astype(np.float32)
        geometry.vertex_attributes["_LIGHT"] = np.clip(light[name] / mean_light, 0, MAX_LIGHT).astype(np.float32)
    path.write_bytes(scene.export(file_type="glb", include_normals=True))
    lum = np.concatenate([scene.geometry[n].vertex_attributes["_LIGHT"] @ LUMA for n in ao])
    print(f"{path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}: {len(lum):,} vertices, "
          f"light p10/p50/p90 {np.percentile(lum, 10):.2f}/{np.median(lum):.2f}/{np.percentile(lum, 90):.2f}, "
          f"{device}  ({time.time() - start:.0f} s)", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("glb", nargs="*", type=Path, help="display GLBs to bake")
    parser.add_argument("--all", action="store_true", help="every scene/*/*.mesh.glb and object/*/mesh.glb")
    parser.add_argument("--samples", type=int, default=128, help="rays per vertex (default 128)")
    args = parser.parse_args()
    paths = [p.resolve() for p in args.glb] + (all_meshes() if args.all else [])
    if not paths:
        parser.error("name GLBs or pass --all")
    blender = find_blender()
    failed = []
    for path in dict.fromkeys(paths):
        try:
            bake(path, blender, args.samples)
        except Exception as exc:  # keep going; report at the end
            failed.append(path.name)
            print(f"{path}: {exc}", file=sys.stderr)
    if failed:
        sys.exit(f"failed: {', '.join(failed)}")


if __name__ == "__main__":
    main()
