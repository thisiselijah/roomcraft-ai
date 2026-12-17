"""Quality report: a perfect synthetic room scores good; frames knocked out of place make the
consistency metric worse; grades follow the limits. Run: python -m room_recon.tests.test_quality
"""
import os
import tempfile

import numpy as np

from room_recon import quality
from room_recon.tests.test_holes_scene import scene_clean

FAILED = []


def check(name, ok, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'}  {name} {detail}")
    if not ok:
        FAILED.append(name)


def main():
    clean, _, _ = scene_clean()
    with tempfile.TemporaryDirectory() as tmp:
        rep = quality.compute(tmp, clean=clean, metres_per_unit=1.0, scale_method="a4")
        check("report written", os.path.exists(os.path.join(tmp, "quality.json")))
    m, g = rep["metrics"], rep["grades"]
    check("perfect room: consistency good", g["consistency_pct"] == "good", f"({m['consistency_pct']} %)")
    check("perfect room: flat floor", g["floor_sd_cm"] == "good", f"({m['floor_sd_cm']} cm)")
    check("A4 scale graded good", g["scale"] == "good")

    # Every frame a little out of place, as VGGT's frames are: up to 3 cm and 1.5 degrees, random.
    bad = {k: (v.copy() if isinstance(v, np.ndarray) else v) for k, v in clean.items()}
    rng = np.random.default_rng(0)
    for f in range(len(bad["grid_points"])):
        a = np.radians(rng.uniform(-1.5, 1.5))
        R = np.array([[1, 0, 0], [0, np.cos(a), -np.sin(a)], [0, np.sin(a), np.cos(a)]])
        shift = rng.uniform(-0.03, 0.03, 3)
        bad["grid_points"][f] = (bad["grid_points"][f].astype(np.float64) @ R.T + shift).astype(np.float32)
    with tempfile.TemporaryDirectory() as tmp:
        worse = quality.compute(tmp, clean=bad, metres_per_unit=1.0, scale_method="phone_height")
    check("misplaced frames: consistency clearly worse",
          worse["metrics"]["consistency_pct"] > max(3 * m["consistency_pct"], 0.3),
          f"({m['consistency_pct']} % -> {worse['metrics']['consistency_pct']} %)")
    check("phone-height scale graded fair", worse["grades"]["scale"] == "fair")

    check("grades: lower-is-better", [quality.grade("consistency_pct", v) for v in (0.15, 0.3, 0.5)] == ["good", "fair", "poor"])
    check("grades: higher-is-better", [quality.grade("coverage_pct", v) for v in (90, 60, 30)] == ["good", "fair", "poor"])
    print("ALL PASSED" if not FAILED else f"FAILED: {FAILED}")
    raise SystemExit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
