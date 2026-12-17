"""Uploaded rooms are borrowed, jobs are forgotten, and the GPU lock doesn't block placements.

Runs anywhere: a synthetic room, SpatialLM replaced by a stub that writes its layout, and a stub
language model step.
"""

import importlib
import io
import json
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from plyfile import PlyData, PlyElement

LAYOUT = """wall_0=Wall(0,0,0,4,0,0,2.5,0)
wall_1=Wall(4,0,0,4,3,0,2.5,0)
wall_2=Wall(4,3,0,0,3,0,2.5,0)
wall_3=Wall(0,3,0,0,0,0,2.5,0)
bbox_0=Bbox(bed,1.2,1.5,0.25,0,1.6,2,0.5)
"""
ROOM = "a" * 32


def room_ply(colors=True):
    grid = np.arange(0, 1, 0.02)
    u, v = (a.ravel() for a in np.meshgrid(grid, grid))
    floor = np.column_stack([u * 4, v * 3, np.zeros_like(u)])
    bed = np.column_stack([0.4 + u * 1.6, 0.5 + v * 2, np.full_like(u, 0.5)])
    xyz = np.vstack([floor, bed])
    names = [(k, "<f4") for k in "xyz"] + ([(k, "u1") for k in ("red", "green", "blue")] if colors else [])
    data = np.zeros(len(xyz), dtype=names)
    data["x"], data["y"], data["z"] = xyz.T
    if colors:
        data["red"] = 200
    buffer = io.BytesIO()
    PlyData([PlyElement.describe(data, "vertex")]).write(buffer)
    return buffer.getvalue()


def load(data_dir, monkeypatch, keep=False):
    monkeypatch.setenv("MODULE_C_DATA_DIR", str(data_dir))
    monkeypatch.setenv("GPU_LOCK_FILE", str(data_dir / "gpu.lock"))
    monkeypatch.setenv("ROOMCRAFT_KEEP_DATA", "1" if keep else "0")
    monkeypatch.delenv("MODULE_C_TOKEN", raising=False)
    sys.modules.pop("app", None)
    app = importlib.import_module("app")
    app.scans = []

    def scan(cloud, layout, python, model, seed, log):
        app.scans.append(PlyData.read(cloud)["vertex"].data.dtype.names)
        log.write_text("log")
        layout.write_text(LAYOUT)

    def process(llm, instruction, out, *args, **kwargs):
        out.mkdir()  # like the real one: the job folder must exist
        summary = {"actions": [], "accepted": [], "instruction": instruction}
        (out / "summary.json").write_text(json.dumps(summary))
        return "success"

    monkeypatch.setattr(app.cli, "scan", scan)
    monkeypatch.setattr(app, "spatiallm_status", lambda: {"available": True, "reason": None})
    monkeypatch.setattr(app, "process", process)
    monkeypatch.setattr(app, "_get_llm", lambda: None)
    return app


@pytest.fixture
def service(tmp_path, monkeypatch):
    app = load(tmp_path, monkeypatch)
    with TestClient(app.app) as client:
        yield app, client


