"""Quality report: is this reconstruction good enough to hand on? No ground truth needed.

Metrics (each graded good / fair / poor):
  consistency  how far apart different frames put the same surface, as a share of the viewing
               distance (median over frames). VGGT's errors show up as frames disagreeing, so
               this tracks accuracy: on three TUM sequences with ground truth it ranked them in
               the same order as the true camera error (0.16 % -> 1.9 cm, 0.21 % -> 3.1 cm,
               0.28 % -> 5.6 cm); an office video that looked badly broken scored 0.46 %.
  coverage     share of the room's expected surfaces (floor, walls, object faces next to
               seen space) that was seen; the rest are holes (fill_holes).
  floor        spread (std) of the floor points around z = 0, in cm.
  scale        A4 sheet (about 1-2 %) or phone height (about 6 %).
Overall grade = the worst of consistency, coverage and floor. Each poor or fair metric comes
with a plain-language hint on how to film better.

Usage:
    python -m room_recon.quality --run D        # prints and writes D/quality.json
"""
import argparse
import json
import os

import numpy as np
from scipy.spatial import cKDTree

from room_recon.geometry import camera_centers

# (good if below/above, poor if beyond); chosen from the runs above, revisit with more data.
LIMITS = {
    "consistency_pct": (0.22, 0.4),  # lower is better
    "coverage_pct": (80.0, 50.0),    # higher is better
    "floor_sd_cm": (1.5, 2.5),       # lower is better
}
HIGHER_IS_BETTER = {"coverage_pct"}
ORDER = ["good", "fair", "poor"]
HINTS = {
    "consistency_pct": "畫面之間對不太起來：走慢一點、不要快速轉頭，多拍有紋理的東西（白牆、玻璃、反光螢幕最難）",
    "coverage_pct": "很多地方沒拍到：照「進階」分頁的補拍指引補拍，或下次拍時繞完整一圈、鏡頭稍微朝下",
    "floor_sd_cm": "地板不夠平：拍攝時讓地板多出現在畫面裡，避開反光的地板",
    "scale": "尺寸是用手機高度估的（約 ±6%）：要更準，拍攝開頭在地上放一張 A4 紙拍 2～3 秒",
}


def grade(name, value):
    if value is None or not np.isfinite(value):
        return None
    good, poor = LIMITS[name]
    if name in HIGHER_IS_BETTER:
        return "good" if value >= good else ("poor" if value < poor else "fair")
    return "good" if value <= good else ("poor" if value > poor else "fair")


def consistency(clean, n_frames=20, stride=15, k=16, max_rel=0.3):
    """Median over frames of the median distance from a frame's points to the surface the other
    frames saw there, relative to the distance from the camera. The surface is the plane through
    the point's k nearest points from other frames (point-to-plane, so the sampling gaps between
    points do not count as disagreement). Neighbouring frames (index +-2) are left out: they
    share nearly the same view and agree trivially. Returns (share, gap in model units)."""
    ext = clean["extrinsic"].astype(np.float64)
    cc = camera_centers(ext)
    h = float(np.median(cc[:, 2]))
    gp, keep = clean["grid_points"], clean["grid_keep"]
    n = len(gp)
    pts = [gp[f][keep[f]][::stride].astype(np.float64) for f in range(n)]
    sizes = [len(p) for p in pts]
    if n < 4 or sum(sizes) < 1000:
        return float("nan"), float("nan")
    allp = np.vstack(pts)
    owner = np.repeat(np.arange(n), sizes)
    tree = cKDTree(allp)
    rel, absd = [], []
    for f in range(0, n, max(1, n // n_frames)):
        q = pts[f][::3]
        if len(q) < 50:
            continue
        d, i = tree.query(q, k=k, distance_upper_bound=max_rel * h)
        found = np.isfinite(d)
        i = np.minimum(i, len(allp) - 1)
        w = (found & (np.abs(owner[i] - f) > 2)).astype(np.float64)
        cnt = w.sum(axis=1)
        ok = cnt >= 5
        if ok.sum() < 50:
            continue
        X, w, cnt, qq = allp[i[ok]], w[ok], cnt[ok], q[ok]
        mean = (w[..., None] * X).sum(axis=1) / cnt[:, None]
        D = X - mean[:, None]
        cov = np.einsum("mk,mki,mkj->mij", w, D, D) / cnt[:, None, None]
        normal = np.linalg.eigh(cov)[1][:, :, 0]
        dist = np.abs(np.einsum("mi,mi->m", qq - mean, normal))
        rel.append(np.median(dist / np.linalg.norm(qq - cc[f], axis=1)))
        absd.append(np.median(dist))
    if not rel:
        return float("nan"), float("nan")
    return float(np.median(rel)), float(np.median(absd))


def compute(run_dir, clean=None, metres_per_unit=None, scale_method=None):
    """Quality report dict for a run (see module doc). Writes run_dir/quality.json."""
    from room_recon.clean_walls import load

    if clean is None:
        clean = load(os.path.join(run_dir, "clean", "clean.npz"))
    if metres_per_unit is None:
        path = os.path.join(run_dir, "export", "scale.json")
        if os.path.exists(path):
            with open(path) as f:
                s = json.load(f)
            metres_per_unit, scale_method = s["metres_per_unit"], s["method"]
    cam_h = float(np.median(camera_centers(clean["extrinsic"].astype(np.float64))[:, 2]))
    to_cm = 100 * (metres_per_unit if metres_per_unit else 1.4 / cam_h)

    rel, gap = consistency(clean)
    z = np.asarray(clean["world_points"][:, 2], np.float64)
    floor = z[np.abs(z) < 0.05 * cam_h]
    floor_sd = float(floor.std() * to_cm) if len(floor) > 100 else float("nan")
    coverage = float("nan")
    holes = os.path.join(run_dir, "holes", "holes.json")
    if os.path.exists(holes):
        with open(holes) as f:
            coverage = 100 * (1 - json.load(f)["hole_share"])
    frames = {"used": int(len(clean["extrinsic"]))}
    fj = os.path.join(run_dir, "frames", "frames.json")
    if os.path.exists(fj):
        with open(fj) as f:
            cands = json.load(f).get("candidates", [])
        if cands:
            frames["blurry_share"] = round(sum(c["blurry"] for c in cands) / len(cands), 3)

    metrics = {
        "consistency_pct": round(rel * 100, 2) if np.isfinite(rel) else None,
        "consistency_cm": round(gap * to_cm, 1) if np.isfinite(gap) else None,
        "coverage_pct": round(coverage, 1) if np.isfinite(coverage) else None,
        "floor_sd_cm": round(floor_sd, 1) if np.isfinite(floor_sd) else None,
    }
    grades = {k: grade(k, metrics[k]) for k in LIMITS}
    grades["scale"] = "good" if scale_method == "a4" else ("fair" if scale_method else None)
    graded = [g for k, g in grades.items() if k != "scale" and g]
    overall = max(graded, key=ORDER.index) if graded else None
    hints = [HINTS[k] for k, g in grades.items() if g in ("fair", "poor")]
    report = {"overall": overall, "grades": grades, "metrics": metrics, "frames": frames,
              "scale_method": scale_method, "hints": hints, "limits": LIMITS}
    with open(os.path.join(run_dir, "quality.json"), "w") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True)
    rep = compute(ap.parse_args().run)
    print(json.dumps(rep, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
