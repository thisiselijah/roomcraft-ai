"""HTTP service for Module C: Chinese placement instructions -> verified 3D poses.

Wraps Module C's live pipeline (module_c/pipeline/Integrate) for the web UI:

    GET    /health                          capabilities: language model, SpatialLM, Blender
    GET    /rooms                           rooms with a SpatialLM layout cache
    POST   /rooms                           add a room: PLY (+ layout.txt, else SpatialLM) -> 202
    GET    /rooms/{room}                    status, fingerprint, recognized objects
    DELETE /rooms/{room}
    GET    /assets                          placeable assets (built-in and custom)
    POST   /assets                          add a custom asset PLY (Z-up or Y-up, meters)
    DELETE /assets/{name}
    POST   /rooms/{room}/placements         {instruction, existing, outputs, render} -> 202
    GET    /placements/{id}                 job status and result
    GET    /placements/{id}/files/{path}    exported PLY / HTML / RRD / PNG / Blender files

Rooms: a room cache is Module C's `live --room [--layout]` cache. With a
layout (SpatialLM's layout.txt) it is built on the CPU by the converter;
without one, SpatialLM recognizes the room (NVIDIA CUDA, or Apple Silicon via MPS).

Placements: each request builds a fresh Scene from the room cache, adds the
caller's already-placed objects (`existing`, oriented boxes in scan
coordinates) as obstacles, then runs interpret -> ground -> plan -> verify.
`outputs` also exports Module C's point clouds, HTML walkthrough, Rerun file
and PNGs; `render` adds the Blender render (needs Blender).

Coordinates follow the scan: meters, Z up. A pose's `center` is the asset's
bounding-box center, `rotation` XYZ Euler degrees; `base_center` is the
asset's bottom center after the pose.

Jobs (room builds and placements) run one at a time in a background thread;
the language model is loaded once. Rooms, assets and jobs persist in
MODULE_C_DATA_DIR.

Environment:
    MODULE_C_DATA_DIR       storage (default: service/data)
    MODULE_C_LLM            llamacpp (default) or transformers (CUDA BF16)
    LLAMA_SERVER_URL        llama-server URL (default http://127.0.0.1:8090)
    MODULE_C_TOKEN          if set, requests need "Authorization: Bearer <token>"
    MODULE_C_SPATIAL_PYTHON SpatialLM interpreter (default: module_c/.venv-spatiallm/bin/python)
    MODULE_C_SPATIAL_MODEL  SpatialLM weights (default: module_c/models/spatiallm)
    MODULE_C_BLENDER        Blender binary (default: BLENDER_BIN, module_c/runtime/..., or PATH)
    MODULE_C_SAMPLES        Blender render samples (default: 24)
    MODULE_C_SCENE_DIR      rooms that can be added by id: <id>/<id>.ply (default: ../../scene)
"""

from __future__ import annotations

import json
import os
import platform
import queue
import re
import shutil
import sys
import threading
import time
import traceback
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated, Any, Literal

import numpy as np
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

SERVICE_DIR = Path(__file__).resolve().parent
MODULE_DIR = SERVICE_DIR.parent
PIPELINE_DIR = MODULE_DIR / "pipeline"
sys.path.insert(0, str(PIPELINE_DIR))

import run as cli  # noqa: E402  (pipeline/run.py: scan, Blender helpers)
from Integrate.grounding import detector_categories, file_hash, inventory, read  # noqa: E402
from Integrate.live import get_cache, process  # noqa: E402
from Integrate.placement import Scene, vertices, write_cloud  # noqa: E402
from Integrate.portable import CASE  # noqa: E402
from Integrate.prepare import build_demo_assets  # noqa: E402
from Integrate.run_placement import load_llm  # noqa: E402

