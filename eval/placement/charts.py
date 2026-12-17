"""scores.json, system.json, unchecked.json of an exam -> chart_scores.png, chart_rooms.png"""
import json
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Patch
from plyfile import PlyData
from judge import Judge, ROOT
from exam import EXAM, NAME, R
from layout import load

plt.rcParams.update({"font.family": "Noto Sans CJK TC", "axes.unicode_minus": False, "svg.fonttype": "none"})
INK, SOFT, BLUE, ORANGE, GOOD, BAD = "#191919", "#666666", "#257de0", "#f47230", "#0aac23", "#dc3c3d"
S = json.loads((R / "scores.json").read_text())
runs = len(S["system"])
total = {c: {k: sum(r[k] for r in S[c]) for k in S[c][0]} for c in S}


def share(c, top, bottom):
    return total[c][top], total[c][bottom]


def rate(c):
    return f"{100 * total[c]['collision'] / total[c]['placed']:.0f}%"


HIGH = [("一次就能用\n（放對、沒撞、站穩；沒放算失敗）", "usable", "feasible"), ("放對東西、放對地方\n（有放的之中）", "understood", "placed"), ("放不下時會拒絕", "refused", "impossible")]
LOW = [("碰撞：撞到家具或穿牆\n（有放的之中）", "collision", "placed"), ("懸空或陷進地板\n（有放的之中）", "bad_support", "placed")]
fig, axes = plt.subplots(2, 1, figsize=(11, 7.6), height_ratios=[3, 2], sharex=True)
for ax, rows, title in zip(axes, (HIGH, LOW), ("越高越好", "越低越好")):
    for i, (label, top, bottom) in enumerate(rows):
        for c, colour, dy in (("system", BLUE, -.19), ("unchecked", ORANGE, .19)):
            a, b = share(c, top, bottom)
            v = 100 * a / b
            ax.barh(i + dy, v, .34, color=colour)
            ax.text(v + 1, i + dy, f"{v:.0f}%", va="center", color=INK, fontsize=14, fontweight="bold")
            ax.text(v + 10.5, i + dy, f"{a}/{b}", va="center", color=SOFT, fontsize=10.5)
    ax.set_yticks(range(len(rows)), [r[0] for r in rows], fontsize=12.5, color=INK, linespacing=1.35)
    ax.set_ylim(len(rows) - .5, -.5)
    ax.set_xlim(0, 121)
    ax.set_xticks([])
    ax.tick_params(length=0)
    ax.axvline(0, color="#c9c9c9", lw=1)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.set_title(title, loc="left", fontsize=13, color=SOFT, pad=6)
fig.suptitle(f"加上幾何檢查，碰撞從 {rate('unchecked')} 降到 {rate('system')}", x=.02, ha="left", fontsize=21, fontweight="bold", color=INK, y=.985)
fig.text(.02, .913, f"同一個系統、同一間掃描臥室、{len(EXAM)} 句中文指令，各跑 {runs} 輪", fontsize=12.5, color=SOFT)
fig.legend(handles=[Patch(color=BLUE, label="RoomCraft 完整系統"), Patch(color=ORANGE, label="關掉幾何檢查（語言模型自己決定位置）")],
           loc="upper left", bbox_to_anchor=(.013, .905), ncol=2, frameon=False, fontsize=12.5, handlelength=1, handleheight=1)
fig.text(.02, .018, f"{len(EXAM)} 句中 {S['system'][0]['feasible']} 句做得到、{S['system'][0]['impossible']} 句本來就放不下。由另外寫的評分程式，以掃描點雲判定；只測一間房間，考題由開發端自擬。", fontsize=10, color=SOFT)
fig.tight_layout(rect=(0, .045, 1, .86))
fig.savefig(R / "chart_scores.png", dpi=180)

# The same sentence, with and without the check, from above.
j = Judge(load())
v = PlyData.read(ROOT / "scene/room_filled/room_filled.ply")["vertex"].data
keep = v["z"] < 1.9
p, c = np.column_stack([v["x"], v["y"], v["z"]])[keep], np.column_stack([v["red"], v["green"], v["blue"]])[keep] / 255
order = np.argsort(p[:, 2])
p, c = p[order], c[order] * .55 + .45
system, control = (json.loads((R / f"{n}.json").read_text())[0] for n in ("system", "unchecked"))
SHOW = {"instructions": ["把辦公椅放在書桌旁邊", "把白色衣櫃放在床旁邊", "把狗放在床頭櫃旁邊"],
        "instructions2": ["把辦公椅放在床旁邊", "把白色衣櫃放在書桌旁邊", "牆邊給我一個白色衣櫃"]}[NAME]
fig, axes = plt.subplots(2, 3, figsize=(11.5, 11))
for col, text in enumerate(SHOW):
    for row, (rows, name) in enumerate(((control, "關掉檢查"), (system, "完整系統"))):
        ax = axes[row, col]
        a = next(r["answer"] for r in rows if r["text"] == text)
        seen = j.judge(a["asset"], a["pose"])
        ok = not (seen["collision"] or seen["floating"] or seen["sunk"])
        ax.scatter(p[:, 0], p[:, 1], s=1.2, c=c, linewidths=0, rasterized=True)
        ax.plot(*j.room.exterior.xy, color=SOFT, lw=1.5)
        ax.fill(*seen["hull"].exterior.xy, facecolor=(GOOD if ok else BAD) + "66", edgecolor=GOOD if ok else BAD, lw=3)
        why = "沒有碰撞" if ok else "穿牆" if seen["through_wall"] else "撞到家具"
        ax.set_title((f"「{text}」\n" if row == 0 else "") + f"{name}：{'✓' if ok else '✕'} {why}", fontsize=13, color=INK, pad=8, linespacing=1.4, fontfamily=["Noto Sans CJK TC", "DejaVu Sans"])
        ax.set_aspect("equal"); ax.axis("off")
        ax.set_xlim(-3.1, 1.35); ax.set_ylim(-.95, 4.95)
fig.suptitle("同一句話，有沒有檢查差在哪（俯視圖）", x=.02, ha="left", fontsize=20, fontweight="bold", color=INK)
fig.text(.02, .012, "色塊是新家具佔的範圍，灰線是牆。第 1 輪的實際結果，挑選三句作為示例。", fontsize=10.5, color=SOFT)
fig.tight_layout(rect=(0, .03, 1, .97))
fig.savefig(R / "chart_rooms.png", dpi=150)
