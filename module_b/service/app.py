"""HTTP service for Module B: furniture photo -> metric colored point cloud.

Wraps Module B's scripts (module_b/pipeline/) as asynchronous jobs:
  - parametric: hard-surface templates (build_parametric_furniture.py), CPU only
  - sf3d: Stable Fast 3D single-image reconstruction (image_to_pointcloud.py)
  - multi: YOLO11 instance segmentation, then SF3D per instance
    (multi_object_image_to_pointcloud.py); every instance keeps its own object_id

and the follow-up tools:
  - preview_pointcloud.py renders a PNG of every result
  - prepare_rgba_input.py cleans transparent inputs before SF3D (optional)
  - convert_mesh_to_pointcloud.py --dimensions-m calibrates a normalized SF3D
    result (or one instance of a multi result) to its real size afterwards
  - merge_with_module_a.py merges furniture, aligned with 4x4 matrices, into a
    Module A room point cloud

API:
    POST   /furniture                      photo + options -> 202 {id, status}
    POST   /classify                       which template "auto" would pick (dry run)
    GET    /furniture                      all items, newest first
    GET    /furniture/{id}                 one item (status, parts, files)
    POST   /furniture/{id}/calibrate       real size for a normalized result or part
    GET    /furniture/{id}/files/{path}    an output file (PLY, GLB, PNG, JSON)
    DELETE /furniture/{id}                 remove an item and its files
    POST   /exports                        merge placed furniture into a room PLY
    GET    /exports/{id}/files/{path}      merged PLY and its transforms
    GET    /templates                      furniture types and route availability
    GET    /health

Outputs are Module B's native format: binary PLY with x y z, nx ny nz, RGBA
and a per-part object_id. Items are Y-up in their own frame
(`module_b_metric_local` when in meters); exports are in the room's frame.

Environment:
    MODULE_B_DATA_DIR   where items are stored (default: ./data)
    MODULE_B_PYTHON     interpreter for the CPU scripts (default: this one)
    MODULE_B_TOKEN      if set, requests must send "Authorization: Bearer <token>"
    MODULE_B_TIMEOUT_S  per-job timeout for templates (default: 300)
    MODULE_B_DEVICE     torch device for SF3D / YOLO: cuda, mps, cpu or auto (default: auto
                        = cuda if nvidia-smi exists, mps on Apple Silicon, else cpu)
    MODULE_B_SF3D_PYTHON  Python with SF3D (and ultralytics) installed (default: module_b/.venv-sf3d/bin/python)
    MODULE_B_SF3D_DIR     official stable-fast-3d checkout (default: module_b/third_party/stable-fast-3d)
    MODULE_B_SF3D_RUNNER  replacement for <SF3D_DIR>/run.py (tests, compatible runners)
    MODULE_B_SF3D_TIMEOUT_S  per-job timeout for SF3D and multi (default: 1800)
    MODULE_B_SEG_MODEL  YOLO segmentation weights (default: module_b/models/yolo11s-seg.pt)
    MODULE_B_SCENE_DIR  Module A rooms, <id>/<id>.ply (default: ../../scene)
    MODULE_B_OBJECT_DIR bundled object point clouds, <id>/pointcloud.ply (default: ../../object)
"""

from __future__ import annotations

import json
import os
import platform
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

import numpy as np
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from plyfile import PlyData
from pydantic import BaseModel, Field

SERVICE_DIR = Path(__file__).resolve().parent
MODULE_B_DIR = SERVICE_DIR.parent
REPO_DIR = MODULE_B_DIR.parent
PIPELINE_DIR = MODULE_B_DIR / "pipeline"
sys.path.insert(0, str(PIPELINE_DIR))

from convert_mesh_to_pointcloud import merge_display_glbs, write_binary_ply  # noqa: E402  (Module B's writers)

TEMPLATE_ENTRYPOINT = PIPELINE_DIR / "build_parametric_furniture.py"
SF3D_ENTRYPOINT = PIPELINE_DIR / "image_to_pointcloud.py"
MULTI_ENTRYPOINT = PIPELINE_DIR / "multi_object_image_to_pointcloud.py"
CONVERTER = PIPELINE_DIR / "convert_mesh_to_pointcloud.py"
PREVIEW = PIPELINE_DIR / "preview_pointcloud.py"
PREPARE_RGBA = PIPELINE_DIR / "prepare_rgba_input.py"
MERGE = PIPELINE_DIR / "merge_with_module_a.py"

DATA_DIR = Path(os.environ.get("MODULE_B_DATA_DIR", SERVICE_DIR / "data")).resolve()
PYTHON = os.environ.get("MODULE_B_PYTHON", sys.executable)
TOKEN = os.environ.get("MODULE_B_TOKEN") or None
TIMEOUT_S = float(os.environ.get("MODULE_B_TIMEOUT_S", "300"))
SF3D_PYTHON = Path(os.environ.get("MODULE_B_SF3D_PYTHON", MODULE_B_DIR / ".venv-sf3d/bin/python"))
SF3D_DIR = Path(os.environ.get("MODULE_B_SF3D_DIR", MODULE_B_DIR / "third_party/stable-fast-3d"))
SF3D_RUNNER = Path(os.environ["MODULE_B_SF3D_RUNNER"]) if os.environ.get("MODULE_B_SF3D_RUNNER") else None
SF3D_TIMEOUT_S = float(os.environ.get("MODULE_B_SF3D_TIMEOUT_S", "1800"))
SEG_MODEL = Path(os.environ.get("MODULE_B_SEG_MODEL", MODULE_B_DIR / "models/yolo11s-seg.pt"))
SCENE_DIR = Path(os.environ.get("MODULE_B_SCENE_DIR", REPO_DIR / "scene"))
OBJECT_DIR = Path(os.environ.get("MODULE_B_OBJECT_DIR", REPO_DIR / "object"))
DEVICES = ("cuda", "mps", "cpu")