DATA_DIR = Path(os.environ.get("MODULE_C_DATA_DIR", SERVICE_DIR / "data")).resolve()
LLM_BACKEND = os.environ.get("MODULE_C_LLM", "llamacpp")
TOKEN = os.environ.get("MODULE_C_TOKEN") or None
SPATIAL_PYTHON = Path(os.environ.get("MODULE_C_SPATIAL_PYTHON", MODULE_DIR / ".venv-spatiallm/bin/python"))
SPATIAL_MODEL = Path(os.environ.get("MODULE_C_SPATIAL_MODEL", MODULE_DIR / "models/spatiallm"))
BLENDER = os.environ.get("MODULE_C_BLENDER") or None
SAMPLES = int(os.environ.get("MODULE_C_SAMPLES", "24"))
SCENE_DIR = Path(os.environ.get("MODULE_C_SCENE_DIR", MODULE_DIR.parent / "scene"))

ROOMS_DIR = DATA_DIR / "rooms"
BUILTIN_ASSET_DIR = DATA_DIR / "canonical"
CUSTOM_ASSET_DIR = DATA_DIR / "assets"
PLACEMENTS_DIR = DATA_DIR / "placements"
BUILTIN_ALIASES = read(PIPELINE_DIR / "Integrate/asset_names.json")
ROOM_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
ASSET_NAME = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
HEX32 = re.compile(r"^[0-9a-f]{32}$")
MAX_UPLOAD_BYTES = 200 * 1024 * 1024

Status = Literal["queued", "running", "succeeded", "failed"]


# --- Capabilities -----------------------------------------------------------------

_llm = None
_llm_lock = threading.Lock()


def _get_llm():
    global _llm
    with _llm_lock:
        if _llm is None:
            _llm = load_llm(LLM_BACKEND)
        return _llm


def spatiallm_status() -> dict[str, Any]:
    reason = None
    if not SPATIAL_PYTHON.is_file():
        reason = f"SpatialLM environment missing ({SPATIAL_PYTHON}); run module_c/setup/setup_linux.sh --spatiallm"
    elif not (SPATIAL_MODEL / "config.json").is_file():
        reason = f"SpatialLM weights missing ({SPATIAL_MODEL}); run module_c/setup/setup_linux.sh --spatiallm"
    elif not shutil.which("nvidia-smi") and not (sys.platform == "darwin" and platform.machine() == "arm64"):
        # Apple Silicon runs it on MPS (spatiallm/model/sparse_compat.py stands in for spconv).
        reason = "SpatialLM needs an NVIDIA GPU or an Apple Silicon Mac"
    return {"available": reason is None, "reason": reason}


EXAMPLE_FILES = [CASE / "points" / f"{name}.ply" for name in ("room_filled", "dog", "shark", "single_chair")]


def examples_status() -> dict[str, Any]:
    """The bundled demo room and built-in assets need examples/room/points/*.ply (not in git)."""
    missing = [str(p.relative_to(CASE.parent.parent)) for p in EXAMPLE_FILES if not p.is_file()]
    if missing:
        return {"available": False, "reason": "missing " + ", ".join(missing)}
    return {"available": True, "reason": None}


def blender_status() -> dict[str, Any]:
    try:
        binary, _ = cli.blender_executable(BLENDER)
    except FileNotFoundError as exc:
        return {"available": False, "reason": str(exc)}
    return {"available": True, "binary": binary, "samples": SAMPLES}


# --- Rooms ----------------------------------------------------------------------------


class Room:
    """A loaded room cache: point cloud, SpatialLM inventory, categories."""

    def __init__(self, room_id: str, cache: Path, session: Path):
        self.id = room_id
        self.cache = cache
        self.session = session  # where render meshes of this room are cached
        self.cloud = cache / "01_spatiallm/room_original.ply"
        self.sha256 = file_hash(self.cloud)
        self.world, self.meta, self.objects = inventory(cache)
        self.categories = detector_categories() | {o["category"] for o in self.objects.values()}

    def describe(self) -> dict[str, Any]:
        return {
            "room_sha256": self.sha256,
            "floor_z": self.meta["floor_z"],
            "objects": [
                {k: o[k] for k in ("id", "category", "center", "size", "rotation") if k in o}
                for o in self.objects.values()
            ],
            "windows": len(self.meta.get("windows") or []),
            "doors": len(self.meta.get("doors") or []),
        }


class RoomRecord(BaseModel):
    id: str
    name: str
    status: Status
    method: Literal["bundled", "layout", "spatiallm"]
    source: str
    created_at: float
    finished_at: float | None = None
    error: str | None = None


