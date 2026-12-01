"""End-to-end tests: real Module B templates, a stand-in SF3D runner, real merges.

The multi-object route needs the real SF3D and YOLO weights; it is exercised
by test_multi_object_real, which is skipped unless MODULE_B_REAL_SF3D=1.
"""

import importlib
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from plyfile import PlyData

ROOT = Path(__file__).resolve().parents[2]
WARDROBE_PHOTO = ROOT / "object/07_white_wardrobe_hard_surface/input.webp"
BED_PHOTO = ROOT / "object/06_white_bed_hard_surface/input.webp"
TABLE_SET_PHOTO = ROOT / "object/02_table_and_4_chairs/input.webp"

# Stands in for SF3D's run.py: writes a box as <out>/0/mesh.glb.
FAKE_SF3D = """\
import argparse
from pathlib import Path
import trimesh
p = argparse.ArgumentParser()
p.add_argument("image")
for flag in ("--output-dir", "--foreground-ratio", "--texture-resolution", "--remesh_option",
             "--target_vertex_count", "--device"):
    p.add_argument(flag)
a = p.parse_args()
target = Path(a.output_dir) / "0"
target.mkdir(parents=True, exist_ok=True)
mesh = trimesh.creation.box(extents=(1.0, 0.6, 0.8))
mesh.visual.vertex_colors = [200, 120, 60, 255]
mesh.export(target / "mesh.glb")
"""

REAL = os.environ.get("MODULE_B_REAL_SF3D") == "1"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    tools = tmp_path_factory.mktemp("sf3d")
    scenes = tmp_path_factory.mktemp("scenes")
    # A tiny room in the Module A frame (Z-up), with a field Module B doesn't know.
    room = scenes / "test_room"
    room.mkdir()
    xyz = np.random.default_rng(0).uniform(-1, 1, (500, 3))
    data = np.empty(500, dtype=[("x", "<f4"), ("y", "<f4"), ("z", "<f4"),
                                ("red", "u1"), ("green", "u1"), ("blue", "u1"), ("inferred", "u1")])
    for i, k in enumerate("xyz"):
        data[k] = xyz[:, i]
    for k in ("red", "green", "blue"):
        data[k] = 128
    data["inferred"] = 0
    from plyfile import PlyElement
    PlyData([PlyElement.describe(data, "vertex")]).write(str(room / "test_room.ply"))

    if not REAL:
        (tools / "run.py").write_text(FAKE_SF3D, encoding="utf-8")
        os.environ["MODULE_B_SF3D_RUNNER"] = str(tools / "run.py")
        os.environ["MODULE_B_SF3D_PYTHON"] = sys.executable
    os.environ["MODULE_B_DATA_DIR"] = str(tmp_path_factory.mktemp("data"))
    os.environ["MODULE_B_SCENE_DIR"] = str(scenes)
    os.environ["MODULE_B_DEVICE"] = "mps"
    os.environ.pop("MODULE_B_TOKEN", None)
    sys.modules.pop("app", None)
    app = importlib.import_module("app")
    with TestClient(app.app) as c:
        yield c


def wait(client, item_id, timeout=900):
    deadline = time.time() + timeout
    while time.time() < deadline:
        item = client.get(f"/furniture/{item_id}").json()
        if item["status"] in ("succeeded", "failed"):
            return item
        time.sleep(0.2)
    raise AssertionError("job did not finish")


def post(client, photo=WARDROBE_PHOTO, **form):
    data = {"width_m": "1.18", "height_m": "1.76", "depth_m": "0.55", **form}
    data = {k: v for k, v in data.items() if v is not None}
    with photo.open("rb") as f:
        return client.post("/furniture", data=data, files={"image": (photo.name, f, "image/webp")})


def ply_of(client, item, path=None):
    r = client.get(f"/furniture/{item['id']}/files/{path or item['ply']}")
    assert r.status_code == 200
    return r.content


def vertices(content):
    import io
    return PlyData.read(io.BytesIO(content))["vertex"].data


def assert_display_mesh(client, item):
    """The display GLB: one object_<id> node per part, in the PLY's frame (bounds within 1 cm)."""
    import io
    import trimesh
    assert item["mesh"], "item has no display mesh"
    r = client.get(f"/furniture/{item['id']}/files/{item['mesh']}")
    assert r.status_code == 200
    scene = trimesh.load(io.BytesIO(r.content), file_type="glb", force="scene")
    nodes = set(scene.graph.nodes)
    assert {f"object_{p['object_id']}" for p in item["parts"]} <= nodes
    assert scene.bounds[0] == pytest.approx(item["aabb_min"], abs=0.01)
    assert scene.bounds[1] == pytest.approx(item["aabb_max"], abs=0.01)


# --- Templates ------------------------------------------------------------------------


