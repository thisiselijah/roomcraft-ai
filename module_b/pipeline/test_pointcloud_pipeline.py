#!/usr/bin/env python3
"""End-to-end integration test for the Module A/B point-cloud pipeline."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import trimesh
from PIL import Image, ImageDraw
from plyfile import PlyData


PROJECT_DIR = Path(__file__).resolve().parent
CONVERT = PROJECT_DIR / "convert_mesh_to_pointcloud.py"
MERGE = PROJECT_DIR / "merge_with_module_a.py"
IMAGE_PIPELINE = PROJECT_DIR / "image_to_pointcloud.py"
PARAMETRIC_PIPELINE = PROJECT_DIR / "build_parametric_furniture.py"


def run_command(*arguments: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            [sys.executable, *arguments],
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        raise AssertionError(
            f"command failed: {exc.cmd}\nstdout:\n{exc.stdout}\nstderr:\n{exc.stderr}"
        ) from exc


class PointCloudPipelineTest(unittest.TestCase):
    def test_unified_parametric_entrypoint_routes_and_builds(self) -> None:
        with tempfile.TemporaryDirectory(prefix="module_b_parametric_test_") as temp:
            work = Path(temp)
            input_png = work / "product.png"
            output_dir = work / "shelf"
            Image.new("RGB", (256, 256), (245, 245, 245)).save(input_png)

            automatic = run_command(
                str(PARAMETRIC_PIPELINE), str(input_png),
                "--dimensions-m", "1.66", "0.68", "2.07",
                "--output-dir", str(work / "bed_dry_run"),
                "--dry-run",
            )
            self.assertIn("Selected template: bed", automatic.stdout)

            generated = run_command(
                str(PARAMETRIC_PIPELINE), str(input_png),
                "--type", "shelf",
                "--dimensions-m", "0.54", "0.71", "0.18",
                "--output-dir", str(output_dir),
                "--points", "1000",
            )
            self.assertIn("Selected template: shelf", generated.stdout)
            output_ply = output_dir / "shelf_complete.ply"
            self.assertTrue(output_ply.is_file())
            self.assertEqual(len(PlyData.read(output_ply)["vertex"].data), 1000)
            dispatch = json.loads(
                (output_dir / "parametric_dispatch.json").read_text(encoding="utf-8")
            )
            self.assertEqual(dispatch["selected_type"], "shelf")
            self.assertEqual(dispatch["selection_method"], "explicit")

            drawer_image = work / "five_drawer.png"
            synthetic = Image.new("RGB", (256, 256), (250, 250, 250))
            draw = ImageDraw.Draw(synthetic)
            draw.rectangle((70, 18, 186, 238), fill=(220, 220, 216), outline=(120, 120, 118), width=2)
            for index in range(1, 5):
                y = 18 + index * 44
                draw.line((70, y, 186, y), fill=(110, 110, 108), width=2)
            for index in range(5):
                y = 32 + index * 44
                draw.rounded_rectangle((111, y, 145, y + 10), radius=5, fill=(30, 30, 30))
            synthetic.save(drawer_image)
            drawer_auto = run_command(
                str(PARAMETRIC_PIPELINE), str(drawer_image),
                "--dimensions-m", "0.36", "0.70", "0.58",
                "--drawer-count", "5",
                "--output-dir", str(work / "drawer_dry_run"),
                "--dry-run",
            )
            self.assertIn("Selected template: drawer_cabinet", drawer_auto.stdout)

    def test_generic_parametric_library_exports_movable_parts(self) -> None:
        with tempfile.TemporaryDirectory(prefix="module_b_template_library_test_") as temp:
            work = Path(temp)
            input_png = work / "drawer_cabinet.png"
            output_dir = work / "result"
            Image.new("RGB", (256, 256), (235, 235, 230)).save(input_png)
            generated = run_command(
                str(PARAMETRIC_PIPELINE), str(input_png),
                "--type", "drawer_cabinet",
                "--dimensions-m", "0.80", "1.00", "0.45",
                "--drawer-count", "3",
                "--points", "1000",
                "--output-dir", str(output_dir),
            )
            self.assertIn("Selected template: drawer_cabinet", generated.stdout)
            output_ply = output_dir / "drawer_cabinet_complete.ply"
            vertices = PlyData.read(output_ply)["vertex"].data
            self.assertEqual(len(vertices), 1000)
            self.assertEqual(set(np.unique(vertices["object_id"]).tolist()), {1, 2, 3, 4})
            manifest = json.loads(
                (output_dir / "scene_manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(manifest["furniture_type"], "drawer_cabinet")
            self.assertEqual(len(manifest["objects"]), 4)

    def test_optional_real_dimensions_scale_and_ground_object(self) -> None:
        with tempfile.TemporaryDirectory(prefix="module_b_dimensions_test_") as temp:
            work = Path(temp)
            mesh_path = work / "cabinet.glb"
            output_ply = work / "cabinet_metric.ply"
            trimesh.creation.box(extents=(1.0, 2.0, 4.0)).export(mesh_path)

            run_command(
                str(CONVERT), str(mesh_path), str(output_ply),
                "--points", "8000",
                "--dimensions-m", "1.2", "2.0", "0.6",
                "--seed", "7",
            )
            vertices = PlyData.read(output_ply)["vertex"].data
            points = np.column_stack(
                [vertices["x"], vertices["y"], vertices["z"]]
            )
            np.testing.assert_allclose(points.min(axis=0), [-0.6, 0.0, -0.3], atol=0.03)
            np.testing.assert_allclose(points.max(axis=0), [0.6, 2.0, 0.3], atol=0.03)

            metadata = json.loads(
                output_ply.with_suffix(".ply.json").read_text(encoding="utf-8")
            )
            self.assertEqual(metadata["coordinate_frame"], "module_b_metric_local")
            self.assertEqual(metadata["units"], "meter")
            self.assertEqual(metadata["requested_dimensions_xyz_m"], [1.2, 2.0, 0.6])

    def test_glb_to_transformed_ply_and_scene_merge(self) -> None:
        with tempfile.TemporaryDirectory(prefix="module_b_pointcloud_test_") as temp:
            work = Path(temp)
            mesh_path = work / "chair.glb"
            transform_path = work / "transform.json"
            object_ply = work / "chair.ply"
            scene_ply = work / "complete_scene.ply"

            mesh = trimesh.creation.box(extents=(1.0, 2.0, 3.0))
            mesh.visual.vertex_colors = [255, 0, 0, 255]
            mesh.export(mesh_path)
            transform_path.write_text(
                json.dumps(
                    {
                        "scale": 2.0,
                        "rotation": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                        "translation": [1.0, 2.0, 3.0],
                    }
                ),
                encoding="utf-8",
            )

            converted = run_command(
                str(CONVERT),
                str(mesh_path),
                str(object_ply),
                "--points", "4000",
                "--transform", str(transform_path),
                "--object-id", "3",
                "--seed", "42",
                "--mesh-out", str(work / "chair_display.glb"),
            )
            self.assertIn("Wrote 4,000 points", converted.stdout)

            # The display mesh gets the same transform, under one object_<id> node.
            display = trimesh.load(work / "chair_display.glb", force="scene")
            self.assertIn("object_3", display.graph.nodes)
            np.testing.assert_allclose(display.bounds, [[0, 0, 0], [2, 4, 6]], atol=1e-5)

            vertices = PlyData.read(object_ply)["vertex"].data
            self.assertEqual(len(vertices), 4000)
            self.assertEqual(set(np.unique(vertices["object_id"]).tolist()), {3})
            self.assertTrue(np.all(vertices["red"] == 255))
            self.assertTrue(np.all(vertices["green"] == 0))
            self.assertTrue(np.all(vertices["blue"] == 0))

            points = np.column_stack([vertices["x"], vertices["y"], vertices["z"]])
            # Unit box bounds after scale=2 and translation=(1, 2, 3).
            np.testing.assert_allclose(points.min(axis=0), [0, 0, 0], atol=0.03)
            np.testing.assert_allclose(points.max(axis=0), [2, 4, 6], atol=0.03)
            normal_lengths = np.linalg.norm(
                np.column_stack([vertices["nx"], vertices["ny"], vertices["nz"]]), axis=1
            )
            np.testing.assert_allclose(normal_lengths, 1.0, atol=1e-6)

            metadata = json.loads(
                object_ply.with_suffix(".ply.json").read_text(encoding="utf-8")
            )
            self.assertEqual(metadata["point_count"], 4000)
            self.assertEqual(metadata["coordinate_frame"], "module_a_room")
            self.assertEqual(metadata["units"], "meter")

            # Reuse the cloud as a synthetic Module A room. The merger must
            # relabel its points as background (0), while keeping object ID 3.
            merged = run_command(
                str(MERGE),
                "--room", str(object_ply),
                "--objects", str(object_ply),
                "--output", str(scene_ply),
            )
            self.assertIn("Wrote 8,000 points", merged.stdout)

            scene_vertices = PlyData.read(scene_ply)["vertex"].data
            ids, counts = np.unique(scene_vertices["object_id"], return_counts=True)
            self.assertEqual(dict(zip(ids.tolist(), counts.tolist())), {0: 4000, 3: 4000})

            scene_metadata = json.loads(
                scene_ply.with_suffix(".ply.json").read_text(encoding="utf-8")
            )
            self.assertEqual(scene_metadata["point_count"], 8000)
            self.assertEqual(len(scene_metadata["sources"]), 2)

    def test_png_user_entrypoint_with_compatible_runner(self) -> None:
        with tempfile.TemporaryDirectory(prefix="module_b_image_test_") as temp:
            work = Path(temp)
            input_png = work / "blue chair.png"
            fake_runner = work / "fake_sf3d.py"
            output_dir = work / "results"
            Image.new("RGB", (512, 512), (240, 240, 240)).save(input_png)
            fake_runner.write_text(
                """\