ROOMS: dict[str, Room] = {}
RECORDS: dict[str, RoomRecord] = {}
_lock = threading.Lock()


def _room_dir(room_id: str) -> Path:
    return ROOMS_DIR / room_id


def _save_record(record: RoomRecord) -> None:
    with _lock:
        RECORDS[record.id] = record
        if record.method != "bundled":
            path = _room_dir(record.id) / "room.json"
            path.write_text(record.model_dump_json(indent=2), encoding="utf-8")


def _load_room(record: RoomRecord) -> None:
    if record.method == "bundled":
        cache, _ = get_cache(SimpleNamespace(cache=None, room=None, layout=None, output=DATA_DIR), cli.scan)
        session = DATA_DIR / "demo_session"
    else:
        cache, session = _room_dir(record.id) / "cache", _room_dir(record.id)
    session.mkdir(parents=True, exist_ok=True)
    ROOMS[record.id] = Room(record.id, cache, session)


def _build_room(record: RoomRecord) -> None:
    """live --room [--layout]: copy the cloud, run SpatialLM if needed, convert."""
    room_dir = _room_dir(record.id)
    cloud = room_dir / "room.ply"
    layout = room_dir / "layout.txt"
    build = room_dir / "build"
    build.mkdir(exist_ok=True)
    args = SimpleNamespace(cache=room_dir / "cache", room=cloud, layout=layout if layout.is_file() else None,
                           output=build, spatial_python=SPATIAL_PYTHON, spatial_model=SPATIAL_MODEL, spatial_seed=42)
    cli.set_environment(build)
    get_cache(args, cli.scan)
    _load_room(record)


# --- Assets -----------------------------------------------------------------------------


def _asset_catalog() -> dict[str, Path]:
    assets = {p.stem: p for p in sorted(BUILTIN_ASSET_DIR.glob("*.ply"))}
    assets.update({p.stem: p for p in sorted(CUSTOM_ASSET_DIR.glob("*.ply"))})
    return assets


def _custom_aliases() -> dict[str, list[str]]:
    path = CUSTOM_ASSET_DIR / "asset_names.json"
    return read(path) if path.is_file() else {}


def _asset_info(name: str, path: Path) -> dict[str, Any]:
    points, _, _ = vertices(path)
    lo, hi = points.min(axis=0), points.max(axis=0)
    aliases = BUILTIN_ALIASES.get(name) or _custom_aliases().get(name) or [name, f"{name}.ply"]
    return {
        "name": name,
        "builtin": path.parent == BUILTIN_ASSET_DIR,
        "size": (hi - lo).tolist(),
        # Bottom center in the asset's own frame (bbox center x/y, lowest z).
        "local_base": [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2]],
        "aliases": aliases,
    }


# --- Placement ----------------------------------------------------------------------------


class Box(BaseModel):
    """An object already in the room, as an oriented box in scan coordinates."""

    center: tuple[float, float, float]
    size: tuple[float, float, float] = Field(description="x, y, z extents before the yaw, meters")
    yaw: float = Field(0, description="Rotation about +Z, degrees")
    label: str | None = None


class PlacementRequest(BaseModel):
    instruction: str = Field(min_length=1, max_length=200)
    existing: list[Box] = Field(default_factory=list, max_length=60)
    outputs: bool = Field(False, description="Also export PLYs, HTML walkthrough, Rerun file and PNGs")
    render: bool = Field(False, description="Also render with Blender (needs Blender)")


class Job(BaseModel):
    id: str
    room: str
    status: Status
    created_at: float
    finished_at: float | None = None
    request: PlacementRequest
    error: str | None = None
    result: dict[str, Any] | None = None
    files: list[str] = []