def test_five_drawer_cabinet(client):
    """The documented case: 36 x 70 x 58 cm, 50,000 points, body + 5 drawers."""
    r = post(client, type="drawer_cabinet", width_m="0.36", height_m="0.70", depth_m="0.58",
             drawer_count="5", points="50000")
    assert r.status_code == 202, r.text
    item = wait(client, r.json()["id"])
    assert item["status"] == "succeeded", item["error"]
    assert item["point_count"] == 50_000
    assert len(item["parts"]) == 6
    v = vertices(ply_of(client, item))
    assert sorted(np.unique(v["object_id"]).tolist()) == [p["object_id"] for p in item["parts"]] == [1, 2, 3, 4, 5, 6]
    assert {"x", "y", "z", "nx", "ny", "nz", "red", "green", "blue", "alpha", "object_id"} <= set(v.dtype.names)
    size = np.subtract(item["aabb_max"], item["aabb_min"])
    assert size[1] == pytest.approx(0.70, abs=1e-3)  # height, Y-up
    assert_display_mesh(client, item)
    assert item["preview"] and client.get(f"/furniture/{item['id']}/files/{item['preview']}").status_code == 200


def test_bed_parts_and_template_options(client):
    r = post(client, photo=BED_PHOTO, type="bed", width_m="1.66", height_m="0.68", depth_m="2.07",
             mattress_width_m="1.60", mattress_thickness_m="0.20", mattress_length_m="2.00",
             drawer_open_m="0.5", points="20000")
    item = wait(client, r.json()["id"])
    assert item["status"] == "succeeded", item["error"]
    assert [p["name"] for p in item["parts"]] == ["bed_frame", "mattress", "drawer_closed", "drawer_open"]
    assert_display_mesh(client, item)
    log = (Path(os.environ["MODULE_B_DATA_DIR"]) / item["id"] / "job.log").read_text()
    assert "--mattress-dimensions-m 1.6 0.2 2.0" in log and "--drawer-open-m 0.5" in log


