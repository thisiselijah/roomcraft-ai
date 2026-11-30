"""End-to-end tests: run real Module B templates through the HTTP API."""

import importlib
import os
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
WARDROBE_PHOTO = ROOT / "object/07_white_wardrobe_hard_surface/input.webp"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    os.environ["MODULE_B_DATA_DIR"] = str(tmp_path_factory.mktemp("data"))
    os.environ.pop("MODULE_B_TOKEN", None)
    sys.modules.pop("app", None)
    app = importlib.import_module("app")
    with TestClient(app.app) as c:
        yield c


def wait(client, item_id, timeout=120):
    deadline = time.time() + timeout
    while time.time() < deadline:
        item = client.get(f"/furniture/{item_id}").json()
        if item["status"] in ("succeeded", "failed"):
            return item
        time.sleep(0.2)
    raise AssertionError("job did not finish")


def post(client, **form):
    data = {"width_m": "1.18", "height_m": "1.76", "depth_m": "0.55", **form}
    with WARDROBE_PHOTO.open("rb") as f:
        return client.post("/furniture", data=data, files={"image": ("wardrobe.webp", f, "image/webp")})


def test_generate_wardrobe(client):
    r = post(client, type="wardrobe", name="My wardrobe")
    assert r.status_code == 202, r.text
    item = wait(client, r.json()["id"])
    assert item["status"] == "succeeded", item["error"]
    assert item["name"] == "My wardrobe"
    assert item["selected_type"] == "wardrobe"
    assert [p["name"] for p in item["parts"]] == ["cabinet_body", "left_door", "right_door"]
    ply = client.get(f"/furniture/{item['id']}/files/{item['ply']}")
    assert ply.status_code == 200
    assert ply.content.startswith(b"ply\nformat binary_little_endian")
    assert b"module_b_metric_local" in ply.content[:300]
    assert client.get(f"/furniture/{item['id']}/files/{item['image']}").status_code == 200
    assert any(it["id"] == item["id"] for it in client.get("/furniture").json())


def test_library_template_reports_bounds(client):
    item = wait(client, post(client, type="desk", width_m="1.2", height_m="0.75", depth_m="0.6").json()["id"])
    assert item["status"] == "succeeded", item["error"]
    assert item["aabb_min"][1] == pytest.approx(0.0)
    assert item["aabb_max"][1] == pytest.approx(0.75)


def test_rejects_bad_input(client):
    assert post(client, type="sofa").status_code == 422
    assert post(client, width_m="0").status_code == 422
    r = client.post("/furniture", data={"width_m": "1", "height_m": "1", "depth_m": "1"},
                    files={"image": ("x.txt", b"hello", "text/plain")})
    assert r.status_code == 415


def test_file_access_is_confined(client):
    item = wait(client, post(client, type="wardrobe").json()["id"])
    assert client.get(f"/furniture/{item['id']}/files/../item.json").status_code == 404
    assert client.get(f"/furniture/{item['id']}/files/%2e%2e/%2e%2e/app.py").status_code == 404
    assert client.get("/furniture/not-an-id").status_code == 404


def test_delete(client):
    item = wait(client, post(client, type="wardrobe").json()["id"])
    assert client.delete(f"/furniture/{item['id']}").status_code == 204
    assert client.get(f"/furniture/{item['id']}").status_code == 404
