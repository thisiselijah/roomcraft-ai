"""Experiment 3: six pieces one after another into the same room, each staying where it was put.
The running service (told what was placed before, as the web page does) against the language model
naming positions itself (told the same). Then, for every piece, whether any usable spot was left.
-> results_fill/fill.json"""
import json, random, sys, time, urllib.request
from multiprocessing import Pool
from pathlib import Path

import numpy as np
from scipy.spatial import ConvexHull
from shapely.geometry import Polygon

from feasible import spots
from judge import Judge, VOXEL, asset
from layout import load
from tasks import TASKS

OUT = Path(__file__).resolve().parent / "results_fill"
API = "http://127.0.0.1:8110"
ROOMS, STEPS = 20, 6
NAMES = {"dog": "狗", "shark": "鯊魚", "single_chair": "單椅", "office_chair": "辦公椅", "white_wardrobe": "白色衣櫃",
         "wood_wardrobe": "木衣櫃", "table_set": "一桌四椅"}
PLACES = {"bed": "床", "bookcase": "書櫃", "chair": "椅子", "desk": "書桌", "nightstand": "床頭櫃", "wall": "牆", "window": "窗戶"}
WHERE = {"next_to": "旁邊", "on": "上面", "under": "底下"}


def standing(j, name, pose):
    """Where the points of a placed piece are."""
    return j.grid(name, pose[3])[2] + np.array(pose[:3])


class Filled(Judge):
    """The judge, with the furniture added before as further obstacles."""

    def __init__(self, base, placed):
        self.__dict__ |= base.__dict__
        self.placed = placed
        if placed:
            self.above = np.vstack([base.above, *(standing(base, n, p) for n, p in placed)])

    def judge(self, name, pose, quick=False):
        seen = super().judge(name, pose, quick)
        if seen is None:
            return None
        mine = standing(self, name, pose)
        for other, at in self.placed:  # also the other way round: standing inside an earlier piece
            v, lo, _ = self.grid(other, at[3])
            ijk = np.floor((mine - np.array(at[:3]) - lo) / VOXEL).astype(int)
            ijk = ijk[np.all((ijk >= 0) & (ijk < v.shape), axis=1)]
            if len(np.unique(ijk[v[tuple(ijk.T)]], axis=0)) >= 5 and pose[2] < at[2] + self.grid(other, at[3])[2][:, 2].max() - .06:
                seen["collision"] = seen["into_placed"] = True
        return None if quick and seen["collision"] else seen


def call(path, body=None, method=None):
    r = urllib.request.Request(API + path, json.dumps(body).encode() if body else None, {"content-type": "application/json"}, method=method)
    with urllib.request.urlopen(r) as f:
        return json.loads(f.read() or "null")


def targets(room, ref):
    if ref in ("wall", "window"):
        return [{"kind": ref, "id": i} for i in range(room[ref + "s"])]
    return [{"kind": "object", "id": o["id"]} for o in room["objects"] if o["category"] == ref]


def by_system(task, text, placed):
    name, relation, ref = task
    existing = []
    for n, p in placed:
        s = SIZE[n]
        existing.append({"center": [p[0], p[1], p[2] + s[2] / 2], "size": s.tolist(), "yaw": p[3], "label": n})
    job = call(f"/rooms/room_filled/placements", {"instruction": text, "existing": existing, "assets": [],
               "action": {"asset": name, "relation": relation, "targets": targets(ROOM, ref)}})
    while job["status"] in ("queued", "running"):
        time.sleep(.05)
        job = call(f"/placements/{job['id']}")
    call(f"/placements/{job['id']}", method="DELETE")
    if job["status"] == "error" or not job.get("result"):
        raise RuntimeError(job["error"])
    got = job["result"]["accepted"]
    return [*got[0]["pose"]["center"][:2], got[0]["base_center"][2], got[0]["pose"]["rotation"][2]] if got else None


def by_model(task, text, placed):
    import run_unchecked as u  # also finds module_c's code
    from Integrate.targets import find
    name, relation, ref = task
    boxes = [find(t["kind"], t["id"], u.room.objects, u.room.meta, u.room.world["scene_height"], []) for t in targets(ROOM, ref)]
    extra = []
    for n, p in placed:
        pts = standing(BASE, n, p)
        corners = np.array(Polygon(pts[ConvexHull(pts[:, :2]).vertices][:, :2]).minimum_rotated_rectangle.exterior.coords)[:4]
        extra.append({"category": n, "center_xy": np.round(p[:2], 2).tolist(), "footprint_corners_xy": np.round(corners, 2).tolist(), "top_z": round(float(pts[:, 2].max()), 2)})
    return u.ask(text, {"asset": name, "relation": relation}, boxes[0], extra)["pose"]


def check(args):
    placed, task = args
    name, relation, ref = task
    return spots(Filled(BASE, placed), (None, [name], relation, [ref])) is not None


BASE = Judge(load())
if __name__ == "__main__":
    ROOM = call("/rooms/room_filled")
    ROOM = ROOM.get("room") or ROOM
    SIZE = {n: np.ptp(asset(n), axis=0) for n in NAMES}
    rng = random.Random(1)
    doable = {}
    for (name, relation, ref), ok in TASKS.items():
        if ok and name in NAMES and (name, relation) != ("white_wardrobe", "on"):
            doable.setdefault(name, []).append((name, relation, ref))
    plans = [[rng.choice(doable[n]) for n in rng.sample(sorted(doable), STEPS)] for _ in range(ROOMS)]
    out, open_questions = {}, []
    for who, put in (("system", by_system), ("model", by_model)):
        out[who] = []
        for i, tasks in enumerate(plans):
            placed, rows = [], []
            for step, task in enumerate(tasks, 1):
                name, relation, ref = task
                text = f"把{NAMES[name]}放在{PLACES[ref]}{WHERE[relation]}"
                t0 = time.time()
                pose = put(task, text, placed)
                row = {"text": text, "step": step, "pose": pose, "seconds": time.time() - t0}
                j = Filled(BASE, list(placed))
                row |= j.score((None, [name], relation, [ref]), pose and {"asset": name, "pose": pose})
                if who == "system" and not row.get("usable"):
                    open_questions.append((row, (list(placed), task)))
                if pose:
                    placed.append((name, pose))
                rows.append(row)
            out[who].append(rows)
            print(who, i + 1, "".join("." if not r["placed"] else "O" if r["usable"] else "X" for r in rows), flush=True)
    print("checking", len(open_questions), "places again", flush=True)
    with Pool(4) as pool:
        for (row, _), ok in zip(open_questions, pool.map(check, [q for _, q in open_questions], chunksize=1)):
            row["spot_left"] = ok
            print(row["step"], row["text"], "placed" if row["placed"] else "refused", "spot left" if ok else "no spot left", flush=True)
    (OUT / "fill.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float))
