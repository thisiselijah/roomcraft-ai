"""HTTP service for Module C: Chinese placement instructions -> verified 3D poses.

Wraps the `live` pipeline (Integrate/live.py) for the web UI:

    GET  /health                       LLM backend status
    GET  /rooms                        rooms with a SpatialLM cache
    GET  /rooms/{room}                 room fingerprint and recognized objects
    GET  /assets                       placeable assets (size, aliases)
    POST /rooms/{room}/placements      {instruction, existing} -> 202 job
    GET  /placements/{id}              job status and result

Each request builds a fresh Scene from the room cache, adds the objects the
caller already placed (`existing`, oriented boxes in scan coordinates) as
obstacles, then runs the same interpret -> ground -> plan -> verify steps as
`run.py live`. Jobs run one at a time in a background thread; the language
model (llama.cpp by default) is loaded once.

Coordinates follow the scan: meters, Z up. A pose's `center` is the asset's
bounding-box center and `rotation` is XYZ Euler degrees, as in summary.json;
`base_center` is the asset's bottom center after the pose, which is what a
Y-up viewer that grounds objects at their base needs.

Environment:
    MODULE_C_DATA_DIR   job storage (default: ./data)
    MODULE_C_LLM        llamacpp (default) or transformers
    LLAMA_SERVER_URL    llama-server URL (default http://127.0.0.1:8090)
    MODULE_C_TOKEN      if set, requests need "Authorization: Bearer <token>"
"""

from __future__ import annotations

import os
import queue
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
from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

SERVICE_DIR = Path(__file__).resolve().parent
ROOT = SERVICE_DIR.parent
PIPELINE_DIR = ROOT / "pipeline"
sys.path.insert(0, str(PIPELINE_DIR))

from Integrate.grounding import detector_categories, file_hash, inventory, read  # noqa: E402
from Integrate.live import get_cache, process  # noqa: E402
from Integrate.placement import Scene, vertices  # noqa: E402
from Integrate.prepare import build_demo_assets  # noqa: E402
from Integrate.run_placement import load_llm  # noqa: E402

DATA_DIR = Path(os.environ.get("MODULE_C_DATA_DIR", SERVICE_DIR / "data")).resolve()
LLM_BACKEND = os.environ.get("MODULE_C_LLM", "llamacpp")
TOKEN = os.environ.get("MODULE_C_TOKEN") or None
ASSET_DIR = DATA_DIR / "canonical"
ALIASES = read(PIPELINE_DIR / "Integrate/asset_names.json")

Status = Literal["queued", "running", "succeeded", "failed"]

# --- Models ---------------------------------------------------------------------


class Box(BaseModel):
    """An object already in the room, as an oriented box in scan coordinates."""

    center: tuple[float, float, float]
    size: tuple[float, float, float] = Field(description="x, y, z extents before the yaw, meters")
    yaw: float = Field(0, description="Rotation about +Z, degrees")
    label: str | None = None


class PlacementRequest(BaseModel):
    instruction: str = Field(min_length=1, max_length=200)
    existing: list[Box] = Field(default_factory=list, max_length=60)


class Job(BaseModel):
    id: str
    room: str
    status: Status
    created_at: float
    finished_at: float | None = None
    request: PlacementRequest
    error: str | None = None
    result: dict[str, Any] | None = None


# --- Rooms and assets -----------------------------------------------------------


class Room:
    def __init__(self, room_id: str, cache: Path):
        self.id = room_id
        self.cache = cache
        self.cloud = cache / "01_spatiallm/room_original.ply"
        self.sha256 = file_hash(self.cloud)
        self.world, self.meta, self.objects = inventory(cache)
        self.categories = detector_categories() | {o["category"] for o in self.objects.values()}

    def describe(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "room_sha256": self.sha256,
            "floor_z": self.meta["floor_z"],
            "objects": [
                {k: o[k] for k in ("id", "category", "center", "size", "rotation") if k in o}
                for o in self.objects.values()
            ],
            "windows": len(self.meta.get("windows") or []),
            "doors": len(self.meta.get("doors") or []),
        }


ROOMS: dict[str, Room] = {}
ASSETS: dict[str, dict[str, Any]] = {}
_llm = None
_llm_lock = threading.Lock()


def _init_rooms_and_assets() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    # The bundled room: its SpatialLM layout ships with Module C, so no GPU is needed.
    cache, _ = get_cache(SimpleNamespace(cache=None, room=None, layout=None, output=DATA_DIR), None)
    ROOMS["demo"] = Room("demo", cache)
    if not ASSET_DIR.is_dir():
        build_demo_assets(ASSET_DIR)
    for path in sorted(ASSET_DIR.glob("*.ply")):
        points, _, _ = vertices(path)
        lo, hi = points.min(axis=0), points.max(axis=0)
        ASSETS[path.stem] = {
            "name": path.stem,
            "size": (hi - lo).tolist(),
            # Bottom center in the asset's own frame (bbox center x/y, lowest z).
            "local_base": [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2]],
            "aliases": ALIASES.get(path.stem, []),
        }


