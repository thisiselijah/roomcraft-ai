"""Scores results/system.json and results/unchecked.json with the judge -> results/scores.json, table.csv."""
import csv, json
from pathlib import Path
from exam import EXAM, R
from judge import Judge
from layout import load

j = Judge(load())
feasible = json.loads((R / "feasible.json").read_text())
out, table = {}, []
for name in ("before", "system", "unchecked"):
    if not (R / f"{name}.json").exists():
        continue
    runs = json.loads((R / f"{name}.json").read_text())
    totals = []
    for n, run in enumerate(runs, 1):
        rows = []
        for item, r in zip(EXAM, run):
            assert item[0] == r["text"]
            s = j.score(item, r["answer"])
            s.update(text=item[0], feasible=bool(feasible[item[0]]), seconds=r.get("seconds"), why=r.get("why"))
            rows.append(s)
            table.append({"condition": name, "run": n, **{k: s.get(k) for k in ("text", "feasible", "placed", "right_item", "right_place", "collision", "floating", "sunk", "usable", "hit_voxels", "in_solid", "through_wall", "seconds", "why")}})
        can = [r for r in rows if r["feasible"]]
        put = [r for r in can if r["placed"]]
        cannot = [r for r in rows if not r["feasible"]]
        totals.append({"feasible": len(can), "placed": len(put), "usable": sum(r["usable"] for r in put), "understood": sum(r["understood"] for r in put),
                       "collision": sum(r["collision"] for r in put), "bad_support": sum(r["bad_support"] for r in put),
                       "impossible": len(cannot), "refused": sum(not r["placed"] for r in cannot)})
    out[name] = totals
    print(name); [print("  ", t) for t in totals]
(R / "scores.json").write_text(json.dumps(out, indent=1))
with (R / "table.csv").open("w", encoding="utf-8-sig", newline="") as f:
    w = csv.DictWriter(f, table[0].keys()); w.writeheader(); w.writerows(table)