def test_classify_dry_run(client):
    with WARDROBE_PHOTO.open("rb") as f:
        r = client.post("/classify", data={"width_m": "1.18", "height_m": "1.76", "depth_m": "0.55"},
                        files={"image": ("w.webp", f, "image/webp")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["selected_type"] == "wardrobe" and 0 < body["selection_confidence"] <= 1
    assert body["selection_explanation"]


def test_rejects_bad_input(client):
    assert post(client, type="sofa").status_code == 422
    assert post(client, width_m="0").status_code == 422
    assert post(client, type="desk", width_m=None, height_m=None, depth_m=None).status_code == 422
    assert post(client, method="sf3d", width_m="0.5", height_m=None, depth_m=None).status_code == 422
    r = client.post("/furniture", data={"width_m": "1", "height_m": "1", "depth_m": "1"},
                    files={"image": ("x.txt", b"hello", "text/plain")})
    assert r.status_code == 415


def test_file_access_is_confined(client):
    item = wait(client, post(client, type="wardrobe", points="5000").json()["id"])
    assert client.get(f"/furniture/{item['id']}/files/../item.json").status_code == 404
    assert client.get(f"/furniture/{item['id']}/files/%2e%2e/%2e%2e/app.py").status_code == 404
    assert client.get("/furniture/not-an-id").status_code == 404
    assert client.delete(f"/furniture/{item['id']}").status_code == 204
    assert client.get(f"/furniture/{item['id']}").status_code == 404


# --- SF3D -------------------------------------------------------------------------------


@pytest.mark.skipif(REAL, reason="stand-in runner only")
def test_sf3d_options_reach_the_pipeline(client):
    r = post(client, method="sf3d", category="Decor", points="3000", width_m="0.5", height_m="0.4",
             depth_m="0.3", texture_resolution="512", foreground_ratio="0.7", remesh="quad",
             target_vertex_count="2000", prepare_rgba="true")
    item = wait(client, r.json()["id"])
    assert item["status"] == "succeeded", item["error"]
    assert item["method"] == "sf3d" and item["device"] == "mps" and item["metric"] is True
    assert item["input_used"] == "input_prepared.png" and item["glb"]
    log = (Path(os.environ["MODULE_B_DATA_DIR"]) / item["id"] / "job.log").read_text()
    for flag in ("--device mps", "--texture-resolution 512", "--foreground-ratio 0.7",
                 "--remesh_option quad", "--target_vertex_count 2000", "prepare_rgba_input.py"):
        assert flag in log
    assert np.subtract(item["aabb_max"], item["aabb_min"]) == pytest.approx([0.5, 0.4, 0.3], abs=1e-3)


@pytest.mark.skipif(REAL, reason="stand-in runner only")
def test_sf3d_calibrate_after_the_fact(client):
    item = wait(client, post(client, method="sf3d", width_m=None, height_m=None, depth_m=None).json()["id"])
    assert item["status"] == "succeeded", item["error"]
    assert item["metric"] is False and item["dimensions_m"] is None
    assert_display_mesh(client, item)
    r = client.post(f"/furniture/{item['id']}/calibrate", json={"size": [0.9, 0.5, 0.4]})
    assert r.status_code == 200, r.text
    calibrated = r.json()
    assert calibrated["metric"] is True and calibrated["version"] == 1 and calibrated["ply"] != item["ply"]
    assert np.subtract(calibrated["aabb_max"], calibrated["aabb_min"]) == pytest.approx([0.9, 0.5, 0.4], abs=1e-3)
    assert b"module_b_metric_local" in ply_of(client, calibrated)[:300]
    assert calibrated["mesh"] != item["mesh"]
    assert_display_mesh(client, calibrated)


# --- Export (merge_with_module_a.py) ---------------------------------------------------------


def test_export_merges_furniture_into_the_room(client):
    cabinet = wait(client, post(client, type="drawer_cabinet", width_m="0.36", height_m="0.70",
                                depth_m="0.58", drawer_count="5", points="6000").json()["id"])
    # Y-up item -> Z-up room, moved to (1, 2, 0).
    to_room = [1, 0, 0, 1,
               0, 0, -1, 2,
               0, 1, 0, 0,
               0, 0, 0, 1]
    r = client.post("/exports", json={"scene": "test_room", "objects": [
        {"source": "generated", "item": cabinet["id"], "matrix": to_room, "label": "cabinet"},
        {"source": "generated", "item": cabinet["id"], "object_id": 2, "matrix": to_room, "label": "drawer"},
        {"source": "bundled", "item": "07_white_wardrobe_hard_surface", "matrix": to_room},
    ]})
    assert r.status_code == 200, r.text
    body = r.json()
    merged = client.get(f"/exports/{body['id']}/files/{body['ply']}")
    assert merged.status_code == 200
    v = vertices(merged.content)
    ids = np.asarray(v["object_id"])
    assert set(np.unique(ids).tolist()) == {0, 1, 2, 3}  # room = 0, then one id per object
    assert (ids == 0).sum() == 500
    cab = v[ids == 1]
    assert float(np.min(cab["z"])) == pytest.approx(0.0, abs=1e-3)  # item base on the room floor
    assert float(np.max(cab["z"])) == pytest.approx(0.70, abs=1e-3)
    assert float(np.mean(cab["x"])) == pytest.approx(1.0, abs=0.05)
    manifest = client.get(f"/exports/{body['id']}/files/scene_manifest.json").json()
    assert [o["object_id"] for o in manifest["objects"]] == [1, 2, 3]
    assert manifest["objects"][1]["source_object_id"] == 2
    assert client.post("/exports", json={"scene": "nope", "objects": [
        {"source": "bundled", "item": "07_white_wardrobe_hard_surface", "matrix": to_room}]}).status_code == 404
    assert client.post("/exports", json={"scene": "test_room", "objects": [
        {"source": "bundled", "item": "../etc", "matrix": to_room}]}).status_code == 422


# --- Multi-object (real SF3D + YOLO11) -----------------------------------------------------------


@pytest.mark.skipif(not REAL, reason="set MODULE_B_REAL_SF3D=1 to run SF3D and YOLO11")
def test_multi_object_real(client):
    r = post(client, photo=TABLE_SET_PHOTO, method="multi", width_m=None, height_m=None, depth_m=None,
             reuse_class_prototypes="true", points="20000",
             table_width_m="1.40", table_height_m="0.74", table_depth_m="0.78",
             chair_width_m="0.46", chair_height_m="0.80", chair_depth_m="0.51")
    assert r.status_code == 202, r.text
    item = wait(client, r.json()["id"], timeout=1800)
    assert item["status"] == "succeeded", item["error"]
    labels = [p["label"] for p in item["parts"]]
    assert "table" in labels and "chair" in labels
    assert item["metric"] is True
    ids = [p["object_id"] for p in item["parts"]]
    assert len(set(ids)) == len(ids)
    v = vertices(ply_of(client, item))
    assert sorted(np.unique(v["object_id"]).tolist()) == sorted(ids)
    table = next(p for p in item["parts"] if p["label"] == "table")
    # Points sample the calibrated mesh, so the cloud's box is a hair inside it.
    assert table["size"] == pytest.approx([1.40, 0.74, 0.78], rel=0.01)
    print("multi parts:", [(p["name"], p["object_id"], round(p["confidence"], 2)) for p in item["parts"]])
    assert item["segmentation_preview"]
    assert_display_mesh(client, item)
    json.dumps(item)
