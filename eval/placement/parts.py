"""Experiment 2: which part of the geometry check does the work? The same search and the same model
choosing, with parts switched off. Language plays no role: every task is given already understood.
Nothing of Module C is changed; the parts are switched off in a subclass here. -> results_parts/"""
import json, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "module_c/service"), str(ROOT / "module_c/pipeline")]
import app  # noqa: E402
import numpy as np  # noqa: E402
from scipy.spatial import cKDTree  # noqa: E402
from shapely.geometry import Point  # noqa: E402
from Integrate import targets  # noqa: E402
from Integrate.placement import Placement, Scene, plan  # noqa: E402
from Integrate.run_placement import parse  # noqa: E402
from judge import Judge  # noqa: E402
from layout import load  # noqa: E402
from tasks import TASKS  # noqa: E402

OUT = HERE / "results_parts"
PARTS = ("walls", "boxes", "points", "support")


class Flat:
    """Support without measuring: the floor, or the top of the recognised box, taken as flat."""
    tree = None

    def __init__(self, z):
        self.z, self.points = z, np.empty((0, 3))

    def heights(self, xy):
        return np.full(len(xy), self.z)


def without(off):
    class Partial(Placement):
        def __init__(self, scene, ref, relation, path):
            super().__init__(scene, ref, relation, path)
            if "walls" in off:
                self.boundary = Point(0, 0).buffer(99)
            if "boxes" in off:
                self.solid_objects, self.added_boxes = [], []
            if "points" in off:
                self.blockers = cKDTree([[999., 999., 999.]])
            if "support" in off:
                self.support = Flat(self.reference_top if relation == "on" else scene.floor_z)

        def _room_behind(self, poly, yaw):
            found = super()._room_behind(poly, yaw)
            return found if np.isfinite(found).all() else (0., 0.)  # outside the room
    return Partial


def refs_of(room, name):
    height = room.world["scene_height"]
    if name in ("wall", "window"):
        return {"wall": targets.walls, "window": targets.windows}[name](room.meta, height)
    return [o for o in room.objects.values() if o["category"] == name]


if __name__ == "__main__":
    judge = Judge(load())
    room = app.Room("room_filled", app.DATA_DIR / "rooms/room_filled/cache", OUT)
    scene = Scene(room.world, room.meta, room.objects, room.cloud)
    catalog, llm = app._asset_catalog(), app._get_llm()
    conditions = {"all": ()} | {f"no_{p}": (p,) for p in PARTS} | {
        f"only_{p}": tuple(q for q in PARTS if q != p) for p in PARTS} | {"none": PARTS}
    out = {}
    tmp = Path(sys.argv[1])
    for name, off in conditions.items():
        targets.Placement = without(off)
        rows, t0 = [], time.time()
        for (asset, relation, ref), doable in TASKS.items():
            found = targets.first_free(scene, refs_of(room, ref), relation, catalog[asset])
            row = {"asset": asset, "relation": relation, "ref": ref, "doable": doable, "placed": False}
            if found:
                target, placement = found
                action = {"asset": asset, "reference": target["category"], "relation": relation, "selector": None}
                got = plan(llm, parse, f"{asset} {relation} {ref}", action, placement, [], tmp, free=False)
                if got:
                    info = app._asset_info(asset, catalog[asset])
                    pose = got["pose"]
                    at = [*pose["center"][:2], app._base_center(info, pose)[2], pose["rotation"][2]]
                    row |= judge.score((None, [asset], relation, [ref]), {"asset": asset, "pose": at}) | {"pose": at}
            rows.append(row)
        out[name] = rows
        can = [r for r in rows if r["doable"]]
        put = [r for r in rows if r["placed"]]
        print(name, f"{time.time() - t0:.0f}s usable", sum(r.get("usable", False) for r in can), "/", len(can), "placed", len(put),
              "collision", sum(r["collision"] for r in put), "wall", sum(r["through_wall"] for r in put),
              "support", sum(r["bad_support"] for r in put), "place", sum(r["right_place"] for r in put), flush=True)
        (OUT / "parts.json").write_text(json.dumps(out, indent=1, default=float))