def _resolve_device(value: str) -> str:
    value = value.strip().lower() or "auto"
    if value in DEVICES:
        return value
    if value != "auto":
        raise SystemExit(f"MODULE_B_DEVICE must be one of {', '.join(DEVICES)} or auto, not {value!r}")
    if shutil.which("nvidia-smi"):
        return "cuda"
    if sys.platform == "darwin" and platform.machine() == "arm64":
        return "mps"
    return "cpu"


DEVICE = _resolve_device(os.environ.get("MODULE_B_DEVICE", "auto"))
SETUP_SCRIPT = "setup/setup_sf3d_mac.sh" if sys.platform == "darwin" else "setup/setup_sf3d.sh"


def sf3d_status() -> dict[str, Any]:
    """Whether the SF3D route can run here, and why not."""
    runner = SF3D_RUNNER or SF3D_DIR / "run.py"
    reason = None
    if not runner.is_file():
        reason = f"SF3D is not installed ({runner} missing); run module_b/{SETUP_SCRIPT}"
    elif not SF3D_PYTHON.is_file():
        reason = f"SF3D Python not found: {SF3D_PYTHON}"
    elif DEVICE == "cuda" and not shutil.which("nvidia-smi"):
        reason = "device is cuda but no NVIDIA driver (nvidia-smi) was found"
    return {"available": reason is None, "device": DEVICE, "reason": reason}


@lru_cache(maxsize=1)
def _has_ultralytics() -> bool:
    if not SF3D_PYTHON.is_file():
        return False
    probe = "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('ultralytics') else 1)"
    return subprocess.run([str(SF3D_PYTHON), "-c", probe], check=False).returncode == 0


def multi_status() -> dict[str, Any]:
    """Whether the multi-object route (YOLO11 + SF3D) can run here."""
    sf3d = sf3d_status()
    reason = sf3d["reason"]
    if reason is None and SF3D_RUNNER is not None:
        reason = "the multi-object route needs the real SF3D (MODULE_B_SF3D_RUNNER is set)"
    if reason is None and not _has_ultralytics():
        reason = f"ultralytics is not installed in {SF3D_PYTHON}; run module_b/{SETUP_SCRIPT}"
    if reason is None and not SEG_MODEL.is_file():
        reason = f"segmentation weights missing: {SEG_MODEL}; run module_b/{SETUP_SCRIPT}"
    return {"available": reason is None, "device": DEVICE, "reason": reason, "labels": ["table", "chair"]}


# Mirrors build_parametric_furniture.SUPPORTED_TYPES (not imported, so the
# service doesn't load cv2 in its own process).
FURNITURE_TYPES = (
    "bed", "wardrobe", "shelf", "table", "desk", "chair", "bookshelf",
    "open_shelf", "drawer_cabinet", "cabinet", "tv_stand", "nightstand",
)
IMAGE_TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
MAX_IMAGE_BYTES = 15 * 1024 * 1024
LAYOUT_GAP_M = 0.15  # space between the instances of a multi-object result

Status = Literal["queued", "running", "succeeded", "failed"]
Method = Literal["parametric", "sf3d", "multi"]
Category = Literal["Seating", "Tables", "Beds", "Storage", "Decor"]
Remesh = Literal["none", "triangle", "quad"]
Vec3 = tuple[float, float, float]


# --- Models -------------------------------------------------------------------


class Part(BaseModel):
    """One independently movable piece: a template part or a detected instance."""

    name: str
    label: str | None = None
    object_id: int
    ply: str
    """This part alone, under /furniture/{id}/files/."""
    glb: str | None = None
    mesh: str | None = None
    """Display GLB of this part, in the same frame as `ply` (node "object_<object_id>")."""
    metric: bool = True
    size: Vec3 | None = None
    """Bounding-box extents (x, y, z) of the part's point cloud."""
    offset: Vec3 = (0.0, 0.0, 0.0)
    """Where the part sits in the item's combined PLY (multi-object layout)."""
    confidence: float | None = None
    """Segmentation confidence (multi-object)."""


class Item(BaseModel):
    id: str
    name: str
    status: Status
    method: Method = "parametric"
    device: str | None = None
    """Torch device used for SF3D / YOLO."""
    category: Category | None = None
    """Catalog category chosen by the user (SF3D, multi); templates derive it from the type."""
    metric: bool = True
    """Whether the combined PLY is in meters (SF3D without a size stays normalized)."""
    created_at: float
    finished_at: float | None = None
    error: str | None = None
    requested_type: str
    selected_type: str | None = None
    selection_method: str | None = None
    selection_confidence: float | None = None
    selection_explanation: str | None = None
    dimensions_m: Vec3 | None = None
    """Width, height, depth (bed: length) in meters, as requested."""
    parameters: dict[str, Any] = {}
    image: str
    """The uploaded photo, under /furniture/{id}/files/."""
    input_used: str | None = None
    """The image actually reconstructed (after prepare_rgba_input.py)."""
    ply: str | None = None
    """All parts in one PLY (object_id per part)."""
    glb: str | None = None
    mesh: str | None = None
    """Display GLB in the combined PLY's frame, one node "object_<id>" per part (web-ui draws it)."""
    manifest: str | None = None
    preview: str | None = None
    segmentation_preview: str | None = None
    parts: list[Part] = []
    point_count: int | None = None
    aabb_min: Vec3 | None = None
    aabb_max: Vec3 | None = None
    warnings: list[str] = []
    version: int = 0
    """Bumped when the PLY is regenerated (calibration); file names include it."""


