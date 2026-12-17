"""How much the verdict depends on what counts as "beside": the same answers of both exams scored with
other limits, and how far away the furniture really stood. -> results_parts/strict.json"""
import json
from pathlib import Path
import numpy as np
import instructions, instructions2
import judge as rules
from judge import Judge, box
from layout import load

HERE = Path(__file__).resolve().parent
LIMITS = (.2, .3, .4, .5, .6, .8, 1.0)
j = Judge(load())
out = {}
for who in ("system", "unchecked"):
    got = {n: [0, 0, 0] for n in LIMITS}  # beside sentences: right place, usable, all doable ones
    far = []
    for module, folder in ((instructions, "results"), (instructions2, "results2")):
        doable = json.loads((HERE / folder / "feasible.json").read_text())
        for run in json.loads((HERE / folder / f"{who}.json").read_text()):
            for item, r in zip(module.EXAM, run):
                if item[2] != "next_to" or not doable[item[0]]:
                    continue
                a = r["answer"]
                seen = None
                if a:
                    seen = j.judge(a["asset"], a["pose"])
                    shapes = [s for ref in item[3] for s in ([j.room.exterior] if ref == "wall" else j.windows if ref == "window" else [box(o) for o in j.objects if o["category"] == ref])]
                    if a["asset"] in item[1]:
                        far.append(min(seen["hull"].distance(s) for s in shapes))
                for n in LIMITS:
                    rules.NEAR = n
                    got[n][2] += 1
                    if a and a["asset"] in item[1] and j.related(seen, item[2], item[3]):
                        got[n][0] += 1
                        got[n][1] += not (seen["collision"] or seen["floating"] or seen["sunk"])
    out[who] = {"limits": got, "distances": far}
    print(who, got, "median", round(float(np.median(far)), 2), "p90", round(float(np.quantile(far, .9)), 2), "max", round(max(far), 2))
(HERE / "results_parts/strict.json").write_text(json.dumps(out, default=float))
