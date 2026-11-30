"""End-to-end tests against the bundled room. Needs llama-server on LLAMA_SERVER_URL."""

import importlib
import os
import sys
import time

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    os.environ["MODULE_C_DATA_DIR"] = str(tmp_path_factory.mktemp("data"))
    os.environ.pop("MODULE_C_TOKEN", None)
    sys.modules.pop("app", None)
    app = importlib.import_module("app")
    with TestClient(app.app) as c:
        if not c.get("/health").json()["ok"]:
            pytest.skip("llama-server is not running")
        yield c


def place(client, instruction, existing=()):
    r = client.post("/rooms/demo/placements", json={"instruction": instruction, "existing": list(existing)})
    assert r.status_code == 202, r.text
    job_id = r.json()["id"]
    deadline = time.time() + 300
    while time.time() < deadline:
        job = client.get(f"/placements/{job_id}").json()
        if job["status"] in ("succeeded", "failed"):
            return job
        time.sleep(0.5)
    raise AssertionError("placement did not finish")


def test_room_and_assets(client):
    room = client.get("/rooms/demo").json()
    assert any(o["category"] == "bed" for o in room["objects"])
    assets = {a["name"]: a for a in client.get("/assets").json()}
    assert set(assets) == {"dog", "shark", "single_chair"}
    assert assets["dog"]["size"][2] == pytest.approx(0.40, abs=1e-6)


def test_shark_on_bed(client):
    job = place(client, "把shark.ply擺到床上。")
    assert job["status"] == "succeeded", job["error"]
    result = job["result"]
    assert result["status"] == "success"
    (placed,) = result["accepted"]
    assert placed["asset"] == "shark" and placed["relation"] == "on" and placed["validation_pass"]
    # Bottom center = pose center minus half the asset height (upright pose).
    assert placed["base_center"][2] == pytest.approx(placed["pose"]["center"][2] - placed["asset_size"][2] / 2, abs=1e-6)


def test_existing_objects_are_obstacles(client):
    first = place(client, "可以把狗狗挪到床邊的地上嗎？")["result"]["accepted"][0]
    # Block that exact spot with a box; the dog must go somewhere else.
    blocker = {"center": first["pose"]["center"], "size": [0.6, 0.9, 0.6], "yaw": first["pose"]["rotation"][2]}
    second = place(client, "可以把狗狗挪到床邊的地上嗎？", [blocker])["result"]
    if second["status"] == "success":
        moved = second["accepted"][0]["pose"]["center"]
        assert max(abs(a - b) for a, b in zip(moved, first["pose"]["center"])) > 0.05
    else:
        assert second["status"] == "no_verified_pose"


def test_unknown_room_and_bad_input(client):
    assert client.post("/rooms/nope/placements", json={"instruction": "x"}).status_code == 404
    assert client.post("/rooms/demo/placements", json={"instruction": ""}).status_code == 422
    assert client.get("/placements/missing").status_code == 404