import argparse
from pathlib import Path
import trimesh

p = argparse.ArgumentParser()
p.add_argument("image")
p.add_argument("--output-dir", required=True)
p.add_argument("--foreground-ratio")
p.add_argument("--texture-resolution")
p.add_argument("--remesh_option")
p.add_argument("--target_vertex_count")
p.add_argument("--device")
a = p.parse_args()
target = Path(a.output_dir) / "0"
target.mkdir(parents=True, exist_ok=True)
mesh = trimesh.creation.box(extents=(1, 1, 1))
mesh.visual.vertex_colors = [20, 80, 220, 255]
mesh.export(target / "mesh.glb")
""",
                encoding="utf-8",
            )
            result = run_command(
                str(IMAGE_PIPELINE), str(input_png),
                "--output-dir", str(output_dir),
                "--sf3d-runner", str(fake_runner),
                "--sf3d-python", sys.executable,
                "--points", "2500",
                "--object-id", "9",
            )
            self.assertIn("Done", result.stdout)
            result_dir = output_dir / "blue_chair"
            self.assertTrue((result_dir / "blue_chair.glb").is_file())
            output_ply = result_dir / "blue_chair.ply"
            self.assertTrue(output_ply.is_file())
            vertex = PlyData.read(output_ply)["vertex"].data
            self.assertEqual(len(vertex), 2500)
            self.assertEqual(set(np.unique(vertex["object_id"]).tolist()), {9})

    def test_webp_user_entrypoint_with_compatible_runner(self) -> None:
        with tempfile.TemporaryDirectory(prefix="module_b_webp_test_") as temp:
            work = Path(temp)
            input_webp = work / "white chair.webp"
            fake_runner = work / "fake_sf3d.py"
            output_dir = work / "results"
            Image.new("RGB", (512, 512), (250, 250, 250)).save(
                input_webp, format="WEBP"
            )
            fake_runner.write_text(
                """\
