"""The control: the same system with its geometry step off. What the system understood (furniture,
relation, the very reference it ended up using) is given. The language model then names the position
itself. It gets every advantage: the larger of the system's two models, a fixed answer format, the
measured place, footprint and height of everything in the room, and the rules spelled out."""
import json, os, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "module_c/service"), str(ROOT / "module_c/pipeline")]
import app  # noqa: E402  (module_c/service/app.py; only read from here)
import numpy as np  # noqa: E402
from Integrate.chat import chat_json  # noqa: E402
from Integrate.targets import find  # noqa: E402
from judge import Judge, asset, box  # noqa: E402
from exam import R  # noqa: E402
from layout import load  # noqa: E402

j = Judge(load())
cache = app.DATA_DIR / "rooms/room_filled/cache"
room = app.Room("room_filled", cache, R)
CHAT = os.environ.get("CHAT_SERVER_URL", "http://127.0.0.1:8091")
NUMBER = {"type": "number", "minimum": -10, "maximum": 10}
SCHEMA = {"type": "object", "required": ["x", "y", "bottom_z", "yaw"], "additionalProperties": False, "properties": {
    "x": NUMBER, "y": NUMBER, "bottom_z": NUMBER, "yaw": {"type": "number", "minimum": -360, "maximum": 360}}}


def ask(text, action, ref, placed=()):
    """placed: furniture added before, as {category, center_xy, footprint_corners_xy, top_z}."""
    size = np.ptp(asset(action["asset"]), axis=0)
    objects = [{"category": o["category"], "center_xy": np.round(o["center"][:2], 2).tolist(), "footprint_corners_xy":
                np.round(list(box(o).exterior.coords)[:4], 2).tolist(), "top_z": round(j.top(o), 2)} for o in room.objects.values()] + list(placed)
    target = {"category": ref["category"], "footprint_corners_xy": np.round(list(box(ref).exterior.coords)[:4], 2).tolist()}
    prompt = f"""Place one piece of furniture in a scanned room. Metres, Z up. Answer in JSON: x, y (centre of the furniture), bottom_z (height of its underside), yaw (degrees about Z; 0 keeps its width along x).

Request: {text}
Furniture: {action["asset"]}, width {size[0]:.2f} (x), depth {size[1]:.2f} (y), height {size[2]:.2f}
Where: {action["relation"].replace("_", " ")} this: {json.dumps(target)}
Floor height: {j.floor_z:.2f}
Room corners, in order: {np.round(list(j.room.exterior.coords)[:-1], 2).tolist()}
Objects in the room: {json.dumps(objects)}

Rules: the whole furniture stays inside the room; it must not overlap any object or wall (carpets are fine); it must stand on the floor, or on the top surface when it goes on something; "next to" means within 0.5 m of it without overlapping."""
    answer = json.loads(chat_json(CHAT, [{"role": "user", "content": prompt}], SCHEMA))
    return {"asset": action["asset"], "pose": [answer["x"], answer["y"], answer["bottom_z"], answer["yaw"]]}


if __name__ == "__main__":
    runs = json.loads((R / "system.json").read_text())
    out = []
    for run in runs:
        known, rows = {}, []
        for r in run:
            row = {"text": r["text"], "answer": None, "why": r.get("why")}
            if r.get("action"):
                a = r["action"]
                t = a["targets"][0]
                kind, index = t["kind"], t["id"]
                if r.get("target") is not None:
                    kind, index = r["target"].split(":") if isinstance(r["target"], str) else ("object", r["target"])
                key = r["text"], a["asset"], a["relation"], kind, int(index)
                if key not in known:
                    ref = find(kind, int(index), room.objects, room.meta, room.world["scene_height"], [])
                    known[key] = ask(r["text"], a, ref)
                row["answer"] = known[key]
                row["why"] = None if known[key] else "no pose in the answer"
            rows.append(row)
        out.append(rows)
    (R / "unchecked.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    for r in out[0]:
        print(r["text"], r["answer"] and [round(v, 2) for v in r["answer"]["pose"]], r["why"] or "")
