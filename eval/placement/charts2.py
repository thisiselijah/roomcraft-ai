"""results_parts/parts.json, strict.json, results_fill/fill.json -> four charts and two tables."""
import csv, json
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Patch
from plyfile import PlyData
from judge import ROOT, Judge
from layout import load

HERE = Path(__file__).resolve().parent
plt.rcParams.update({"font.family": ["Noto Sans CJK TC", "DejaVu Sans"], "axes.unicode_minus": False})
INK, SOFT, LINE, BLUE, ORANGE, GREY, RED = "#191919", "#666666", "#c9c9c9", "#257de0", "#f47230", "#c4c4c4", "#dc3c3d"


def bare(ax):
    for s in ax.spines.values():
        s.set_visible(False)
    ax.tick_params(length=0, colors=INK)


def head(fig, title, sub, foot, y=.975):
    fig.text(.02, y, title, fontsize=20, fontweight="bold", color=INK, va="top")
    fig.text(.02, y - .075, sub, fontsize=12, color=SOFT, va="top")
    fig.text(.02, .02, foot, fontsize=10, color=SOFT, va="bottom", linespacing=1.5)


# 1. Parts of the check switched off, one at a time.
P = json.loads((HERE / "results_parts/parts.json").read_text())
ROWS = [("all", "完整檢查"), ("no_walls", "關掉「牆壁」"), ("no_boxes", "關掉「家具外框」"), ("no_support", "關掉「支撐與重心」"), ("no_points", "關掉「掃描點」"), ("none", "四項全關")]


def counts(rows):
    can, put = [r for r in rows if r["doable"]], [r for r in rows if r["placed"]]
    return {"usable": (sum(r.get("usable", False) for r in can), len(can)), "collision": (sum(r["collision"] for r in put), len(put)),
            "bad_support": (sum(r["bad_support"] for r in put), len(put))}


C = {k: counts(v) for k, v in P.items()}
fig, axes = plt.subplots(1, 3, figsize=(12.5, 6), sharey=True, width_ratios=[1.15, 1, 1])
for ax, (key, title) in zip(axes, (("usable", "一次就能用（越高越好）"), ("collision", "碰撞（越低越好）"), ("bad_support", "懸空或陷進地板（越低越好）"))):
    for i, (name, _) in enumerate(ROWS):
        a, b = C[name][key]
        ax.barh(i, 100 * a / b, .52, color=BLUE if name == "all" else ORANGE)
        ax.text(100 * a / b + 2, i, f"{100 * a / b:.0f}%", va="center", fontsize=13, fontweight="bold", color=INK)
    ax.set_title(title, loc="left", fontsize=12.5, color=INK, pad=8)
    ax.set_xlim(0, 112); ax.set_ylim(len(ROWS) - .5, -.5); ax.set_xticks([])
    ax.set_yticks(range(len(ROWS)), [r[1] for r in ROWS], fontsize=13)
    bare(ax); ax.axvline(0, color=LINE, lw=1)
head(fig, "掃描點和支撐，是最關鍵的兩項檢查", "搜尋方法、語言模型、題目都相同，每次只關掉一項檢查",
     f"{len(P['all'])} 個不重複的擺放任務（{C['all']['usable'][1]} 個做得到，算「一次就能用」；碰撞與懸空只算有放的）。同一間臥室，各跑 1 次。\n牆壁、外框單獨關掉影響很小，因為掃描點也拍到了牆和家具，會互相補位。")
fig.tight_layout(rect=(0, .11, 1, .84), w_pad=2)
fig.savefig(HERE / "results_parts/chart_parts.png", dpi=170)
with (HERE / "results_parts/table.csv").open("w", encoding="utf-8-sig", newline="") as f:
    w = csv.writer(f); w.writerow(["condition", "usable", "doable", "collision", "bad_support", "placed"])
    w.writerows([k, *c["usable"], c["collision"][0], *c["bad_support"]] for k, c in C.items())