def _get_llm():
    global _llm
    with _llm_lock:
        if _llm is None:
            _llm = load_llm(LLM_BACKEND)
        return _llm


# --- Placement --------------------------------------------------------------------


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


def _base_center(asset: str, pose: dict[str, Any]) -> list[float]:
    from scipy.spatial.transform import Rotation

    local = np.asarray(ASSETS[asset]["local_base"])
    return (Rotation.from_euler("xyz", pose["rotation"], degrees=True).apply(local) + pose["center"]).tolist()


def _place(job: Job) -> dict[str, Any]:
    room = ROOMS[job.room]
    llm = _get_llm()
    scene = Scene(room.world, room.meta, room.objects, room.cloud)
    for box in job.request.existing:
        points = _box_points(box)
        scene.add(points, np.zeros((len(points), 3), dtype=np.uint8))
    catalog = {name: ASSET_DIR / f"{name}.ply" for name in ASSETS}
    out = DATA_DIR / "placements" / job.id / "run"
    out.parent.mkdir(parents=True, exist_ok=True)
    status = process(llm, job.request.instruction, out, scene, catalog, room.objects, room.meta,
                     room.categories, room.cache, room.sha256, True, None, export_outputs=False)
    summary = read(out / "summary.json")
    accepted = [
        {
            "asset": a["asset"],
            "relation": a["relation"],
            "reference": a["reference"],
            "target_id": a["target_id"],
            "pose": a["pose"],
            "base_center": _base_center(a["asset"], a["pose"]),
            "asset_size": ASSETS[a["asset"]]["size"],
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
    return {
        "status": status,
        "instruction": job.request.instruction,
        "room_sha256": room.sha256,
        "actions": actions,
        "accepted": accepted,
        "model": {k: summary.get("model", {}).get(k) for k in ("backend", "checkpoint", "model_path")},
        "inference_seconds": summary.get("total_inference_seconds"),
        "wall_seconds": summary.get("instruction_wall_seconds"),
    }


# --- Jobs ---------------------------------------------------------------------------

_jobs: dict[str, Job] = {}
_queue: queue.Queue[str] = queue.Queue()
_jobs_lock = threading.Lock()
MAX_JOBS_KEPT = 200


def _set(job_id: str, **changes: Any) -> None:
    with _jobs_lock:
        _jobs[job_id] = _jobs[job_id].model_copy(update=changes)


def _worker() -> None:
    while True:
        job_id = _queue.get()
        try:
            _set(job_id, status="running")
            result = _place(_jobs[job_id])
            _set(job_id, status="succeeded", result=result, finished_at=time.time())
        except Exception as exc:  # noqa: BLE001 - reported to the client
            traceback.print_exc()
            _set(job_id, status="failed", error=str(exc) or type(exc).__name__, finished_at=time.time())
        finally:
            _queue.task_done()


# --- App ------------------------------------------------------------------------------


def require_token(authorization: Annotated[str | None, Header()] = None) -> None:
    if TOKEN and authorization != f"Bearer {TOKEN}":
        raise HTTPException(401, "missing or invalid token")


_started = False


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    global _started
    if not _started:
        _started = True
        _init_rooms_and_assets()
        threading.Thread(target=_worker, name="module-c-worker", daemon=True).start()
    yield


app = FastAPI(title="Module C service", version="0.1.0", lifespan=lifespan,
              dependencies=[Depends(require_token)])


@app.get("/health")
def health() -> dict[str, Any]:
    info: dict[str, Any] = {"ok": True, "llm_backend": LLM_BACKEND, "queued": _queue.qsize()}
    try:
        info["llm"] = _get_llm().info
    except Exception as exc:  # noqa: BLE001 - surfaced to the UI
        info.update(ok=False, llm_error=str(exc))
    return info


@app.get("/rooms")
def list_rooms() -> list[dict[str, Any]]:
    return [{"id": r.id, "room_sha256": r.sha256} for r in ROOMS.values()]


@app.get("/rooms/{room_id}")
def get_room(room_id: str) -> dict[str, Any]:
    if room_id not in ROOMS:
        raise HTTPException(404, "room not found")
    return ROOMS[room_id].describe()


@app.get("/assets")
def list_assets() -> list[dict[str, Any]]:
    return list(ASSETS.values())


@app.post("/rooms/{room_id}/placements", status_code=202)
def create_placement(room_id: str, request: PlacementRequest) -> Job:
    if room_id not in ROOMS:
        raise HTTPException(404, "room not found")
    job = Job(id=uuid.uuid4().hex, room=room_id, status="queued", created_at=time.time(), request=request)
    with _jobs_lock:
        _jobs[job.id] = job
        # Keep memory bounded: forget the oldest finished jobs.
        finished = sorted((j for j in _jobs.values() if j.finished_at), key=lambda j: j.finished_at or 0)
        for old in finished[: max(0, len(_jobs) - MAX_JOBS_KEPT)]:
            del _jobs[old.id]
    _queue.put(job.id)
    return job


@app.get("/placements/{job_id}")
def get_placement(job_id: str) -> Job:
    job = _jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "placement job not found")
    return job