# --- Storage ------------------------------------------------------------------

_lock = threading.Lock()
HEX32 = re.compile(r"^[0-9a-f]{32}$")
SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def _item_dir(item_id: str) -> Path:
    if not HEX32.match(item_id):
        raise HTTPException(404, "item not found")
    return DATA_DIR / item_id


def _save(item: Item) -> None:
    path = _item_dir(item.id) / "item.json"
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(item.model_dump_json(indent=2), encoding="utf-8")
    tmp.replace(path)


def _load(item_id: str) -> Item:
    path = _item_dir(item_id) / "item.json"
    if not path.is_file():
        raise HTTPException(404, "item not found")
    return Item.model_validate_json(path.read_text(encoding="utf-8"))


def _update(item_id: str, **changes: Any) -> Item:
    with _lock:
        item = _load(item_id).model_copy(update=changes)
        _save(item)
        return item


def _all_items() -> list[Item]:
    items = []
    for path in DATA_DIR.glob("*/item.json"):
        try:
            items.append(Item.model_validate_json(path.read_text(encoding="utf-8")))
        except ValueError:
            continue  # half-written or foreign file
    return sorted(items, key=lambda it: it.created_at, reverse=True)


# --- Helpers --------------------------------------------------------------------


def _rel(path: Path | str, root: Path) -> str:
    return Path(path).resolve().relative_to(root.resolve()).as_posix()


def _run_logged(command: list[str], log: Path, timeout: float, env: dict[str, str] | None = None) -> None:
    """Run a Module B script, appending to the job log; raise with its last lines."""
    with log.open("a", encoding="utf-8") as stream:
        stream.write("\n$ " + " ".join(command) + "\n")
        stream.flush()
        proc = subprocess.run(command, cwd=MODULE_B_DIR, stdout=stream, stderr=subprocess.STDOUT,
                              timeout=timeout, check=False, env=env)
    if proc.returncode != 0:
        tail = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-6:]
        raise RuntimeError("\n".join(tail) or f"exit code {proc.returncode}")


def _read_ply(path: Path) -> np.ndarray:
    return PlyData.read(str(path))["vertex"].data