# 2. Whether the limit for "beside" decides the result.
T = json.loads((HERE / "results_parts/strict.json").read_text())
fig, ax = plt.subplots(figsize=(10.5, 6))
for who, colour, label in (("system", BLUE, "完整系統"), ("unchecked", ORANGE, "關掉幾何檢查")):
    xs = [float(k) * 100 for k in T[who]["limits"]]
    ys = [100 * v[1] / v[2] for v in T[who]["limits"].values()]
    ax.plot(xs, ys, color=colour, lw=2, marker="o", ms=8, mec="white", mew=2, solid_capstyle="round")
    ax.text(102, ys[-1], label, va="center", fontsize=13, fontweight="bold", color=INK)
    for x, y in zip(xs, ys):
        if x in (20, 30, 60):
            ax.text(x - (3 if x == 60 else 0), y + 3.5, f"{y:.0f}%", ha="center", fontsize=12, color=INK)
ax.axvline(60, color=SOFT, lw=1.5, ls=(0, (6, 4)), zorder=0)
ax.text(61, 50, "我們採用的標準\n60 公分", fontsize=11.5, color=SOFT, va="center")
ax.set_xlim(15, 122); ax.set_ylim(0, 100)
ax.set_xticks([20, 30, 40, 50, 60, 80, 100]); ax.set_yticks([0, 25, 50, 75, 100], ["0%", "25%", "50%", "75%", "100%"])
ax.grid(axis="y", color="#e6e6e6", lw=1); ax.set_axisbelow(True); bare(ax)
ax.set_xlabel("邊到邊幾公分內才算「旁邊」", fontsize=12, color=INK)
head(fig, "「旁邊」的標準訂嚴訂寬，結論都一樣", "一次就能用的比例，隨「旁邊」的距離標準變化",
     f"兩份考題中做得到的「旁邊、牆邊、窗邊」指令，共 {T['system']['limits']['0.6'][2]} 次。")
fig.tight_layout(rect=(0, .06, 1, .85))
fig.savefig(HERE / "results_parts/chart_strict.png", dpi=170)

# 3. Six pieces, one after another.
F = json.loads((HERE / "results_fill/fill.json").read_text())
n = len(F["system"])
fig, axes = plt.subplots(1, 2, figsize=(12, 6.3), sharey=True)
KINDS = (("ok", "擺好了", BLUE), ("no", "拒絕擺放", GREY), ("bad", "擺錯：碰撞、站不穩或放錯地方", RED))
for ax, who, title in zip(axes, ("system", "model"), ("RoomCraft 完整系統", "語言模型自己決定位置")):
    for s in range(6):
        rows = [r[s] for r in F[who]]
        share = {"ok": sum(r.get("usable", False) for r in rows), "no": sum(not r["placed"] for r in rows)}
        share["bad"] = n - sum(share.values())
        at = 0
        for key, _, colour in KINDS:
            v = 100 * share[key] / n
            if v:
                ax.bar(s + 1, v, .5, bottom=at, color=colour, edgecolor="white", lw=2)
                if v >= 10:
                    ax.text(s + 1, at + v / 2, f"{v:.0f}%", ha="center", va="center", fontsize=11.5, color=INK if key == "no" else "white")
            at += v
    ax.set_title(title, loc="left", fontsize=14, fontweight="bold", color=INK, pad=8)
    ax.set_xticks(range(1, 7), [f"第 {i} 件" for i in range(1, 7)], fontsize=11.5)
    ax.set_yticks([]); bare(ax); ax.axhline(0, color=LINE, lw=1)
rows = sum(F["system"], []); refused = [r for r in rows if not r["placed"]]
right = sum(not r["spot_left"] for r in refused)
put = [r for r in rows if r["placed"]]
head(fig, "連續放 6 件，系統沒有越放越糟", f"同一間臥室，{n} 組隨機順序，前面放的會留在房間裡",
     f"完整系統放了 {len(put)} 件，{sum(r['collision'] for r in put)} 件碰撞、{sum(r['bad_support'] for r in put)} 件站不穩，新家具之間沒有互撞。\n"
     f"拒絕的 {len(refused)} 次裡，{right} 次真的沒位置，{len(refused) - right} 次評分程式還找得到位置（全部拒絕中一半是大件的一桌四椅）。")