def _box_points(box: Box, spacing: float = 0.03) -> np.ndarray:
    """Points on the surface of an oriented box, for the obstacle checks."""
    sx, sy, sz = (max(s, 1e-3) for s in box.size)
    axes = [np.linspace(-s / 2, s / 2, max(2, int(np.ceil(s / spacing)) + 1)) for s in (sx, sy, sz)]
    faces = []
    for fixed in range(3):
        a, b = [i for i in range(3) if i != fixed]
        ga, gb = np.meshgrid(axes[a], axes[b], indexing="ij")
        for value in (axes[fixed][0], axes[fixed][-1]):
            face = np.empty((ga.size, 3))
            face[:, a], face[:, b], face[:, fixed] = ga.ravel(), gb.ravel(), value
            faces.append(face)
    local = np.unique(np.vstack(faces), axis=0)
    t = np.radians(box.yaw)
    rot = np.array([[np.cos(t), -np.sin(t), 0], [np.sin(t), np.cos(t), 0], [0, 0, 1]])
    return local @ rot.T + np.asarray(box.center)


def _base_center(info: dict[str, Any], pose: dict[str, Any]) -> list[float]:
    from scipy.spatial.transform import Rotation

    local = np.asarray(info["local_base"])
    return (Rotation.from_euler("xyz", pose["rotation"], degrees=True).apply(local) + pose["center"]).tolist()


def _renderer(room: Room):
    binary, env = cli.blender_executable(BLENDER)
    from Integrate.live_blender import build_manifest

    def render(case: Path, cache: Path, scene: Scene) -> None:
        manifest = build_manifest(case, cache, scene, room.session)
        cli.execute([binary, "-b", "--threads", "8", "--python-exit-code", "1", "--python",
                     PIPELINE_DIR / "Integrate/render.py", "--", case, "--samples", SAMPLES,
                     "--live-manifest", manifest], case / "04_blender/render.log", env=env)

    return render


def _place(job: Job) -> tuple[dict[str, Any], list[str]]:
    room = ROOMS[job.room]
    llm = _get_llm()
    scene = Scene(room.world, room.meta, room.objects, room.cloud)
    for box in job.request.existing:
        points = _box_points(box)
        scene.add(points, np.zeros((len(points), 3), dtype=np.uint8))
    catalog = _asset_catalog()
    job_dir = PLACEMENTS_DIR / job.id
    out = job_dir / "run"
    render = _renderer(room) if job.request.render else None
    cli.set_environment(job_dir)
    status = process(llm, job.request.instruction, out, scene, catalog, room.objects, room.meta,
                     room.categories, room.cache, room.sha256, True, render,
                     export_outputs=job.request.outputs or job.request.render)
    summary = read(out / "summary.json")
    infos = {name: _asset_info(name, path) for name, path in catalog.items()}
    accepted = [
        {
            "asset": a["asset"],
            "relation": a["relation"],
            "reference": a["reference"],
            "target_id": a["target_id"],
            "pose": a["pose"],
            "base_center": _base_center(infos[a["asset"]], a["pose"]),
            "asset_size": infos[a["asset"]]["size"],
            "mode": a.get("mode"),
            "validation_pass": bool(a.get("validation", {}).get("pass")),
        }
        for a in summary.get("accepted", [])
    ]
    actions = [
        {
            "asset": a.get("asset"),
            "relation": a.get("relation"),
            "reference": a.get("reference"),
            "selector": a.get("selector"),
            "grounding_status": a.get("grounding_status"),
            "target_id": (a.get("target") or {}).get("id"),
            "candidates": [{"id": c["id"], "category": c["category"], "center": c["center"]}
                           for c in a.get("candidates") or []],
        }
        for a in summary.get("actions", [])
    ]
    files = sorted(p.relative_to(job_dir).as_posix() for p in out.rglob("*")
                   if p.is_file() and p.suffix in {".ply", ".html", ".rrd", ".png", ".json", ".blend", ".log"})
    result = {
        "status": status,
        "instruction": job.request.instruction,
        "room_sha256": room.sha256,
        "actions": actions,
        "accepted": accepted,
        "render_error": summary.get("render_error"),
        "model": {k: summary.get("model", {}).get(k) for k in ("backend", "checkpoint", "model_path")},
        "inference_seconds": summary.get("total_inference_seconds"),
        "wall_seconds": summary.get("instruction_wall_seconds"),
    }
    return result, files


# --- Jobs -------------------------------------------------------------------------------------

