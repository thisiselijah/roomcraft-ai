"""HTTP service for Module B: furniture photo -> metric point cloud.

Wraps the hard-surface parametric entry point (build_parametric_furniture.py)
as asynchronous jobs:

    POST   /furniture                      upload a photo + dimensions -> 202 {id, status}
    GET    /furniture                      all items, newest first
    GET    /furniture/{id}                 one item (status, parts, files)
    GET    /furniture/{id}/files/{path}    an output file (PLY, GLB, JSON, input image)
    DELETE /furniture/{id}                 remove an item and its files
    GET    /templates                      supported furniture types
    GET    /health

Jobs run one at a time in a background thread, each in its own subprocess, so
a failing template can't take the service down. Every item lives in
DATA_DIR/<id>/ (input image, item.json, outputs under out/), so the list
survives restarts.

Outputs are Module B's native format: binary PLY in `module_b_metric_local`
(meters, Y-up, base on y = 0) with normals, RGBA and a per-part object_id,
plus scene_manifest.json listing the independently movable parts.

Environment:
    MODULE_B_DATA_DIR   where items are stored (default: ./data)
    MODULE_B_PYTHON     interpreter for the Module B scripts (default: this one)
    MODULE_B_TOKEN      if set, requests must send "Authorization: Bearer <token>"
    MODULE_B_TIMEOUT_S  per-job timeout in seconds (default: 300)
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

SERVICE_DIR = Path(__file__).resolve().parent
MODULE_B_DIR = SERVICE_DIR.parent
ENTRYPOINT = MODULE_B_DIR / "pipeline" / "build_parametric_furniture.py"

DATA_DIR = Path(os.environ.get("MODULE_B_DATA_DIR", SERVICE_DIR / "data")).resolve()
PYTHON = os.environ.get("MODULE_B_PYTHON", sys.executable)
TOKEN = os.environ.get("MODULE_B_TOKEN") or None
TIMEOUT_S = float(os.environ.get("MODULE_B_TIMEOUT_S", "300"))

# Mirrors build_parametric_furniture.SUPPORTED_TYPES (not imported, so the
# service doesn't load cv2/trimesh in its own process).
FURNITURE_TYPES = (
    "bed", "wardrobe", "shelf", "table", "desk", "chair", "bookshelf",
    "open_shelf", "drawer_cabinet", "cabinet", "tv_stand", "nightstand",
)
IMAGE_TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
MAX_IMAGE_BYTES = 15 * 1024 * 1024

Status = Literal["queued", "running", "succeeded", "failed"]


# --- Models -------------------------------------------------------------------


class Part(BaseModel):
    name: str
    label: str | None = None
    object_id: int
    ply: str
    """Path under /furniture/{id}/files/."""


class Item(BaseModel):
    id: str
    name: str
    status: Status
    created_at: float
    finished_at: float | None = None
    error: str | None = None
    requested_type: str
    selected_type: str | None = None
    selection_confidence: float | None = None
    selection_explanation: str | None = None
    dimensions_m: tuple[float, float, float]
    """Width, height, depth (bed: length) in meters, as requested."""
    parameters: dict[str, int]
    image: str
    """Path of the uploaded photo under /furniture/{id}/files/."""
    ply: str | None = None
    """All parts in one PLY (object_id per part), once succeeded."""
    manifest: str | None = None
    parts: list[Part] = []
    aabb_min: tuple[float, float, float] | None = None
    aabb_max: tuple[float, float, float] | None = None
    warnings: list[str] = []


# --- Storage ------------------------------------------------------------------

_lock = threading.Lock()


def _item_dir(item_id: str) -> Path:
    # Ids are uuid4 hex; anything else can't be a stored item.
    if len(item_id) != 32 or any(c not in "0123456789abcdef" for c in item_id):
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


# --- Worker -------------------------------------------------------------------

_jobs: queue.Queue[str] = queue.Queue()


def _relative(path_str: str | None, root: Path) -> str | None:
    """Path of an output file relative to the item folder, if it is inside it."""
    if not path_str:
        return None
    path = Path(path_str).resolve()
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return None


def _collect_outputs(item_dir: Path) -> dict[str, Any]:
    out = item_dir / "out"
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
        ply = _relative(obj.get("ply"), item_dir)
        if ply:
            parts.append(Part(name=obj["name"], label=obj.get("label"), object_id=int(obj["object_id"]), ply=ply))

    # The library templates record the bounding box; read it from the
    # complete PLY's metadata for the others.
    meta_path = complete[0].with_name(complete[0].name + ".json")
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
    aabb_min = manifest.get("aabb_min") or meta.get("aabb_min")
    aabb_max = manifest.get("aabb_max") or meta.get("aabb_max")

    warnings = [w for w in (manifest.get("warning"), meta.get("warning")) if w]
    assumptions = manifest.get("test_assumptions") or {}
    if assumptions.get("dimension_status"):
        warnings.append(str(assumptions["dimension_status"]))

    return {
        "selected_type": dispatch.get("selected_type"),
        "selection_confidence": dispatch.get("selection_confidence"),
        "selection_explanation": dispatch.get("selection_explanation"),
        "ply": complete[0].relative_to(item_dir).as_posix(),
        "manifest": manifest_path.relative_to(item_dir).as_posix(),
        "parts": parts,
        "aabb_min": tuple(aabb_min) if aabb_min else None,
        "aabb_max": tuple(aabb_max) if aabb_max else None,
        "warnings": list(dict.fromkeys(warnings)),
    }


def _run(item_id: str) -> None:
    item = _update(item_id, status="running")
    item_dir = _item_dir(item_id)
    out = item_dir / "out"
    shutil.rmtree(out, ignore_errors=True)
    params = item.parameters
    command = [
        PYTHON, str(ENTRYPOINT), str(item_dir / item.image),
        "--type", item.requested_type,
        "--dimensions-m", *(str(v) for v in item.dimensions_m),
        "--shelf-count", str(params["shelf_count"]),
        "--drawer-count", str(params["drawer_count"]),
        "--door-count", str(params["door_count"]),
        "--output-dir", str(out),
    ]
    log_path = item_dir / "job.log"
    try:
        with log_path.open("w", encoding="utf-8") as log:
            proc = subprocess.run(
                command, cwd=MODULE_B_DIR, stdout=log, stderr=subprocess.STDOUT,
                timeout=TIMEOUT_S, check=False,
            )
        if proc.returncode != 0:
            tail = log_path.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-6:]
            raise RuntimeError("\n".join(tail) or f"exit code {proc.returncode}")
        _update(item_id, status="succeeded", finished_at=time.time(), **_collect_outputs(item_dir))
    except subprocess.TimeoutExpired:
        _update(item_id, status="failed", finished_at=time.time(), error=f"timed out after {TIMEOUT_S:.0f} s")
    except Exception as exc:  # noqa: BLE001 - reported to the client
        _update(item_id, status="failed", finished_at=time.time(), error=str(exc))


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


# --- App ----------------------------------------------------------------------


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


app = FastAPI(
    title="Module B service", version="0.1.0", lifespan=lifespan, dependencies=[Depends(require_token)]
)


@app.get("/health")
def health() -> dict[str, Any]:
    return {"ok": True, "queued": _jobs.qsize(), "entrypoint": ENTRYPOINT.is_file()}


@app.get("/templates")
def templates() -> dict[str, Any]:
    return {"types": ["auto", *FURNITURE_TYPES]}


@app.post("/furniture", status_code=202)
async def create_furniture(
    image: Annotated[UploadFile, File()],
    width_m: Annotated[float, Form(gt=0, le=10)],
    height_m: Annotated[float, Form(gt=0, le=10)],
    depth_m: Annotated[float, Form(gt=0, le=10)],
    type: Annotated[str, Form()] = "auto",
    name: Annotated[str | None, Form(max_length=80)] = None,
    shelf_count: Annotated[int, Form(ge=0, le=12)] = 4,
    drawer_count: Annotated[int, Form(ge=0, le=12)] = 3,
    door_count: Annotated[int, Form(ge=0, le=6)] = 2,
) -> Item:
    if type != "auto" and type not in FURNITURE_TYPES:
        raise HTTPException(422, f"unsupported type: {type}")
    suffix = IMAGE_TYPES.get(image.content_type or "")
    if suffix is None:
        raise HTTPException(415, "image must be PNG, JPEG or WebP")
    data = await image.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "image is larger than 15 MB")

    item_id = uuid.uuid4().hex
    item_dir = DATA_DIR / item_id
    item_dir.mkdir(parents=True)
    image_name = f"input{suffix}"
    (item_dir / image_name).write_bytes(data)

    stem = Path(image.filename or "").stem.strip()
    item = Item(
        id=item_id,
        name=(name or "").strip() or (type.replace("_", " ").title() if type != "auto" else stem or "Furniture"),
        status="queued",
        created_at=time.time(),
        requested_type=type,
        dimensions_m=(width_m, height_m, depth_m),
        parameters={"shelf_count": shelf_count, "drawer_count": drawer_count, "door_count": door_count},
        image=image_name,
    )
    with _lock:
        _save(item)
    _jobs.put(item_id)
    return item


@app.get("/furniture")
def list_furniture() -> list[Item]:
    return _all_items()


@app.get("/furniture/{item_id}")
def get_furniture(item_id: str) -> Item:
    return _load(item_id)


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