fig.legend(handles=[Patch(color=c, label=l) for _, l, c in KINDS], loc="upper left", bbox_to_anchor=(.013, .865), ncol=3, frameon=False, fontsize=12, handlelength=1, handleheight=1)
fig.tight_layout(rect=(0, .11, 1, .81), w_pad=3)
fig.savefig(HERE / "results_fill/chart_fill.png", dpi=170)
with (HERE / "results_fill/table.csv").open("w", encoding="utf-8-sig", newline="") as f:
    keys = ["text", "step", "placed", "usable", "right_place", "collision", "floating", "sunk", "spot_left", "seconds"]
    w = csv.writer(f); w.writerow(["who", "sequence", *keys])
    w.writerows([who, i + 1, *(r.get(k) for k in keys)] for who in F for i, q in enumerate(F[who]) for r in q)

# 4. One of those rooms from above.
import re
from fill import NAMES
BACK = {v: k for k, v in NAMES.items()}
pick = next(i for i, q in enumerate(F["system"]) if sum(r["placed"] for r in q) >= 5 and not any("桌四椅" in r["text"][:6] for r in q))
j = Judge(load())
v = PlyData.read(ROOT / "scene/room_filled/room_filled.ply")["vertex"].data
keep = v["z"] < 1.9
p, c = np.column_stack([v["x"], v["y"], v["z"]])[keep], np.column_stack([v["red"], v["green"], v["blue"]])[keep] / 255
order = np.argsort(p[:, 2]); p, c = p[order], c[order] * .5 + .5
fig, axes = plt.subplots(1, 2, figsize=(11, 8))
for ax, who, title in zip(axes, ("system", "model"), ("RoomCraft 完整系統", "語言模型自己決定位置")):
    ax.scatter(p[:, 0], p[:, 1], s=1.2, c=c, linewidths=0, rasterized=True)
    ax.plot(*j.room.exterior.xy, color=SOFT, lw=1.5)
    good, marks = 0, []
    for r in F[who][pick]:
        if not r["placed"]:
            continue
        name = BACK[re.match("把(.+?)放在", r["text"])[1]]
        hull = j.judge(name, r["pose"])["hull"]
        colour = BLUE if r["usable"] else RED
        good += r["usable"]
        ax.fill(*hull.exterior.xy, facecolor=colour + "66", edgecolor=colour, lw=2.5)
        x, y = hull.centroid.coords[0]
        while any(abs(x - a) < .35 and abs(y - b) < .35 for a, b in marks):
            x += .4
        marks.append((x, y))
        ax.text(x, y, f"{r['step']}", ha="center", va="center", fontsize=13, fontweight="bold", color=INK,
                bbox={"boxstyle": "circle,pad=.2", "fc": "white", "ec": "none"})
    ax.set_title(f"{title}\n放了 {sum(r['placed'] for r in F[who][pick])} 件，{good} 件擺好", loc="left", fontsize=14, color=INK, linespacing=1.4)
    ax.set_aspect("equal"); ax.axis("off")
    (x0, x1), (y0, y1) = ax.get_xlim(), ax.get_ylim()
xs = [a.get_xlim() for a in axes]; ys = [a.get_ylim() for a in axes]
for ax in axes:
    ax.set_xlim(min(a for a, _ in xs), max(b for _, b in xs)); ax.set_ylim(min(a for a, _ in ys), max(b for _, b in ys))
fig.suptitle("同樣的 6 句話放完之後（俯視圖）", x=.02, ha="left", fontsize=20, fontweight="bold", color=INK)
words = [f"{r['step']} {r['text']}" for r in F["system"][pick]]
fig.text(.02, .015, "藍＝擺好，紅＝碰撞、站不穩或放錯地方，灰線＝牆。挑選的一組示例。\n" + "　".join(words[:3]) + "\n" + "　".join(words[3:]), fontsize=10.5, color=SOFT, linespacing=1.6)
fig.tight_layout(rect=(0, .09, 1, .98))
fig.savefig(HERE / "results_fill/chart_room.png", dpi=150)
print({k: c for k, c in C.items()}, pick, len(refused), right, sum("桌四椅" in r["text"] for r in refused), sum(r["usable"] for r in put))