_queue: queue.Queue[tuple[str, str]] = queue.Queue()  # (kind, id)


def _job_path(job_id: str) -> Path:
    return PLACEMENTS_DIR / job_id / "job.json"


def _save_job(job: Job) -> None:
    path = _job_path(job.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(job.model_dump_json(indent=2), encoding="utf-8")
    tmp.replace(path)


def _load_job(job_id: str) -> Job:
    if not HEX32.match(job_id) or not _job_path(job_id).is_file():
        raise HTTPException(404, "placement job not found")
    return Job.model_validate_json(_job_path(job_id).read_text(encoding="utf-8"))


def _worker() -> None:
    while True:
        kind, item_id = _queue.get()
        try:
            if kind == "room":
                record = RECORDS[item_id].model_copy(update={"status": "running"})
                _save_record(record)
                try:
                    _build_room(record)
                    _save_record(record.model_copy(update={"status": "succeeded", "finished_at": time.time()}))
                except Exception as exc:  # noqa: BLE001 - reported to the client
                    traceback.print_exc()
                    _save_record(record.model_copy(update={"status": "failed", "finished_at": time.time(),
                                                           "error": str(exc) or type(exc).__name__}))
            else:
                job = _load_job(item_id).model_copy(update={"status": "running"})
                _save_job(job)
                try:
                    result, files = _place(job)
                    job = job.model_copy(update={"status": "succeeded", "result": result, "files": files,
                                                 "finished_at": time.time()})
                except Exception as exc:  # noqa: BLE001 - reported to the client
                    traceback.print_exc()
                    job = job.model_copy(update={"status": "failed", "finished_at": time.time(),
                                                 "error": str(exc) or type(exc).__name__})
                _save_job(job)
        finally:
            _queue.task_done()


def _startup() -> None:
    for d in (ROOMS_DIR, CUSTOM_ASSET_DIR, PLACEMENTS_DIR):
        d.mkdir(parents=True, exist_ok=True)
    # The demo room and built-in assets are optional: without the example point
    # clouds the service still builds rooms from layouts and takes uploaded assets.
    if examples_status()["available"]:
        if not BUILTIN_ASSET_DIR.is_dir():
            build_demo_assets(BUILTIN_ASSET_DIR)
        demo = RoomRecord(id="demo", name="Module C demo room", status="succeeded", method="bundled",
                          source="examples/room", created_at=0)
        _save_record(demo)
        _load_room(demo)
    for path in sorted(ROOMS_DIR.glob("*/room.json")):
        record = RoomRecord.model_validate_json(path.read_text(encoding="utf-8"))
        if record.status in ("queued", "running"):
            record = record.model_copy(update={"status": "failed", "error": "interrupted by a service restart"})
            _save_record(record)
        RECORDS[record.id] = record
        if record.status == "succeeded":
            try:
                _load_room(record)
            except Exception as exc:  # noqa: BLE001
                _save_record(record.model_copy(update={"status": "failed", "error": f"cache unreadable: {exc}"}))
    for path in sorted(PLACEMENTS_DIR.glob("*/job.json")):
        job = Job.model_validate_json(path.read_text(encoding="utf-8"))
        if job.status in ("queued", "running"):
            _save_job(job.model_copy(update={"status": "failed", "error": "interrupted by a service restart"}))


# --- App ---------------------------------------------------------------------------------------


def require_token(authorization: Annotated[str | None, Header()] = None) -> None:
    if TOKEN and authorization != f"Bearer {TOKEN}":
        raise HTTPException(401, "missing or invalid token")


_started = False


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    global _started
    if not _started:
        _started = True
        _startup()
        threading.Thread(target=_worker, name="module-c-worker", daemon=True).start()
    yield


app = FastAPI(title="Module C service", version="0.2.0", lifespan=lifespan,
              dependencies=[Depends(require_token)])


@app.get("/health")
def health() -> dict[str, Any]:
    info: dict[str, Any] = {"ok": True, "llm_backend": LLM_BACKEND, "queued": _queue.qsize(),
                            "spatiallm": spatiallm_status(), "blender": blender_status(),
                            "examples": examples_status()}
    try:
        info["llm"] = _get_llm().info
    except Exception as exc:  # noqa: BLE001 - surfaced to the UI
        info.update(ok=False, llm_error=str(exc))
    return info


def _room_view(record: RoomRecord) -> dict[str, Any]:
    view = record.model_dump()
    if record.id in ROOMS:
        view.update(ROOMS[record.id].describe())
    return view


@app.get("/rooms")
def list_rooms() -> list[dict[str, Any]]:
    return [{**r.model_dump(), "room_sha256": ROOMS[r.id].sha256 if r.id in ROOMS else None}
            for r in sorted(RECORDS.values(), key=lambda r: r.created_at)]


@app.post("/rooms", status_code=202)
async def create_room(
    room_id: Annotated[str | None, Form()] = None,
    name: Annotated[str | None, Form(max_length=80)] = None,
    scene: Annotated[str | None, Form()] = None,
    cloud: Annotated[UploadFile | None, File()] = None,
    layout: Annotated[UploadFile | None, File()] = None,
) -> RoomRecord:
    """A room from a PLY (meters, Z up) given as `scene` (an id under MODULE_C_SCENE_DIR) or
    an uploaded `cloud`. With `layout` (SpatialLM layout.txt) it is built on the CPU; without
    it SpatialLM recognizes the room (CUDA, or MPS on Apple Silicon)."""
    if (scene is None) == (cloud is None):
        raise HTTPException(422, "give either scene or cloud")
    room_id = room_id or (scene if scene and ROOM_ID.match(scene) else uuid.uuid4().hex[:12])
    if not ROOM_ID.match(room_id) or room_id == "demo":
        raise HTTPException(422, "room_id must be 1-40 of a-z, 0-9, _ or - (and not 'demo')")
    if room_id in RECORDS:
        raise HTTPException(409, f"room {room_id} already exists")
    if layout is None:
        status = spatiallm_status()
        if not status["available"]:
            raise HTTPException(503, f"no layout given and SpatialLM is unavailable: {status['reason']}")
    room_dir = _room_dir(room_id)
    room_dir.mkdir(parents=True)
    try:
        if scene is not None:
            if not ROOM_ID.match(scene) or not (SCENE_DIR / scene / f"{scene}.ply").is_file():
                raise HTTPException(404, f"scene not found: {scene}")
            shutil.copyfile(SCENE_DIR / scene / f"{scene}.ply", room_dir / "room.ply")
        else:
            data = await cloud.read(MAX_UPLOAD_BYTES + 1)
            if len(data) > MAX_UPLOAD_BYTES or not data.startswith(b"ply"):
                raise HTTPException(422, "cloud must be a PLY file up to 200 MB")
            (room_dir / "room.ply").write_bytes(data)
        if layout is not None:
            (room_dir / "layout.txt").write_bytes(await layout.read(5 * 1024 * 1024))
    except HTTPException:
        shutil.rmtree(room_dir, ignore_errors=True)
        raise
    record = RoomRecord(id=room_id, name=name or scene or room_id, status="queued",
                        method="layout" if layout is not None else "spatiallm",
                        source=f"scene:{scene}" if scene else (cloud.filename or "upload"), created_at=time.time())
    _save_record(record)
    _queue.put(("room", room_id))
    return record


@app.get("/rooms/{room_id}")
def get_room(room_id: str) -> dict[str, Any]:
    if room_id not in RECORDS:
        raise HTTPException(404, "room not found")
    return _room_view(RECORDS[room_id])


@app.delete("/rooms/{room_id}", status_code=204)
def delete_room(room_id: str) -> None:
    record = RECORDS.get(room_id)
    if record is None:
        raise HTTPException(404, "room not found")
    if record.method == "bundled":
        raise HTTPException(409, "the bundled demo room can't be deleted")
    if record.status in ("queued", "running"):
        raise HTTPException(409, "room is being built")
    with _lock:
        RECORDS.pop(room_id, None)
        ROOMS.pop(room_id, None)
        shutil.rmtree(_room_dir(room_id), ignore_errors=True)


@app.get("/assets")
def list_assets() -> list[dict[str, Any]]:
    return [_asset_info(name, path) for name, path in _asset_catalog().items()]


@app.post("/assets", status_code=201)
async def create_asset(
    name: Annotated[str, Form()],
    file: Annotated[UploadFile, File()],
    up_axis: Annotated[Literal["z", "y"], Form()] = "z",
    aliases: Annotated[str | None, Form(max_length=300)] = None,
) -> dict[str, Any]:
    """A custom asset: an RGB PLY in meters. Y-up files (e.g. Module B's
    module_b_metric_local) are turned Z-up; every asset is re-centered on its
    bounding box, which is Module C's canonical frame."""
    if not ASSET_NAME.match(name) or name in BUILTIN_ALIASES or (BUILTIN_ASSET_DIR / f"{name}.ply").is_file():
        raise HTTPException(422, "name must be 1-40 of a-z, 0-9, _ (starting with a letter) and not built-in")
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES or not data.startswith(b"ply"):
        raise HTTPException(422, "file must be a PLY up to 200 MB")
    staging = CUSTOM_ASSET_DIR / f".{name}.upload.ply"
    staging.write_bytes(data)
    try:
        points, rgb, _ = vertices(staging)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(422, f"unreadable PLY: {exc}") from exc
    finally:
        staging.unlink(missing_ok=True)
    if len(points) < 100:
        raise HTTPException(422, "the asset needs at least 100 points")
    if up_axis == "y":
        points = np.column_stack([points[:, 0], -points[:, 2], points[:, 1]])  # Y-up -> Z-up
    lo, hi = points.min(axis=0), points.max(axis=0)
    if np.any(hi - lo > 10):
        raise HTTPException(422, "the asset is larger than 10 m; is it in meters?")
    write_cloud(CUSTOM_ASSET_DIR / f"{name}.ply", points - (lo + hi) / 2, rgb)
    labels = [a.strip() for a in (aliases or "").split(",") if a.strip()]
    names = _custom_aliases()
    names[name] = list(dict.fromkeys([*labels, name, f"{name}.ply"]))
    (CUSTOM_ASSET_DIR / "asset_names.json").write_text(json.dumps(names, ensure_ascii=False, indent=2),
                                                     encoding="utf-8")
    return _asset_info(name, CUSTOM_ASSET_DIR / f"{name}.ply")


@app.delete("/assets/{name}", status_code=204)
def delete_asset(name: str) -> None:
    path = CUSTOM_ASSET_DIR / f"{name}.ply"
    if not ASSET_NAME.match(name) or not path.is_file():
        raise HTTPException(404, "custom asset not found")
    path.unlink()
    names = _custom_aliases()
    names.pop(name, None)
    (CUSTOM_ASSET_DIR / "asset_names.json").write_text(json.dumps(names, ensure_ascii=False, indent=2),
                                                     encoding="utf-8")


@app.post("/rooms/{room_id}/placements", status_code=202)
def create_placement(room_id: str, request: PlacementRequest) -> Job:
    if room_id not in ROOMS:
        status = RECORDS[room_id].status if room_id in RECORDS else None
        raise HTTPException(409 if status else 404, f"room {room_id} is {status}" if status else "room not found")
    if request.render:
        status = blender_status()
        if not status["available"]:
            raise HTTPException(503, f"render requested but Blender is unavailable: {status['reason']}")
    job = Job(id=uuid.uuid4().hex, room=room_id, status="queued", created_at=time.time(), request=request)
    _save_job(job)
    _queue.put(("placement", job.id))
    return job


@app.get("/placements/{job_id}")
def get_placement(job_id: str) -> Job:
    return _load_job(job_id)


@app.get("/placements/{job_id}/files/{path:path}")
def get_placement_file(job_id: str, path: str) -> FileResponse:
    job = _load_job(job_id)
    root = (PLACEMENTS_DIR / job.id).resolve()
    target = (root / path).resolve()
    if not target.is_relative_to(root) or not target.is_file() or path not in job.files:
        raise HTTPException(404, "file not found")
    return FileResponse(target, filename=target.name if target.suffix in {".ply", ".rrd", ".blend"} else None)
