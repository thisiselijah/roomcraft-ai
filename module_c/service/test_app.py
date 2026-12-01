"""End-to-end tests for the Module C service.

CPU-only tests always run: rooms from a SpatialLM layout, custom assets,
capability reporting. Placement tests need the language model (llama-server on
LLAMA_SERVER_URL) and are skipped without it. SpatialLM rooms and Blender
renders need CUDA / Blender: set MODULE_C_TEST_GPU=1 on such a machine.
"""

import importlib
import io
import os
import shutil
import sys
import time
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from plyfile import PlyData, PlyElement

MODULE_DIR = Path(__file__).resolve().parents[1]
EXAMPLE = MODULE_DIR / "examples/room"
GPU = os.environ.get("MODULE_C_TEST_GPU") == "1"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    if not (EXAMPLE / "points/room_filled.ply").is_file():
        pytest.skip("examples/room/points/room_filled.ply is missing (point clouds are not in git)")
    scenes = tmp_path_factory.mktemp("scenes")
    (scenes / "test_room").mkdir()
    shutil.copyfile(EXAMPLE / "points/room_filled.ply", scenes / "test_room/test_room.ply")
    os.environ["MODULE_C_DATA_DIR"] = str(tmp_path_factory.mktemp("data"))
    os.environ["MODULE_C_SCENE_DIR"] = str(scenes)
    os.environ.pop("MODULE_C_TOKEN", None)
    sys.modules.pop("app", None)
    app = importlib.import_module("app")
    with TestClient(app.app) as c:
        yield c


@pytest.fixture(scope="module")
def llm(client):
    if not client.get("/health").json()["ok"]:
        pytest.skip("the language model (llama-server) is not running")


def wait(client, url, timeout=600):
    deadline = time.time() + timeout
    while time.time() < deadline:
        body = client.get(url).json()
        if body["status"] in ("succeeded", "failed"):
            return body
        time.sleep(0.5)
    raise AssertionError(f"{url} did not finish")


def place(client, room, instruction, **options):
    r = client.post(f"/rooms/{room}/placements", json={"instruction": instruction, **options})
    assert r.status_code == 202, r.text
    return wait(client, f"/placements/{r.json()['id']}")


def box_ply(width, height, depth, n=2000):
    """A Y-up, base-on-floor box like Module B's module_b_metric_local output."""
    rng = np.random.default_rng(0)
    pts = rng.uniform([-width / 2, 0, -depth / 2], [width / 2, height, depth / 2], (n, 3))
    data = np.empty(n, dtype=[("x", "<f4"), ("y", "<f4"), ("z", "<f4"),
                              ("red", "u1"), ("green", "u1"), ("blue", "u1"), ("object_id", "<u4")])
    data["x"], data["y"], data["z"] = pts.T
    data["red"], data["green"], data["blue"], data["object_id"] = 200, 140, 60, 1
    buffer = io.BytesIO()
    PlyData([PlyElement.describe(data, "vertex")]).write(buffer)
    return buffer.getvalue()


# --- Always (CPU) ------------------------------------------------------------------------


def test_capabilities_and_demo_room(client):
    health = client.get("/health").json()
    assert set(health) >= {"spatiallm", "blender", "llm_backend"}
    demo = client.get("/rooms/demo").json()
    assert demo["status"] == "succeeded" and any(o["category"] == "bed" for o in demo["objects"])
    assets = {a["name"]: a for a in client.get("/assets").json()}
    assert {"dog", "shark", "single_chair"} <= set(assets)
    assert assets["dog"]["builtin"] and assets["dog"]["size"][2] == pytest.approx(0.40, abs=1e-6)


def test_room_from_layout_builds_on_cpu(client):
    with (EXAMPLE / "layout.txt").open("rb") as layout:
        r = client.post("/rooms", data={"scene": "test_room", "name": "Test room"},
                        files={"layout": ("layout.txt", layout, "text/plain")})
    assert r.status_code == 202, r.text
    assert r.json()["method"] == "layout"
    room = wait(client, "/rooms/test_room")
    assert room["status"] == "succeeded", room["error"]
    assert any(o["category"] == "bed" for o in room["objects"])
    # Same PLY as the demo room, so the same fingerprint.
    assert room["room_sha256"] == client.get("/rooms/demo").json()["room_sha256"]
    assert client.post("/rooms", data={"scene": "test_room"},
                       files={"layout": ("l.txt", b"x", "text/plain")}).status_code == 409


@pytest.mark.skipif(GPU, reason="SpatialLM is available here")
def test_room_without_layout_needs_spatiallm(client):
    if client.get("/health").json()["spatiallm"]["available"]:
        pytest.skip("SpatialLM is installed (CUDA or Apple Silicon)")
    r = client.post("/rooms", data={"scene": "test_room", "room_id": "needs_scan"})
    assert r.status_code == 503 and "SpatialLM" in r.json()["detail"]


