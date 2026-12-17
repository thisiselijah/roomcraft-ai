"""Furniture AI instructions can place: the web UI's bundled furniture, names that overlap,
assets limited per instruction, rooms with a known layout, and retried recognition.

Runs anywhere: synthetic clouds, no language model, no GPU.
"""

import json
import sys
import time
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from test_privacy import LAYOUT, load, room_ply

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))

from Integrate.grounding import mentions  # noqa: E402
from Integrate.placement import Placement, Scene, write_cloud  # noqa: E402
from Integrate import live, targets  # noqa: E402


def write_objects(folder):
    """One legged Y-up table, 1.2 x 0.8 x 0.7 m, based at y = 0."""
    (folder / "t").mkdir(parents=True)
    rng = np.random.default_rng(0)
    top = rng.uniform([-0.6, 0.65, -0.4], [0.6, 0.7, 0.4], (9000, 3))
    legs = [rng.uniform([x, 0, z], [x + 0.04, 0.65, z + 0.04], (250, 3)) for x in (-0.6, 0.56) for z in (-0.4, 0.36)]
    points = np.vstack([top, *legs])
    write_cloud(folder / "t/pointcloud.ply", points, np.full((len(points), 3), 90, np.uint8))
    (folder / "placement_assets.json").write_text(json.dumps({
        "small_table": {"folder": "t", "aliases": ["小桌子"],
                        "source_to_canonical": [[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, -0.35], [0, 0, 0, 1]]},
        "missing": {"folder": "nope", "aliases": ["沒有"], "source_to_canonical": np.eye(4).tolist()},
    }), encoding="utf-8")


def wait(client, url):
    for _ in range(200):
        body = client.get(url).json()
        if body["status"] in ("succeeded", "failed"):
            return body
        time.sleep(0.05)
    raise AssertionError(f"{url} did not finish")


@pytest.fixture
def service(tmp_path, monkeypatch):
    write_objects(tmp_path / "object")
    (tmp_path / "scene/known").mkdir(parents=True)
    (tmp_path / "scene/known/known.ply").write_bytes(room_ply())
    (tmp_path / "scene/known/layout.txt").write_text(LAYOUT)
    monkeypatch.setenv("MODULE_C_OBJECT_DIR", str(tmp_path / "object"))
    monkeypatch.setenv("MODULE_C_SCENE_DIR", str(tmp_path / "scene"))
    app = load(tmp_path, monkeypatch)
    with TestClient(app.app) as client:
        yield app, client


def test_bundled_furniture_is_an_asset(service):
    _, client = service
    assets = {a["name"]: a for a in client.get("/assets").json()}
    assert "missing" not in assets
    table = assets["small_table"]
    assert table["builtin"] and table["aliases"][0] == "小桌子"
    assert table["size"] == pytest.approx([1.2, 0.8, 0.7], abs=0.01)
    taken = client.post("/assets", data={"name": "small_table"}, files={"file": ("a.ply", room_ply())})
    assert taken.status_code == 422


def test_scene_layout_needs_no_recognition(service):
    app, client = service
    record = client.post("/rooms", data={"scene": "known"}).json()
    assert record["method"] == "layout"
    room = wait(client, "/rooms/known")
    assert room["status"] == "succeeded", room["error"]
    assert app.scans == [] and [o["category"] for o in room["objects"]] == ["bed"]


def test_unusable_layout_is_recognized_again(service, monkeypatch):
    app, client = service
    monkeypatch.setattr(app, "spatiallm_status", lambda: {"available": True, "reason": None})
    seeds = []

    def scan(cloud, layout, python, model, seed, log):
        seeds.append(seed)
        log.write_text("log")
        broken = LAYOUT.replace("Wall(0,0,0,4,0,0,2.5,0)", "Wall(0,0,0,0,0,0,2.5,0)")
        layout.write_text(broken if len(seeds) == 1 else LAYOUT)

    monkeypatch.setattr(app.cli, "scan", scan)
    client.post("/rooms", data={"room_id": "b" * 32}, files={"cloud": ("r.ply", room_ply())})
    room = wait(client, "/rooms/" + "b" * 32)
    assert room["status"] == "succeeded", room["error"]
    assert seeds == [42, 43]


