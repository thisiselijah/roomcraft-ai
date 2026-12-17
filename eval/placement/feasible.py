"""Which instructions can be carried out at all, by the judge alone: every spot on a 5 cm grid, 4 angles
(a check that neither system takes part in). Also the judge's own sanity checks."""
import json
from pathlib import Path
import numpy as np
from exam import EXAM, R
from judge import Judge, box
from multiprocessing import Pool
from scipy.spatial import ConvexHull
from shapely.affinity import translate
from shapely.geometry import MultiPoint
from layout import load

HULLS = {}
HERE = Path(__file__).parent


def near(j, name, x, y, a, relation, refs):
    """Quick: inside the room and beside, on or under a reference, before anything slow is measured."""
    if (name, a) not in HULLS:
        p = j.grid(name, a)[2]
        HULLS[name, a] = MultiPoint(p[ConvexHull(p[:, :2]).vertices][:, :2]).convex_hull, float(p[:, 2].max())
    hull, height = HULLS[name, a]
    hull = translate(hull, x, y)
    if not j.room.buffer(.05).covers(hull):
        return False
    if relation == "on":
        return True
    return j.related({"hull": hull, "z": j.floor_z, "height": height}, relation, refs)


def spots(j, item):
    """Usable spots for an instruction, until one is found."""
    _, names, relation, refs = item
    rng = np.random.default_rng(0)
    x0, y0, x1, y1 = j.room.bounds
    grid = np.array([(x, y, a) for x in np.arange(x0, x1, .05) for y in np.arange(y0, y1, .05) for a in range(0, 180, 45)])
    rng.shuffle(grid)
    for name in names:
        heights = {None}
        if relation == "on":
            heights = {j.top(o) + d for o in j.objects if o["category"] in refs for d in (-.05, 0, .05, .1, .15)}
        for x, y, a in grid:
            if relation == "on" and not any(box(o).covers(__import__("shapely").geometry.Point(x, y)) for o in j.objects if o["category"] in refs):
                continue
            if not near(j, name, x, y, a, relation, refs):
                continue
            for h in heights:
                z = float(j.local_floor([[x, y]])[0]) if h is None else h
                if j.judge(name, (x, y, z, a), quick=True) and j.score(item, {"asset": name, "pose": (x, y, z, a)})["usable"]:
                    return [x, y, z, a]
    return None


if __name__ == "__main__":
    j = Judge(load())
    print("floor", round(j.floor_z, 3), "tops", {o["category"]: round(j.top(o), 2) for o in j.objects})
    f = j.floor_z
    for what, pose in {"dog on open floor": (-.8, 1.7, f, 0), "dog 20 cm up": (-.8, 1.7, f + .2, 0), "dog 20 cm down": (-.8, 1.7, f - .2, 0),
                       "dog inside the bed": (-2.3, .8, f, 0), "dog in the wall": (.37, 1.5, f, 0), "dog outside": (2, 1, f, 0)}.items():
        r = j.judge("dog", pose); print(what, {k: r[k] for k in ("collision", "hit_voxels", "floating", "sunk")})
    out = {}
    with Pool(4) as pool:
        found = pool.starmap(spots, [(j, item) for item in EXAM], chunksize=1)
    for item, spot in zip(EXAM, found):
        out[item[0]] = spot
        print("yes" if out[item[0]] else "NO ", item[0], out[item[0]] and np.round(out[item[0]], 2).tolist(), flush=True)
    (R / "feasible.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