def test_custom_asset_from_y_up_ply(client):
    r = client.post("/assets", data={"name": "crate", "up_axis": "y", "aliases": "箱子,木箱"},
                    files={"file": ("crate.ply", box_ply(0.6, 0.4, 0.3), "application/octet-stream")})
    assert r.status_code == 201, r.text
    asset = r.json()
    # Y-up width/height/depth -> Z-up x/y/z = width, depth, height; centered on its box.
    assert asset["size"] == pytest.approx([0.6, 0.3, 0.4], abs=0.02)
    assert asset["local_base"][2] == pytest.approx(-0.2, abs=0.01)
    assert asset["aliases"][:2] == ["箱子", "木箱"] and not asset["builtin"]
    assert client.post("/assets", data={"name": "dog"},
                       files={"file": ("d.ply", box_ply(1, 1, 1), "application/octet-stream")}).status_code == 422


def test_bad_inputs(client):
    assert client.post("/rooms/nope/placements", json={"instruction": "x"}).status_code == 404
    assert client.post("/rooms/demo/placements", json={"instruction": ""}).status_code == 422
    assert client.get("/placements/missing").status_code == 404
    assert client.post("/rooms", data={"scene": "../etc"},
                       files={"layout": ("l.txt", b"x", "text/plain")}).status_code in (404, 422)
    assert client.delete("/rooms/demo").status_code == 409


@pytest.mark.skipif(GPU, reason="Blender may be available here")
def test_render_needs_blender(client):
    if client.get("/health").json()["blender"]["available"]:
        pytest.skip("Blender is installed")
    r = client.post("/rooms/demo/placements", json={"instruction": "把鯊魚擺到床上", "render": True})
    assert r.status_code == 503 and "Blender" in r.json()["detail"]


# --- Language model (llama-server or CUDA transformers) ----------------------------------------


def test_shark_on_bed(client, llm):
    job = place(client, "demo", "把shark.ply擺到床上。")
    assert job["status"] == "succeeded", job["error"]
    result = job["result"]
    assert result["status"] == "success"
    (placed,) = result["accepted"]
    assert placed["asset"] == "shark" and placed["relation"] == "on" and placed["validation_pass"]
    assert placed["base_center"][2] == pytest.approx(placed["pose"]["center"][2] - placed["asset_size"][2] / 2, abs=1e-6)
    assert job["files"] == [] or all(f.endswith(".json") for f in job["files"])


def test_existing_objects_are_obstacles(client, llm):
    first = place(client, "demo", "把狗放到床旁邊")["result"]["accepted"][0]
    blocker = {"center": first["pose"]["center"], "size": [0.6, 0.9, 0.6], "yaw": first["pose"]["rotation"][2]}
    second = place(client, "demo", "把狗放到床旁邊", existing=[blocker])["result"]
    if second["status"] == "success":
        moved = second["accepted"][0]["pose"]["center"]
        assert max(abs(a - b) for a, b in zip(moved, first["pose"]["center"])) > 0.05
    else:
        assert second["status"] == "no_verified_pose"


def test_custom_asset_in_new_room_with_outputs(client, llm):
    if client.get("/rooms/test_room").json()["status"] != "succeeded":
        pytest.skip("test_room was not built")
    if not any(a["name"] == "crate" for a in client.get("/assets").json()):
        pytest.skip("the crate asset was not added")
    job = place(client, "test_room", "把箱子放到床旁邊", outputs=True)
    assert job["status"] == "succeeded", job["error"]
    result = job["result"]
    assert result["status"] in ("success", "no_verified_pose"), result
    if result["status"] == "success":
        assert result["accepted"][0]["asset"] == "crate"
        assert any(f.endswith("room_walkthrough.html") for f in job["files"])
        ply = next(f for f in job["files"] if f.endswith("03_room_with_objects.ply"))
        assert client.get(f"/placements/{job['id']}/files/{ply}").content.startswith(b"ply")
    assert client.delete("/assets/crate").status_code == 204


# --- CUDA / Blender (MODULE_C_TEST_GPU=1) ---------------------------------------------------------


@pytest.mark.skipif(not GPU, reason="set MODULE_C_TEST_GPU=1 with SpatialLM (CUDA) installed")
def test_room_recognized_by_spatiallm(client):
    r = client.post("/rooms", data={"scene": "test_room", "room_id": "scanned"})
    assert r.status_code == 202, r.text
    room = wait(client, "/rooms/scanned", timeout=1800)
    assert room["status"] == "succeeded", room["error"]
    assert room["objects"]


@pytest.mark.skipif(not GPU, reason="set MODULE_C_TEST_GPU=1 with Blender installed")
def test_blender_render(client, llm):
    job = place(client, "demo", "把shark.ply擺到床上。", render=True)
    assert job["status"] == "succeeded", job["error"]
    assert job["result"]["render_error"] is None
    assert any(f.endswith("04_blender/3d_cutaway.png") for f in job["files"])