def test_instruction_only_sees_the_custom_assets_it_lists(service, monkeypatch):
    app, client = service
    client.post("/rooms", data={"scene": "known"})
    wait(client, "/rooms/known")
    for name in ("mb_one", "mb_two"):
        assert client.post("/assets", data={"name": name}, files={"file": ("a.ply", room_ply())}).status_code == 201
    seen = []
    original = app.process
    monkeypatch.setattr(app, "process", lambda llm, text, out, scene, catalog, *a, **k: (
        seen.append(set(catalog)), original(llm, text, out, scene, catalog, *a, **k))[1])
    for body in ({"assets": ["mb_one"]}, {}):
        job = client.post("/rooms/known/placements", json={"instruction": "x", **body}).json()
        assert wait(client, f"/placements/{job['id']}")["status"] == "succeeded"
    assert "mb_one" in seen[0] and "mb_two" not in seen[0] and "small_table" in seen[0]
    assert {"mb_one", "mb_two"} <= seen[1]


def test_longest_name_wins(service):
    names = {"single_chair": ["單椅", "椅子", "椅"], "office_chair": ["辦公椅"], "mb": ["My Desk"], "dog": ["狗", "dog"],
             "white_bed": ["白色床"]}
    assert set(mentions("把辦公椅放到床旁邊", names)) == {"office_chair"}
    assert set(mentions("把my desk放到床旁邊", names)) == {"mb"}
    assert set(mentions("hotdog", names)) == set()
    # A name followed by 旁邊, 上... is where to place, not what.
    assert set(mentions("把狗放到椅子旁邊", names)) == {"dog"}
    assert set(mentions("把狗放到白色床上", names)) == {"dog"}
    assert set(mentions("把單椅放到椅子旁邊", names)) == {"single_chair"}


def test_furniture_on_legs_can_stand_beside_something(service, tmp_path):
    grid = np.stack(np.meshgrid(np.arange(0, 6, 0.03), np.arange(0, 6, 0.03)), -1).reshape(-1, 2)
    floor = np.column_stack([grid, np.zeros(len(grid))])
    sofa = np.random.default_rng(1).uniform([2.6, 2, 0.1], [3.4, 4, 0.5], (4000, 3))
    points = np.vstack([floor, sofa])
    write_cloud(tmp_path / "room.ply", points, np.zeros((len(points), 3), np.uint8))
    ref = {"id": 0, "category": "sofa", "center": [3, 3, 0.25], "size": [0.8, 2, 0.5], "rotation": [0, 0, 0]}
    scene = Scene({"boundary": [[0, 0], [6, 0], [6, 6], [0, 6]], "scene_height": 2.5}, {"floor_z": 0.0},
                  {0: ref}, tmp_path / "room.ply")
    options, _ = Placement(scene, ref, "next_to", tmp_path / "furniture/small_table.ply").options()
    assert options and all(o["validation"]["pass"] for o in options)


def placed_room(tmp_path):
    grid = np.stack(np.meshgrid(np.arange(0, 6, 0.03), np.arange(0, 6, 0.03)), -1).reshape(-1, 2)
    points = np.column_stack([grid, np.zeros(len(grid))])
    sofa = np.random.default_rng(1).uniform([2.6, 2, 0.1], [3.4, 4, 0.5], (4000, 3))
    points = np.vstack([points, sofa])
    write_cloud(tmp_path / "room.ply", points, np.zeros((len(points), 3), np.uint8))
    ref = {"id": 0, "category": "sofa", "center": [3, 3, 0.25], "size": [0.8, 2, 0.5], "rotation": [0, 0, 0],
           "provenance": "spatiallm"}
    meta = {"floor_z": 0.0, "world_boundary": [[0, 0], [6, 0], [6, 6], [0, 6]],
            "windows": [{"position_x": 6, "position_y": 1.5, "position_z": 1.5, "width": 1, "height": 1}]}
    return Scene({"boundary": meta["world_boundary"], "scene_height": 2.5}, meta, {0: ref}, tmp_path / "room.ply"), ref, meta


