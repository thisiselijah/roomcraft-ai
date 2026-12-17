"""End-to-end tests for the Module A service.

The API tests replace the pipeline with a stub that writes a tiny room, so they run anywhere.
A real reconstruction needs CUDA and a room video: set MODULE_A_TEST_VIDEO=<path to a .mp4>.
"""

import importlib
import json
import os
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

VIDEO = os.environ.get("MODULE_A_TEST_VIDEO")
PLY = b"ply\nformat ascii 1.0\nelement vertex 1\nproperty float x\nproperty float y\nproperty float z\n" \
      b"property uchar inferred\nend_header\n0 0 0 0\n"


@pytest.fixture(scope="module")
def service(tmp_path_factory):
    os.environ["MODULE_A_DATA_DIR"] = str(tmp_path_factory.mktemp("data"))
    os.environ.pop("MODULE_A_TOKEN", None)
    sys.modules.pop("app", None)
    return importlib.import_module("app")


@pytest.fixture(scope="module")
def client(service):
    with TestClient(service.app) as c:
        yield c


@pytest.fixture
def stub_pipeline(service, monkeypatch):
    def reconstruct(job_id, video, work):
        assert video.is_file()
        export = work / "export"
        export.mkdir(parents=True)
        (export / "room_filled.ply").write_bytes(PLY)
        (export / "quality.json").write_text(json.dumps({"overall": "good"}))
        (export / "scale.json").write_text(json.dumps({"extent_m": {"x": 3.0, "y": 4.0, "z": 2.5}}))
        return {"warnings": ["stub"]}

    monkeypatch.setattr(service, "_reconstruct", reconstruct)


def wait(client, job, timeout=900):
    deadline = time.time() + timeout
    while time.time() < deadline:
        body = client.get(f"/jobs/{job}").json()
        if body["status"] in ("succeeded", "failed"):
            return body
        time.sleep(0.5)
    raise AssertionError(f"job {job} did not finish")


def upload(client, data=b"fake video", filename="living room.mp4", **form):
    return client.post("/jobs", files={"video": (filename, data, "video/mp4")}, data=form)


def leftovers(service):
    return [p for d in (service.UPLOAD_DIR, service.WORK_DIR, service.RESULT_DIR) for p in d.iterdir()]


def test_health(client):
    body = client.get("/health").json()
    assert body["ok"] and body["vggt_loaded"] is False


def test_rejects_non_video(client):
    assert upload(client, filename="room.txt").status_code == 422


def test_rejects_bad_phone_height(client):
    assert upload(client, phone_height="9").status_code == 422


def test_no_job_list(client):
    assert client.get("/jobs").status_code == 405


def test_job_lifecycle(client, service, stub_pipeline):
    r = upload(client, phone_height="1.3")
    assert r.status_code == 202, r.text
    job = r.json()
    assert job["phone_height"] == 1.3 and len(job["id"]) == 32

    done = wait(client, job["id"])
    assert done["status"] == "succeeded", done
    assert done["points"] == 1 and done["has_inferred"] and done["quality"] == {"overall": "good"}
    assert done["scale"]["extent_m"] == {"x": 3.0, "y": 4.0, "z": 2.5} and done["warnings"] == ["stub"]

    # Only the result is left, and it goes once the browser has it.
    assert [p.name for p in leftovers(service)] == [f"{job['id']}.ply"]
    assert client.get(f"/jobs/{job['id']}/room.ply").content == PLY
    assert client.delete(f"/jobs/{job['id']}").status_code == 204
    assert client.get(f"/jobs/{job['id']}").status_code == 404
    assert leftovers(service) == []


def test_unfetched_result_expires(client, service, stub_pipeline, monkeypatch):
    job = wait(client, upload(client).json()["id"])
    monkeypatch.setattr(service, "RESULT_SECONDS", 0)
    service._expire()
    assert client.get(f"/jobs/{job['id']}").status_code == 404
    assert leftovers(service) == []


def test_failure_is_reported(client, service, monkeypatch):
    from room_recon.align_floor import FloorNotFound

    def reconstruct(*_):
        raise FloorNotFound("no floor")

    monkeypatch.setattr(service, "_reconstruct", reconstruct)
    done = wait(client, upload(client).json()["id"])
    assert done["status"] == "failed" and "floor" in done["error"]
    assert client.get(f"/jobs/{done['id']}/room.ply").status_code == 409
    assert client.delete(f"/jobs/{done['id']}").status_code == 204
    assert leftovers(service) == []


@pytest.mark.skipif(not VIDEO, reason="set MODULE_A_TEST_VIDEO to a room video (needs CUDA)")
def test_real_video(client, service):
    with open(VIDEO, "rb") as f:
        job = upload(client, data=f.read(), filename=Path(VIDEO).name).json()
    done = wait(client, job["id"])
    assert done["status"] == "succeeded", done
    assert done["points"] > 10_000 and all(v > 1 for v in done["scale"]["extent_m"].values())
    assert client.get(f"/jobs/{job['id']}/room.ply").content.startswith(b"ply")
    client.delete(f"/jobs/{job['id']}")
    assert leftovers(service) == []