import argparse
from pathlib import Path
import trimesh

p = argparse.ArgumentParser()
p.add_argument("image")
p.add_argument("--output-dir", required=True)
p.add_argument("--foreground-ratio")
p.add_argument("--texture-resolution")
p.add_argument("--remesh_option")
p.add_argument("--target_vertex_count")
p.add_argument("--device")
a = p.parse_args()
target = Path(a.output_dir) / "0"
target.mkdir(parents=True, exist_ok=True)
mesh = trimesh.creation.box(extents=(1, 1, 1))
mesh.visual.vertex_colors = [220, 180, 120, 255]
mesh.export(target / "mesh.glb")
""",
                encoding="utf-8",
            )
            result = run_command(
                str(IMAGE_PIPELINE), str(input_webp),
                "--output-dir", str(output_dir),
                "--sf3d-runner", str(fake_runner),
                "--sf3d-python", sys.executable,
                "--points", "1000",
            )
            self.assertIn("WEBP", result.stdout)
            result_dir = output_dir / "white_chair"
            self.assertTrue((result_dir / "white_chair.glb").is_file())
            output_ply = result_dir / "white_chair.ply"
            self.assertEqual(len(PlyData.read(output_ply)["vertex"].data), 1000)
            metadata = json.loads(
                output_ply.with_suffix(".ply.json").read_text(encoding="utf-8")
            )
            self.assertEqual(metadata["coordinate_frame"], "module_b_object_local")
            self.assertEqual(metadata["units"], "normalized")


if __name__ == "__main__":
    unittest.main(verbosity=2)