def test_targets_beyond_recognized_objects(service, tmp_path):
    scene, ref, meta = placed_room(tmp_path)
    table = tmp_path / "furniture/small_table.ply"
    window = targets.find("window", 0, {0: ref}, meta, 2.5, [])
    assert window["center"][:2] == pytest.approx([6, 1.5]) and window["size"][0] == 1
    assert abs(window["rotation"][2]) == pytest.approx(90)
    assert targets.find("window", 1, {0: ref}, meta, 2.5, []) is None
    _, placement = targets.first_free(scene, [window], "next_to", table)
    center = placement.options()[0][0]["pose"]["center"]
    assert center[0] > 4.5 and 0 < center[1] < 3.5
    # Nowhere to stand on the first reference, so the second one is used.
    far = {**ref, "id": 9, "center": [20, 20, 0.25]}
    assert targets.first_free(scene, [far, ref], "next_to", table)[0] is ref
    assert targets.first_free(scene, [far], "next_to", table) is None
    found = targets.alternatives(scene, {0: ref, 9: {**far, "category": "bed"}}, meta, 2.5, table, [])
    assert [f["category"] for f in found] == ["sofa", "window", "wall"]
    assert [f["category"] for f in targets.alternatives(scene, {0: ref}, meta, 2.5, table, [0])] == ["window", "wall"]


def test_back_to_the_wall_and_clear_of_doors(service, tmp_path):
    scene, _, meta = placed_room(tmp_path)
    rng = np.random.default_rng(2)
    wardrobe = tmp_path / "wood_wardrobe.ply"  # its back is -y (asset_backs.json)
    write_cloud(wardrobe, rng.uniform([-.5, -.3, -1], [.5, .3, 1], (20000, 3)), np.zeros((20000, 3), np.uint8))
    for index, towards in enumerate([[0, -1], [1, 0], [0, 1], [-1, 0]]):
        wall = targets.find("wall", index, {}, meta, 2.5, [])
        ref, placement = targets.first_free(scene, [wall], "next_to", wardrobe)
        assert placement.best() == (False, 0)
        for option in placement.options()[0]:
            yaw = np.radians(option["pose"]["rotation"][2])
            assert [np.sin(yaw), -np.cos(yaw)] == pytest.approx(towards, abs=.01)
            assert option["validation"]["reference_edge_distance_m"] <= .21
    # No room against any wall: beside the sofa, its back still goes to the nearer side of the room.
    ref = scene.objects[0][0]
    _, placement = targets.first_free(scene, [ref], "next_to", wardrobe)
    assert placement.best()[1] == 2
    for option in placement.options()[0]:
        yaw, (x, y, _) = np.radians(option["pose"]["rotation"][2]), option["pose"]["center"]
        assert (x - 3) * np.sin(yaw) + (y - 3) * -np.cos(yaw) > -.01
    # A door along most of a wall: elsewhere on it, or another wall.
    doors = {**meta, "doors": [{"position_x": 3, "position_y": 0, "width": 5.8}]}
    blocked = Scene({"boundary": meta["world_boundary"], "scene_height": 2.5}, doors, {}, tmp_path / "room.ply")
    both = [targets.find("wall", i, {}, meta, 2.5, []) for i in (0, 1)]
    assert targets.first_free(blocked, both, "next_to", wardrobe)[0] is both[1]
    assert targets.first_free(blocked, both[:1], "next_to", wardrobe)[1].best()[0]  # better than nowhere