def wait(client, url, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        body = client.get(url).json()
        if body["status"] in ("succeeded", "failed"):
            return body
        time.sleep(0.05)
    raise AssertionError(f"{url} did not finish")


def send(client, layout=None, colors=True, room=ROOM):
    files = {"cloud": ("room.ply", room_ply(colors))}
    if layout:
        files["layout"] = ("layout.txt", layout)
    r = client.post("/rooms", data={"room_id": room}, files=files)
    assert r.status_code == 202, r.text
    return wait(client, f"/rooms/{room}")


def place(client, room=ROOM):
    r = client.post(f"/rooms/{room}/placements", json={"instruction": "秘密指令"})
    assert r.status_code == 202, r.text
    return wait(client, f"/placements/{r.json()['id']}")


def files(app):
    return [p for d in (app.ROOMS_DIR, app.PLACEMENTS_DIR) for p in d.rglob("*") if p.is_file()]


def test_uploaded_room_keeps_only_what_placement_needs(service):
    app, client = service
    room = send(client)
    assert room["status"] == "succeeded", room["error"]
    assert room["layout"] == LAYOUT and [o["category"] for o in room["objects"]] == ["bed"]
    assert client.get("/rooms").json() == []
    clouds = [p for p in files(app) if p.suffix == ".ply"]
    assert [p.name for p in clouds] == ["room_original.ply"]
    kept = PlyData.read(clouds[0])["vertex"].data
    assert set(kept["red"]) == {128}
    assert not [p for p in files(app) if p.suffix == ".log"]
    # The kept copy is enough to plan a placement.
    r = app.ROOMS[ROOM]
    assert len(app.Scene(r.world, r.meta, r.objects, r.cloud).floor.points) > 1000
    assert client.post(f"/rooms/{ROOM}/placements", json={"instruction": "x", "outputs": True}).status_code == 409


def test_expired_room_comes_back_without_colors_or_spatiallm(service, monkeypatch):
    app, client = service
    first = send(client)
    place(client)
    app._expire()
    assert client.get(f"/rooms/{ROOM}").status_code == 200  # in use
    monkeypatch.setattr(app, "ROOM_SECONDS", -1)
    app._expire()
    assert client.get(f"/rooms/{ROOM}").status_code == 404 and files(app) == [] and app.JOBS == {}
    again = send(client, layout=first["layout"], colors=False)
    assert again["status"] == "succeeded", again["error"]
    assert again["objects"] == first["objects"] and len(app.scans) == 1


def test_recognition_needs_colors(service):
    _, client = service
    r = client.post("/rooms", data={"room_id": ROOM}, files={"cloud": ("room.ply", room_ply(colors=False))})
    assert r.status_code == 422 and "colors" in r.json()["detail"]


def test_placement_leaves_nothing(service):
    app, client = service
    send(client)
    job = place(client)
    assert job["status"] == "succeeded" and job["files"] == [], job["error"]
    assert list(app.PLACEMENTS_DIR.iterdir()) == []
    assert client.delete(f"/placements/{job['id']}").status_code == 204
    assert client.get(f"/placements/{job['id']}").status_code == 404


def test_failed_room_can_be_sent_again(service, monkeypatch):
    app, client = service
    good = app.cli.scan

    def fail(*args):
        raise RuntimeError("out of memory")

    monkeypatch.setattr(app.cli, "scan", fail)
    assert send(client)["status"] == "failed" and files(app) == []
    monkeypatch.setattr(app.cli, "scan", good)
    assert send(client)["status"] == "succeeded"


def test_placements_run_while_a_room_waits_for_the_gpu(service):
    app, client = service
    send(client)
    with app.gpu():  # e.g. Module A reconstructing
        other = "b" * 32
        client.post("/rooms", data={"room_id": other}, files={"cloud": ("room.ply", room_ply())})
        deadline = time.time() + 10
        while client.get(f"/rooms/{other}").json()["stage"] != "Waiting for the GPU":
            assert time.time() < deadline
            time.sleep(0.05)
        assert place(client)["status"] == "succeeded"
        assert send(client, layout=LAYOUT, colors=False, room="c" * 32)["status"] == "succeeded"
        assert len(app.scans) == 1
    assert wait(client, f"/rooms/{other}")["status"] == "succeeded"


def test_restart_forgets_unless_keeping(tmp_path, monkeypatch):
    app = load(tmp_path, monkeypatch, keep=True)
    with TestClient(app.app) as client:
        send(client)
        job = place(client)
        assert job["files"] and client.get("/health").json()["keep_data"]
    app = load(tmp_path, monkeypatch, keep=True)
    with TestClient(app.app) as client:
        assert client.get(f"/rooms/{ROOM}").json()["status"] == "succeeded"
        assert client.get(f"/placements/{job['id']}").json()["status"] == "succeeded"
    app = load(tmp_path, monkeypatch)
    with TestClient(app.app) as client:
        assert client.get(f"/rooms/{ROOM}").status_code == 404 and files(app) == []


def test_lock_copies_match():
    here = Path(__file__).resolve()
    other = here.parents[2] / "module_a/service/gpu_lock.py"
    if not other.is_file():
        pytest.skip("Module A is not here")
    assert other.read_bytes() == (here.parent / "gpu_lock.py").read_bytes()


def test_gpu_job_unloads_the_chat_model(tmp_path, monkeypatch):
    import gpu_lock
    from http.server import BaseHTTPRequestHandler, HTTPServer

    state = {"value": "loaded"}

    class Router(BaseHTTPRequestHandler):
        def answer(self):
            if self.command == "POST":
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                assert (self.path, body) == ("/models/unload", {"model": "chat"})
                state["value"] = "unloaded"
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"data": [{"id": "chat", "status": state}]}).encode())

        do_GET = do_POST = answer

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Router)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("GPU_LOCK_FILE", str(tmp_path / "gpu.lock"))
    monkeypatch.setenv("CHAT_SERVER_URL", f"http://127.0.0.1:{server.server_port}")
    assert not gpu_lock.gpu_busy()
    with gpu_lock.gpu():
        assert state["value"] == "unloaded" and gpu_lock.gpu_busy()
    assert not gpu_lock.gpu_busy()
    server.shutdown()
    monkeypatch.setenv("CHAT_SERVER_URL", "http://127.0.0.1:9")  # nobody there
    with gpu_lock.gpu():
        pass