def _bounds(vertex: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    xyz = np.column_stack([vertex["x"], vertex["y"], vertex["z"]]).astype(float)
    return xyz.min(axis=0), xyz.max(axis=0)


def _columns(vertex: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    names = vertex.dtype.names or ()
    points = np.column_stack([vertex["x"], vertex["y"], vertex["z"]]).astype(np.float64)
    normals = (np.column_stack([vertex["nx"], vertex["ny"], vertex["nz"]]).astype(np.float64)
               if "nx" in names else np.zeros_like(points))
    alpha = vertex["alpha"] if "alpha" in names else np.full(len(points), 255)
    rgba = (np.column_stack([vertex["red"], vertex["green"], vertex["blue"], alpha]).astype(np.uint8)
            if "red" in names else np.tile(np.array([180, 180, 180, 255], np.uint8), (len(points), 1)))
    ids = (np.asarray(vertex["object_id"], dtype=np.int64) if "object_id" in names
           else np.ones(len(points), dtype=np.int64))
    return points, normals, rgba, ids


def _preview(item_dir: Path, ply_rel: str, name: str, log: Path) -> str | None:
    """preview_pointcloud.py; a failed preview never fails the item."""
    target = item_dir / name
    try:
        _run_logged([PYTHON, str(PREVIEW), str(item_dir / ply_rel), str(target), "--title", ""], log, 120)
    except Exception:  # noqa: BLE001
        return None
    return _rel(target, item_dir) if target.is_file() else None


def _ply_summary(path: Path) -> dict[str, Any]:
    lo, hi = _bounds(_read_ply(path))
    return {"aabb_min": tuple(lo.tolist()), "aabb_max": tuple(hi.tolist())}


# --- Jobs ----------------------------------------------------------------------------


def _collect_template(item_dir: Path, out: Path) -> dict[str, Any]:
    manifest_path = out / "scene_manifest.json"
    if not manifest_path.is_file():
        raise RuntimeError("Module B finished without writing scene_manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    dispatch_path = out / "parametric_dispatch.json"
    dispatch = json.loads(dispatch_path.read_text(encoding="utf-8")) if dispatch_path.is_file() else {}
    complete = sorted(out.glob("*_complete.ply"))
    if not complete:
        raise RuntimeError("Module B finished without writing *_complete.ply")

    parts = []
    for obj in manifest.get("objects", []):
        ply = Path(obj["ply"])
        if not ply.is_file():
            continue
        lo, hi = _bounds(_read_ply(ply))
        parts.append(Part(name=obj["name"], label=obj.get("label"), object_id=int(obj["object_id"]),
                          ply=_rel(ply, item_dir), glb=_rel(obj["glb"], item_dir) if obj.get("glb") else None,
                          size=tuple((hi - lo).tolist())))
    warnings = [w for w in (manifest.get("warning"),) if w]
    assumptions = manifest.get("test_assumptions") or {}
    if assumptions.get("dimension_status"):
        warnings.append(str(assumptions["dimension_status"]))
    complete_glb = complete[0].with_suffix(".glb")
    # Template parts are built in the item's frame: their meshes combine as they are.
    display = _merge_meshes(item_dir, out / "display.glb", [
        (Path(obj["glb"]), int(obj["object_id"]), np.asarray(obj.get("transform", np.eye(4)), dtype=float))
        for obj in manifest.get("objects", []) if obj.get("glb")
    ])
    vertex = _read_ply(complete[0])
    lo, hi = _bounds(vertex)
    return {
        "selected_type": dispatch.get("selected_type"),
        "selection_method": dispatch.get("selection_method"),
        "selection_confidence": dispatch.get("selection_confidence"),
        "selection_explanation": dispatch.get("selection_explanation"),
        "ply": _rel(complete[0], item_dir),
        "glb": _rel(complete_glb, item_dir) if complete_glb.is_file() else None,
        "mesh": display,
        "manifest": _rel(manifest_path, item_dir),
        "parts": parts,
        "point_count": len(vertex),
        "aabb_min": tuple(lo.tolist()),
        "aabb_max": tuple(hi.tolist()),
        "warnings": list(dict.fromkeys(warnings)),
    }


def _run_template(item: Item, item_dir: Path, out: Path, log: Path) -> dict[str, Any]:
    p = item.parameters
    command = [
        PYTHON, str(TEMPLATE_ENTRYPOINT), str(item_dir / item.image),
        "--type", item.requested_type,
        "--dimensions-m", *(str(v) for v in item.dimensions_m or ()),
        "--shelf-count", str(p["shelf_count"]),
        "--drawer-count", str(p["drawer_count"]),
        "--door-count", str(p["door_count"]),
        "--drawer-open-m", str(p["drawer_open_m"]),
        "--output-dir", str(out),
    ]
    if p.get("points"):
        command += ["--points", str(p["points"])]
    if p.get("mattress_dimensions_m"):
        command += ["--mattress-dimensions-m", *(str(v) for v in p["mattress_dimensions_m"])]
    _run_logged(command, log, TIMEOUT_S)
    return _collect_template(item_dir, out)


def _sf3d_env() -> dict[str, str]:
    env = dict(os.environ)
    if DEVICE == "mps":
        env.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")  # CPU fallback for ops MPS lacks
    return env


def _run_sf3d(item: Item, item_dir: Path, out: Path, log: Path) -> dict[str, Any]:
    p = item.parameters
    source = item_dir / item.image
    input_used = None
    if p.get("prepare_rgba"):
        prepared = item_dir / "input_prepared.png"
        _run_logged([PYTHON, str(PREPARE_RGBA), str(source), str(prepared),
                     "--alpha-floor", str(p["alpha_floor"]), "--margin", str(p["margin"])], log, 120)
        source, input_used = prepared, _rel(prepared, item_dir)
    command = [
        PYTHON, str(SF3D_ENTRYPOINT), str(source),
        "--output-dir", str(out),
        "--points", str(p["points"]),
        "--device", DEVICE,
        "--texture-resolution", str(p["texture_resolution"]),
        "--foreground-ratio", str(p["foreground_ratio"]),
        "--remesh", p["remesh"],
        "--target-vertex-count", str(p["target_vertex_count"]),
        "--sf3d-python", str(SF3D_PYTHON),
        "--sf3d-dir", str(SF3D_DIR),
    ]
    if SF3D_RUNNER:
        command += ["--sf3d-runner", str(SF3D_RUNNER)]
    if item.dimensions_m:
        command += ["--dimensions-m", *(str(v) for v in item.dimensions_m)]
    _run_logged(command, log, SF3D_TIMEOUT_S, _sf3d_env())

    plys = sorted(out.glob("*/*.ply"))
    if not plys:
        raise RuntimeError("SF3D finished without writing a PLY")
    ply = plys[0]
    meta_path = ply.with_name(ply.name + ".json")
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
    metric = meta.get("units") == "meter"
    vertex = _read_ply(ply)
    lo, hi = _bounds(vertex)
    glb = ply.with_suffix(".glb")
    display = _existing(_display_path(glb), item_dir)
    warnings = ["Shape and hidden sides are inferred by SF3D from a single photo."]
    if not metric:
        warnings.append("No real size given: the point cloud is normalized; calibrate it to place it.")
    processed = ply.with_name(f"{ply.stem}_processed.png")
    return {
        "input_used": input_used,
        "metric": metric,
        "ply": _rel(ply, item_dir),
        "glb": _rel(glb, item_dir) if glb.is_file() else None,
        "mesh": display,
        "segmentation_preview": _rel(processed, item_dir) if processed.is_file() else None,
        "parts": [Part(name=item.name, object_id=1, ply=_rel(ply, item_dir),
                       glb=_rel(glb, item_dir) if glb.is_file() else None, mesh=display,
                       metric=metric, size=tuple((hi - lo).tolist()))],
        "point_count": len(vertex),
        "aabb_min": tuple(lo.tolist()),
        "aabb_max": tuple(hi.tolist()),
        "warnings": warnings,
    }


def _display_path(path: Path) -> Path:
    """Where a PLY's (or source GLB's) display mesh goes: <stem>_display.glb next to it."""
    return path.with_name(f"{path.stem}_display.glb")


def _existing(path: Path, item_dir: Path) -> str | None:
    return _rel(path, item_dir) if path.is_file() else None


def _merge_meshes(item_dir: Path, target: Path, sources: list[tuple[Path, int, np.ndarray]]) -> str | None:
    """One display GLB from parts' meshes; a failure only leaves the item without one."""
    if not sources or not all(path.is_file() for path, _, _ in sources):
        return None
    try:
        merge_display_glbs(sources, target)
    except Exception:  # noqa: BLE001
        return None
    return _existing(target, item_dir)


def _calibrate_glb(glb: Path, target: Path, object_id: int, size: Vec3, points: int, log: Path) -> None:
    """convert_mesh_to_pointcloud.py --dimensions-m: real width/height/depth, base on y = 0.

    Also writes the calibrated display mesh (`_display_path(target)`).
    """
    _run_logged([str(SF3D_PYTHON) if SF3D_PYTHON.is_file() else PYTHON, str(CONVERTER), str(glb), str(target),
                 "--points", str(points), "--object-id", str(object_id),
                 "--dimensions-m", *(str(v) for v in size),
                 "--mesh-out", str(_display_path(target))], log, 300)


def _translation(offset: Vec3) -> np.ndarray:
    matrix = np.eye(4)
    matrix[:3, 3] = offset
    return matrix


def _layout(item_dir: Path, parts: list[Part], version: int) -> dict[str, Any]:
    """Combine instance PLYs side by side along x into one PLY (object_ids kept)."""
    cursor = 0.0
    clouds = []
    laid_out = []
    metric = all(part.metric for part in parts)
    for part in parts:
        vertex = _read_ply(item_dir / part.ply)
        points, normals, rgba, _ = _columns(vertex)
        lo, hi = points.min(axis=0), points.max(axis=0)
        offset = np.array([cursor - lo[0], -lo[1], -(lo[2] + hi[2]) / 2])
        cursor += (hi[0] - lo[0]) + LAYOUT_GAP_M
        clouds.append((points + offset, normals, rgba, np.full(len(points), part.object_id)))
        laid_out.append(part.model_copy(update={"offset": tuple(offset.tolist()),
                                                "size": tuple((hi - lo).tolist())}))
    # Center the row on x = 0.
    shift = np.array([-(cursor - LAYOUT_GAP_M) / 2, 0.0, 0.0])
    laid_out = [p.model_copy(update={"offset": tuple((np.array(p.offset) + shift).tolist())}) for p in laid_out]
    points = np.concatenate([c[0] for c in clouds]) + shift
    target = item_dir / f"combined_v{version}.ply"
    display = _merge_meshes(item_dir, target.with_suffix(".glb"), [
        (item_dir / part.mesh, part.object_id, _translation(part.offset)) for part in laid_out if part.mesh
    ] if all(part.mesh for part in laid_out) else [])
    write_binary_ply(target, points, np.concatenate([c[1] for c in clouds]),
                     np.concatenate([c[2] for c in clouds]), np.concatenate([c[3] for c in clouds]),
                     "module_b_metric_local" if metric else "module_b_object_local",
                     "meter" if metric else "normalized")
    return {
        "metric": metric,
        "ply": _rel(target, item_dir),
        "mesh": display,
        "parts": laid_out,
        "point_count": len(points),
        "aabb_min": tuple(points.min(axis=0).tolist()),
        "aabb_max": tuple(points.max(axis=0).tolist()),
    }


def _run_multi(item: Item, item_dir: Path, out: Path, log: Path) -> dict[str, Any]:
    p = item.parameters
    command = [
        str(SF3D_PYTHON), str(MULTI_ENTRYPOINT), str(item_dir / item.image),
        "--output-dir", str(out),
        "--seg-model", str(SEG_MODEL),
        "--confidence", str(p["confidence"]),
        "--points", str(p["points"]),
        "--device", DEVICE,
    ]
    if p.get("reuse_class_prototypes"):
        command.append("--reuse-class-prototypes")
    _run_logged(command, log, SF3D_TIMEOUT_S, _sf3d_env())
    manifests = sorted(out.glob("*/scene_manifest.json"))
    if not manifests:
        raise RuntimeError("multi-object run finished without a scene_manifest.json")
    manifest_path = manifests[0]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    sizes = p.get("sizes") or {}
    parts = []
    for obj in manifest["objects"]:
        glb, ply = Path(obj["glb"]), Path(obj["ply"])
        display = _display_path(glb)
        size = sizes.get(obj["label"])
        metric = False
        if size:
            metric_ply = item_dir / "metric" / f"{obj['name']}.ply"
            _calibrate_glb(glb, metric_ply, int(obj["object_id"]), tuple(size), p["points"], log)
            ply, metric, display = metric_ply, True, _display_path(metric_ply)
        parts.append(Part(name=obj["name"], label=obj["label"], object_id=int(obj["object_id"]),
                          ply=_rel(ply, item_dir), glb=_rel(glb, item_dir), mesh=_existing(display, item_dir),
                          metric=metric, confidence=obj.get("confidence")))
    combined = _layout(item_dir, parts, 0)
    seg = manifest_path.parent / "segmentation_preview.png"
    warnings = ["Shapes and hidden sides are inferred by SF3D from cut-outs of one photo."]
    if not combined["metric"]:
        warnings.append("Some instances have no real size; calibrate them to place the set.")
    return {
        **combined,
        "manifest": _rel(manifest_path, item_dir),
        "segmentation_preview": _rel(seg, item_dir) if seg.is_file() else None,
        "warnings": warnings,
    }


def _run(item_id: str) -> None:
    item = _update(item_id, status="running")
    item_dir = _item_dir(item_id)
    out = item_dir / "out"
    shutil.rmtree(out, ignore_errors=True)
    log = item_dir / "job.log"
    log.write_text("", encoding="utf-8")
    try:
        runner = {"parametric": _run_template, "sf3d": _run_sf3d, "multi": _run_multi}[item.method]
        result = runner(item, item_dir, out, log)
        result["preview"] = _preview(item_dir, result["ply"], "preview_v0.png", log)
        _update(item_id, status="succeeded", finished_at=time.time(), **result)
    except subprocess.TimeoutExpired as exc:
        _update(item_id, status="failed", finished_at=time.time(), error=f"timed out after {exc.timeout:.0f} s")
    except Exception as exc:  # noqa: BLE001 - reported to the client
        _update(item_id, status="failed", finished_at=time.time(), error=str(exc))


_jobs: queue.Queue[str] = queue.Queue()


def _worker() -> None:
    while True:
        item_id = _jobs.get()
        try:
            if (DATA_DIR / item_id / "item.json").is_file():  # skip deleted items
                _run(item_id)
        except Exception:  # noqa: BLE001 - keep the worker alive
            pass
        finally:
            _jobs.task_done()


def _recover() -> None:
    """Requeue jobs that were waiting, fail jobs interrupted by a restart."""
    for item in reversed(_all_items()):
        if item.status == "running":
            _update(item.id, status="failed", finished_at=time.time(), error="interrupted by a service restart")
        elif item.status == "queued":
            _jobs.put(item.id)


# --- App ----------------------------------------------------------------------------


def require_token(authorization: Annotated[str | None, Header()] = None) -> None:
    if TOKEN and authorization != f"Bearer {TOKEN}":
        raise HTTPException(401, "missing or invalid token")


_worker_started = False


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    global _worker_started
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not _worker_started:  # once per process, even if the app restarts (tests)
        _worker_started = True
        _recover()
        threading.Thread(target=_worker, name="module-b-worker", daemon=True).start()
    yield


app = FastAPI(title="Module B service", version="0.2.0", lifespan=lifespan,
              dependencies=[Depends(require_token)])


@app.get("/health")
def health() -> dict[str, Any]:
    return {"ok": True, "queued": _jobs.qsize(), "sf3d": sf3d_status(), "multi": multi_status()}


@app.get("/templates")
def templates() -> dict[str, Any]:
    return {"types": ["auto", *FURNITURE_TYPES], "sf3d": sf3d_status(), "multi": multi_status()}


def _size(w: float | None, h: float | None, d: float | None, what: str) -> Vec3 | None:
    values = (w, h, d)
    if all(v is None for v in values):
        return None
    if any(v is None for v in values):
        raise HTTPException(422, f"give the full {what} (width, height, depth) or none of it")
    return values  # type: ignore[return-value]


async def _read_image(image: UploadFile) -> tuple[bytes, str]:
    suffix = IMAGE_TYPES.get(image.content_type or "")
    if suffix is None:
        raise HTTPException(415, "image must be PNG, JPEG or WebP")
    data = await image.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "image is larger than 15 MB")
    return data, suffix


M = Annotated[float | None, Form(gt=0, le=10)]


@app.post("/furniture", status_code=202)
async def create_furniture(
    image: Annotated[UploadFile, File()],
    method: Annotated[Method, Form()] = "parametric",
    name: Annotated[str | None, Form(max_length=80)] = None,
    category: Annotated[Category | None, Form()] = None,
    width_m: M = None,
    height_m: M = None,
    depth_m: M = None,
    points: Annotated[int | None, Form(ge=1_000, le=500_000)] = None,
    # parametric
    type: Annotated[str, Form()] = "auto",
    shelf_count: Annotated[int, Form(ge=0, le=12)] = 4,
    drawer_count: Annotated[int, Form(ge=0, le=12)] = 3,
    door_count: Annotated[int, Form(ge=0, le=6)] = 2,
    mattress_width_m: M = None,
    mattress_thickness_m: M = None,
    mattress_length_m: M = None,
    drawer_open_m: Annotated[float, Form(ge=0, le=2)] = 0.35,
    # sf3d
    texture_resolution: Annotated[int, Form(ge=256, le=4096)] = 1024,
    foreground_ratio: Annotated[float, Form(gt=0, le=1)] = 0.85,
    remesh: Annotated[Remesh, Form()] = "none",
    target_vertex_count: Annotated[int, Form(ge=-1, le=1_000_000)] = -1,
    prepare_rgba: Annotated[bool, Form()] = False,
    alpha_floor: Annotated[int, Form(ge=0, le=254)] = 32,
    margin: Annotated[float, Form(ge=0, le=0.5)] = 0.08,
    # multi
    confidence: Annotated[float, Form(gt=0, lt=1)] = 0.15,
    reuse_class_prototypes: Annotated[bool, Form()] = False,
    table_width_m: M = None,
    table_height_m: M = None,
    table_depth_m: M = None,
    chair_width_m: M = None,
    chair_height_m: M = None,
    chair_depth_m: M = None,
) -> Item:
    dimensions = _size(width_m, height_m, depth_m, "size")
    if method == "parametric":
        if dimensions is None:
            raise HTTPException(422, "templates need the real width, height and depth")
        if type != "auto" and type not in FURNITURE_TYPES:
            raise HTTPException(422, f"unsupported type: {type}")
        parameters: dict[str, Any] = {
            "points": points, "shelf_count": shelf_count, "drawer_count": drawer_count,
            "door_count": door_count, "drawer_open_m": drawer_open_m,
            "mattress_dimensions_m": _size(mattress_width_m, mattress_thickness_m, mattress_length_m,
                                           "mattress size"),
        }
    elif method == "sf3d":
        status = sf3d_status()
        if not status["available"]:
            raise HTTPException(503, status["reason"])
        parameters = {
            "points": points or 50_000, "texture_resolution": texture_resolution,
            "foreground_ratio": foreground_ratio, "remesh": remesh,
            "target_vertex_count": target_vertex_count, "prepare_rgba": prepare_rgba,
            "alpha_floor": alpha_floor, "margin": margin,
        }
    else:
        status = multi_status()
        if not status["available"]:
            raise HTTPException(503, status["reason"])
        sizes = {"table": _size(table_width_m, table_height_m, table_depth_m, "table size"),
                 "chair": _size(chair_width_m, chair_height_m, chair_depth_m, "chair size")}
        parameters = {"points": points or 50_000, "confidence": confidence,
                      "reuse_class_prototypes": reuse_class_prototypes,
                      "sizes": {k: v for k, v in sizes.items() if v}}
    data, suffix = await _read_image(image)

    item_id = uuid.uuid4().hex
    item_dir = DATA_DIR / item_id
    item_dir.mkdir(parents=True)
    image_name = f"input{suffix}"
    (item_dir / image_name).write_bytes(data)
    stem = Path(image.filename or "").stem.strip()
    if method == "parametric" and type != "auto":
        default_name = type.replace("_", " ").title()
    else:
        default_name = stem or ("Furniture set" if method == "multi" else "Furniture")
    item = Item(
        id=item_id,
        name=(name or "").strip() or default_name,
        status="queued",
        method=method,
        device=DEVICE if method != "parametric" else None,
        category=category,
        metric=method == "parametric" or dimensions is not None,
        created_at=time.time(),
        requested_type=type if method == "parametric" else method,
        dimensions_m=dimensions,
        parameters=parameters,
        image=image_name,
    )
    with _lock:
        _save(item)
    _jobs.put(item_id)
    return item


@app.post("/classify")
async def classify(
    image: Annotated[UploadFile, File()],
    width_m: Annotated[float, Form(gt=0, le=10)],
    height_m: Annotated[float, Form(gt=0, le=10)],
    depth_m: Annotated[float, Form(gt=0, le=10)],
    type: Annotated[str, Form()] = "auto",
) -> dict[str, Any]:
    """build_parametric_furniture.py --dry-run: the template it would use, and why."""
    if type != "auto" and type not in FURNITURE_TYPES:
        raise HTTPException(422, f"unsupported type: {type}")
    data, suffix = await _read_image(image)
    with tempfile.TemporaryDirectory(prefix="module_b_classify_") as temp:
        path = Path(temp) / f"input{suffix}"
        path.write_bytes(data)
        proc = subprocess.run(
            [PYTHON, str(TEMPLATE_ENTRYPOINT), str(path), "--type", type,
             "--dimensions-m", str(width_m), str(height_m), str(depth_m),
             "--output-dir", str(Path(temp) / "out"), "--dry-run"],
            cwd=MODULE_B_DIR, capture_output=True, text=True, timeout=120, check=False)
    if proc.returncode != 0:
        raise HTTPException(422, (proc.stderr or proc.stdout).strip().splitlines()[-1])
    selected = re.search(r"Selected template: (\w+) \(([^,]+), confidence=([\d.]+)\)", proc.stdout)
    reason = re.search(r"Reason: (.+)", proc.stdout)
    if not selected:
        raise HTTPException(500, "could not read the template choice")
    return {"selected_type": selected.group(1), "selection_method": selected.group(2),
            "selection_confidence": float(selected.group(3)),
            "selection_explanation": reason.group(1).strip() if reason else None}


@app.get("/furniture")
def list_furniture() -> list[Item]:
    return _all_items()


@app.get("/furniture/{item_id}")
def get_furniture(item_id: str) -> Item:
    return _load(item_id)


class Calibration(BaseModel):
    size: Vec3 = Field(description="Real width, height, depth in meters")
    object_id: int | None = Field(None, description="Instance to calibrate (multi-object items)")


@app.post("/furniture/{item_id}/calibrate")
def calibrate(item_id: str, body: Calibration) -> Item:
    """Rescale an SF3D result (or one instance of a multi result) to its real size."""
    if any(not 0 < v <= 10 for v in body.size):
        raise HTTPException(422, "size values must be in (0, 10] meters")
    item = _load(item_id)
    if item.status != "succeeded" or item.method == "parametric":
        raise HTTPException(409, "only finished SF3D or multi-object items can be calibrated")
    item_dir = _item_dir(item_id)
    log = item_dir / "job.log"
    version = item.version + 1
    points = int(item.parameters.get("points") or 50_000)
    if item.method == "sf3d":
        part = item.parts[0]
        if not part.glb:
            raise HTTPException(409, "this item has no GLB mesh to calibrate")
        target = item_dir / f"calibrated_v{version}.ply"
        _calibrate_glb(item_dir / part.glb, target, part.object_id, body.size, points, log)
        summary = _ply_summary(target)
        rel = _rel(target, item_dir)
        display = _existing(_display_path(target), item_dir)
        changes: dict[str, Any] = {
            "metric": True, "ply": rel, "dimensions_m": body.size, "mesh": display,
            "parts": [part.model_copy(update={"ply": rel, "metric": True, "mesh": display,
                                              "size": tuple(np.subtract(summary["aabb_max"], summary["aabb_min"]).tolist())})],
            "point_count": len(_read_ply(target)), **summary,
        }
    else:
        parts = list(item.parts)
        index = next((i for i, p in enumerate(parts) if p.object_id == body.object_id), None)
        if index is None:
            raise HTTPException(422, "object_id must name one of the item's instances")
        part = parts[index]
        target = item_dir / "metric" / f"{part.name}_v{version}.ply"
        _calibrate_glb(item_dir / str(part.glb), target, part.object_id, body.size, points, log)
        parts[index] = part.model_copy(update={"ply": _rel(target, item_dir), "metric": True,
                                               "mesh": _existing(_display_path(target), item_dir)})
        changes = _layout(item_dir, parts, version)
    changes["warnings"] = [w for w in item.warnings if "normalized" not in w and "no real size" not in w]
    changes["preview"] = _preview(item_dir, changes["ply"], f"preview_v{version}.png", log) or item.preview
    return _update(item_id, version=version, **changes)


@app.get("/furniture/{item_id}/files/{path:path}")
def get_file(item_id: str, path: str) -> FileResponse:
    root = _item_dir(item_id).resolve()
    target = (root / path).resolve()
    if not target.is_relative_to(root) or not target.is_file() or target.name.endswith(".tmp"):
        raise HTTPException(404, "file not found")
    media = "application/octet-stream" if target.suffix in (".ply", ".glb") else None
    return FileResponse(target, media_type=media)


@app.delete("/furniture/{item_id}", status_code=204)
def delete_furniture(item_id: str) -> None:
    item = _load(item_id)
    if item.status == "running":
        raise HTTPException(409, "item is being generated")
    with _lock:
        shutil.rmtree(_item_dir(item_id), ignore_errors=True)


# --- Export: merge furniture into a Module A room -------------------------------------


class ExportObject(BaseModel):
    source: Literal["generated", "bundled"]
    item: str
    """Generated item id, or the folder name under MODULE_B_OBJECT_DIR."""
    object_id: int | None = None
    """Only the points with this object_id (one part); all points when omitted."""
    matrix: list[float] = Field(min_length=16, max_length=16)
    """Row-major 4x4 from the PLY's coordinates to the room's."""
    label: str | None = Field(None, max_length=80)


class ExportRequest(BaseModel):
    scene: str = Field(pattern=r"^[A-Za-z0-9_-]{1,80}$")
    """Room id: MODULE_B_SCENE_DIR/<scene>/<scene>.ply."""
    objects: list[ExportObject] = Field(min_length=1, max_length=200)
    voxel_size: float = Field(0.0, ge=0, le=0.5)


def _export_source(obj: ExportObject) -> Path:
    if obj.source == "generated":
        item = _load(obj.item)
        if item.status != "succeeded" or not item.ply:
            raise HTTPException(409, f"item {obj.item} has no point cloud")
        return _item_dir(obj.item) / item.ply
    if not SAFE_ID.match(obj.item):
        raise HTTPException(422, f"invalid object folder: {obj.item}")
    path = OBJECT_DIR / obj.item / "pointcloud.ply"
    if not path.is_file():
        raise HTTPException(404, f"bundled object not found: {obj.item}")
    return path


@app.post("/exports")
def create_export(body: ExportRequest) -> dict[str, Any]:
    """Transform each object by its 4x4 matrix, then merge_with_module_a.py with the room."""
    room = SCENE_DIR / body.scene / f"{body.scene}.ply"
    if not room.is_file():
        raise HTTPException(404, f"room not found: {body.scene}")
    export_id = uuid.uuid4().hex
    export_dir = DATA_DIR / "exports" / export_id
    objects_dir = export_dir / "objects"
    log = export_dir / "export.log"
    objects_dir.mkdir(parents=True)
    log.write_text("", encoding="utf-8")
    written, manifest_objects = [], []
    for index, obj in enumerate(body.objects, start=1):
        points, normals, rgba, ids = _columns(_read_ply(_export_source(obj)))
        if obj.object_id is not None:
            keep = ids == obj.object_id
            if not keep.any():
                raise HTTPException(422, f"{obj.item} has no points with object_id {obj.object_id}")
            points, normals, rgba = points[keep], normals[keep], rgba[keep]
        matrix = np.asarray(obj.matrix, dtype=np.float64).reshape(4, 4)
        points = points @ matrix[:3, :3].T + matrix[:3, 3]
        normal_matrix = np.linalg.inv(matrix[:3, :3]).T
        normals = normals @ normal_matrix.T
        normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
        name = re.sub(r"[^A-Za-z0-9_-]+", "_", obj.label or obj.item).strip("_")[:40] or "object"
        path = objects_dir / f"{index:03d}_{name}.ply"
        # Module B rule: furniture object_ids start at 1 and are unique in a scene.
        write_binary_ply(path, points, normals, rgba, index, "module_a_room", "meter")
        written.append(path)
        manifest_objects.append({"name": f"{index:03d}_{name}", "label": obj.label, "object_id": index,
                                 "source": obj.source, "source_item": obj.item,
                                 "source_object_id": obj.object_id, "transform": matrix.tolist(),
                                 "ply": _rel(path, export_dir)})
    scene_ply = export_dir / f"{body.scene}_with_furniture.ply"
    try:
        _run_logged([PYTHON, str(MERGE), "--room", str(room), "--objects", *map(str, written),
                     "--output", str(scene_ply), "--voxel-size", str(body.voxel_size),
                     "--frame", "module_a_room", "--units", "meter"], log, 600)
    except RuntimeError as exc:
        raise HTTPException(500, f"merge_with_module_a.py failed: {exc}") from exc
    manifest = {"format_version": 2, "coordinate_frame": "module_a_room", "units": "meter",
                "room": body.scene, "room_object_id": 0, "independently_movable": True,
                "complete_scene_ply": _rel(scene_ply, export_dir), "objects": manifest_objects}
    (export_dir / "scene_manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                                                   encoding="utf-8")
    return {"id": export_id, "ply": _rel(scene_ply, export_dir), "manifest": "scene_manifest.json",
            "point_count": len(_read_ply(scene_ply)), "objects": len(written)}


@app.get("/exports/{export_id}/files/{path:path}")
def get_export_file(export_id: str, path: str) -> FileResponse:
    if not HEX32.match(export_id):
        raise HTTPException(404, "export not found")
    root = (DATA_DIR / "exports" / export_id).resolve()
    target = (root / path).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        raise HTTPException(404, "file not found")
    media = "application/octet-stream" if target.suffix == ".ply" else None
    return FileResponse(target, media_type=media, filename=target.name if target.suffix == ".ply" else None)