def test_does_not_tip_over(service, tmp_path):
    scene, ref, _ = placed_room(tmp_path)
    table = Placement(scene, ref, "next_to", tmp_path / "furniture/small_table.ply")
    floor = scene.floor.points
    half = type(scene.floor)(floor[floor[:, 0] < 1.0])  # the floor ends under the table
    table.support = half
    at = {"center": [1.3, 1, .35], "rotation": [0, 0, 0]}
    assert not table.validate(at)["balanced"]
    assert table.validate({**at, "center": [.39, 1, .35]})["balanced"]


def test_structured_action_is_not_interpreted(service, tmp_path, monkeypatch):
    scene, ref, meta = placed_room(tmp_path)
    monkeypatch.setattr(live, "interpret", lambda *a: pytest.fail("interpreted"))
    monkeypatch.setattr(live, "plan", lambda llm, parse, text, item, obj, log, out, free: obj.options()[0][0])

    class Llm:
        info = {}

    def run(name, refs):
        action = {"asset": "small_table", "reference": refs[0]["category"], "relation": "next_to", "selector": None}
        status = live.process(Llm(), "x", tmp_path / name, scene, {"small_table": tmp_path / "furniture/small_table.ply"},
                              {0: ref}, meta, {"sofa"}, tmp_path, "", True, None, export_outputs=False, verbose=False,
                              prepared=(action, refs))
        return status, json.loads((tmp_path / name / "summary.json").read_text())

    far = {**ref, "id": 9, "category": "bed", "center": [20, 20, 0.25]}
    status, summary = run("a", [far, ref])
    assert status == "success" and summary["accepted"][0]["target_id"] == 0
    assert summary["accepted"][0]["reference"] == "sofa"
    assert run("b", [far])[0] == "no_verified_pose"


def test_chat_knows_the_room(service, monkeypatch):
    app, client = service
    body = {"messages": [{"role": "user", "text": "你好"}], "items": ["狗（42×73×40）"], "room": ["書桌"],
            "names": ["狗"], "targets": ["書桌", "書桌"]}
    heard = []

    def answer(messages, schema):
        heard.extend([messages, schema["properties"]])
        return json.dumps({"action": "chat", "reply": "嗨！"})

    monkeypatch.setattr(app, "chat_json", answer)
    assert client.post("/chat", json=body).json() == {"action": "chat", "reply": "嗨！"}
    assert "狗（42×73×40）" in heard[0][0]["content"] and "書桌" in heard[0][0]["content"]
    assert heard[0][1] == {"role": "user", "content": "你好"}
    assert heard[1]["item"]["enum"] == ["狗", ""] and heard[1]["target"]["enum"] == ["書桌", "你決定", ""]
    monkeypatch.setattr(app, "chat_json", lambda *a: "not json")
    assert client.post("/chat", json=body).status_code == 503
    assert client.post("/chat", json={"messages": []}).status_code == 422


def test_structured_action_is_checked(service):
    _, client = service
    client.post("/rooms", data={"scene": "known"})
    wait(client, "/rooms/known")

    def place(**action):
        job = client.post("/rooms/known/placements", json={
            "instruction": "x", "action": {"asset": "small_table", "targets": [{"id": 0}], **action},
            "existing": [{"center": [1, 1, 0.5], "size": [1, 1, 1]}]}).json()
        return wait(client, f"/placements/{job['id']}")

    assert place()["status"] == "succeeded"
    assert place(targets=[{"kind": "placed", "id": 0}, {"kind": "wall", "id": 3}])["status"] == "succeeded"
    assert "unknown asset" in place(asset="nope")["error"]
    assert "no such target" in place(targets=[{"id": 5}])["error"]
    assert "recognized" in place(relation="on", targets=[{"kind": "placed", "id": 0}])["error"]
