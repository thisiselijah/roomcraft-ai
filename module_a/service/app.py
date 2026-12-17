"""HTTP service for Module A: a phone video of a room -> a metric point cloud of the room.

Wraps Module A's pipeline (module_a/pipeline/room_recon) for the web UI:

    GET    /health                  device, whether VGGT is loaded, queue length
    POST   /jobs                    multipart `video` (+ `phone_height`) -> 202
    GET    /jobs/{job}              status, stage, progress; size and reports when done
    GET    /jobs/{job}/room.ply     the room (meters, Z up, floor at z = 0, a per-point `inferred`
                                    flag: 0 measured, 1 flat patch, 2 smooth fill)
    DELETE /jobs/{job}              cancel a queued job, or drop a result once downloaded

Privacy: the service computes and keeps nothing. The room is kept on the user's computer (the
web UI stores it in the browser); here the video and intermediate files are deleted when the job
ends, and the result when the browser deletes the job after downloading it, or
MODULE_A_RESULT_MINUTES after the job ends if it never does. Jobs live in memory only (a restart
forgets them and empties the folders it wrote), there is no list of jobs, and a job id is a random
128-bit value, so only the browser that sent the video can reach the result.

Resources: jobs run one at a time in a background thread. VGGT (~5 GB of GPU memory) is loaded
for the first job and kept while jobs keep coming; after MODULE_A_IDLE_SECONDS without one it is
released, leaving the GPU to Module B and C. A job that runs out of GPU memory is retried once
with fewer frames. Uploads are streamed to disk. The GPU steps (VGGT, fusion) take the lock shared
with the other services on this machine (gpu_lock.py); the CPU steps in between don't hold it.

Environment:
    MODULE_A_DATA_DIR        uploads, work folders and results (default: service/data)
    MODULE_A_FRAMES          frames given to VGGT (default: 60)
    MODULE_A_IDLE_SECONDS    release VGGT after this long without a job (default: 300)
    MODULE_A_RESULT_MINUTES  delete a result not fetched and deleted by then (default: 30)
    MODULE_A_MAX_UPLOAD_MB   largest video accepted (default: 1024)
    GPU_LOCK_FILE            lock shared by the services using this GPU (default: in the temp folder)
    MODULE_A_TOKEN           if set, requests need "Authorization: Bearer <token>"
    VGGT_WEIGHTS             VGGT checkpoint (default: torch's hub cache, downloaded if missing)
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import sys
import threading
import time
import traceback
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from gpu_lock import gpu

SERVICE_DIR = Path(__file__).resolve().parent
MODULE_DIR = SERVICE_DIR.parent
sys.path.insert(0, str(MODULE_DIR / "pipeline"))

DATA_DIR = Path(os.environ.get("MODULE_A_DATA_DIR", SERVICE_DIR / "data")).resolve()
FRAMES = int(os.environ.get("MODULE_A_FRAMES", "60"))
IDLE_SECONDS = float(os.environ.get("MODULE_A_IDLE_SECONDS", "300"))
RESULT_SECONDS = float(os.environ.get("MODULE_A_RESULT_MINUTES", "30")) * 60
MAX_UPLOAD_BYTES = int(os.environ.get("MODULE_A_MAX_UPLOAD_MB", "1024")) * 1024 * 1024
TOKEN = os.environ.get("MODULE_A_TOKEN") or None

UPLOAD_DIR = DATA_DIR / "uploads"
WORK_DIR = DATA_DIR / "work"
RESULT_DIR = DATA_DIR / "results"
VIDEO_TYPES = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
MIN_FRAMES = 20  # fewest frames worth a retry after running out of GPU memory

# The pipeline reports progress as (fraction, Chinese text); the UI shows these instead.
STAGES = [
    (0.05, "Selecting sharp frames"),
    (0.25, "Estimating cameras and depth (VGGT)"),
    (0.6, "Leveling the floor"),
    (0.7, "Removing stray points"),
    (0.76, "Fusing frames into one surface"),
    (0.82, "Filling holes"),
    (0.9, "Converting to meters"),
]

Status = Literal["queued", "running", "succeeded", "failed"]


class JobRecord(BaseModel):
    id: str
    status: Status
    stage: str = "Waiting for the GPU"
    progress: float = 0.0
    phone_height: float | None = None
    created_at: float
    finished_at: float | None = None
    error: str | None = None
    # Filled in when the room is built.
    points: int | None = None
    size_mb: float | None = None
    has_inferred: bool = False
    quality: dict[str, Any] | None = None
    scale: dict[str, Any] | None = None
    warnings: list[str] = []


JOBS: dict[str, JobRecord] = {}
_lock = threading.Lock()
_queue: queue.Queue[str] = queue.Queue()


def _update(job_id: str, **fields: Any) -> JobRecord:
    with _lock:
        record = JOBS[job_id].model_copy(update=fields)
        JOBS[job_id] = record
    return record


def _result(job_id: str) -> Path:
    return RESULT_DIR / f"{job_id}.ply"


def _forget(job_id: str) -> None:
    """Drop a job and everything it left on disk."""
    with _lock:
        JOBS.pop(job_id, None)
    _result(job_id).unlink(missing_ok=True)
    for path in UPLOAD_DIR.glob(f"{job_id}.*"):
        path.unlink(missing_ok=True)


# --- VGGT ---------------------------------------------------------------------------------------


class Vggt:
    """VGGT kept on the GPU between jobs and released once the service has been idle."""

    def __init__(self) -> None:
        self._model = None
        self._last_used = 0.0
        self._lock = threading.Lock()

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def get(self):
        with self._lock:
            if self._model is None:
                from room_recon import run_vggt

                self._model = run_vggt.load_model(run_vggt.device())
            self._last_used = time.time()
            return self._model

    def release_if_idle(self) -> None:
        with self._lock:
            idle = time.time() - self._last_used > IDLE_SECONDS
            if self._model is None or not idle or _queue.unfinished_tasks:
                return
            from room_recon import run_vggt

            self._model = None
            run_vggt.free_memory()


VGGT = Vggt()


# --- Jobs ---------------------------------------------------------------------------------------


def _stage(fraction: float) -> str:
    return next((name for at, name in reversed(STAGES) if fraction >= at), STAGES[0][1])


def _ply_vertices(path: Path) -> tuple[int, bool]:
    """Vertex count and whether the PLY has an `inferred` field, from its header."""
    count, inferred = 0, False
    with path.open("rb") as f:
        for line in f:
            if line.startswith(b"element vertex"):
                count = int(line.split()[-1])
            inferred |= line.strip().endswith(b" inferred")
            if line.strip() == b"end_header":
                break
    return count, inferred


def _read_json(path: Path) -> dict[str, Any] | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def _collect(job_id: str, export: Path) -> dict[str, Any]:
    """Move the room out of the work folder; returns the record's result fields."""
    cloud = export / "room_filled.ply"
    if not cloud.is_file():  # no hole analysis: the measured surface only
        cloud = export / "room_fused.ply"
    shutil.move(cloud, _result(job_id))
    points, inferred = _ply_vertices(_result(job_id))
    return {"points": points, "has_inferred": inferred,
            "size_mb": round(_result(job_id).stat().st_size / 2**20, 2),
            "quality": _read_json(export / "quality.json"), "scale": _read_json(export / "scale.json")}


def _reconstruct(job_id: str, video: Path, work: Path) -> dict[str, Any]:
    """Run the pipeline; retry once with fewer frames if the GPU runs out of memory."""
    import torch
    from room_recon import pipeline, run_vggt

    frames = FRAMES

    def progress(fraction: float, desc: str = "") -> None:
        _update(job_id, stage=_stage(fraction), progress=round(fraction, 3))

    @contextmanager
    def shared_gpu():
        stage = JOBS[job_id].stage
        with gpu(on_wait=lambda: _update(job_id, stage="Waiting for the GPU")):
            _update(job_id, stage=stage)
            yield

    while True:
        try:
            return pipeline.reconstruct(video, str(work), frames, JOBS[job_id].phone_height, get_model=VGGT.get,
                                        progress=progress, extras=False, gpu=shared_gpu)
        except torch.cuda.OutOfMemoryError:
            run_vggt.free_memory()
            shutil.rmtree(work, ignore_errors=True)
            if frames <= MIN_FRAMES:
                raise
            frames = max(MIN_FRAMES, frames * 2 // 3)
            print(f"[{job_id[:8]}] out of GPU memory; retrying with {frames} frames", flush=True)


def _build(job_id: str) -> None:
    from room_recon.align_floor import FloorNotFound

    video = next(UPLOAD_DIR.glob(f"{job_id}.*"))
    work = WORK_DIR / job_id
    _update(job_id, status="running", stage=STAGES[0][1])
    try:
        out = _reconstruct(job_id, video, work)
        result = _collect(job_id, work / "export")
        _update(job_id, status="succeeded", stage="Done", progress=1.0, finished_at=time.time(),
                warnings=list(out.get("warnings") or []), **result)
    except FloorNotFound:
        _update(job_id, status="failed", finished_at=time.time(),
                error="No floor found. Film in landscape with the floor in view.")
    except Exception as exc:  # noqa: BLE001 - reported to the client
        traceback.print_exc()
        _update(job_id, status="failed", finished_at=time.time(), error=str(exc) or type(exc).__name__)
    finally:
        video.unlink(missing_ok=True)
        shutil.rmtree(work, ignore_errors=True)


def _worker() -> None:
    while True:
        job_id = _queue.get()
        try:
            if job_id in JOBS:  # not cancelled while queued
                _build(job_id)
        finally:
            _queue.task_done()


def _expire() -> None:
    """Forget finished jobs whose result nobody fetched and deleted in time."""
    cutoff = time.time() - RESULT_SECONDS
    for record in list(JOBS.values()):
        if record.finished_at is not None and record.finished_at <= cutoff:
            _forget(record.id)


def _janitor() -> None:
    while True:
        time.sleep(30)
        VGGT.release_if_idle()
        _expire()


def _startup() -> None:
    # Jobs live in memory, so whatever is on disk belongs to jobs a restart forgot.
    for d in (UPLOAD_DIR, WORK_DIR, RESULT_DIR):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)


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
        threading.Thread(target=_worker, name="module-a-worker", daemon=True).start()
        threading.Thread(target=_janitor, name="module-a-janitor", daemon=True).start()
    yield


app = FastAPI(title="Module A service", version="0.1.0", lifespan=lifespan,
              dependencies=[Depends(require_token)])


@app.get("/health")
def health() -> dict[str, Any]:
    from room_recon import run_vggt

    return {"ok": True, "device": run_vggt.device(), "vggt_loaded": VGGT.loaded,
            "queued": _queue.unfinished_tasks, "weights": os.path.exists(run_vggt.weights_path())}


@app.post("/jobs", status_code=202)
async def create_job(
    video: Annotated[UploadFile, File()],
    phone_height: Annotated[float | None, Form(gt=0.5, lt=2.5)] = None,
) -> JobRecord:
    """A room from a phone video (landscape, walking around the room). `phone_height` (meters)
    sets the scale when no A4 sheet is filmed on the floor; default 1.4."""
    suffix = Path(video.filename or "").suffix.lower()
    if suffix not in VIDEO_TYPES:
        raise HTTPException(422, f"video must be one of {', '.join(sorted(VIDEO_TYPES))}")
    job_id = uuid.uuid4().hex
    upload = UPLOAD_DIR / f"{job_id}{suffix}"
    size = 0
    with upload.open("wb") as f:  # streamed: a long video never sits in memory
        while chunk := await video.read(1 << 20):
            size += len(chunk)
            if size > MAX_UPLOAD_BYTES:
                f.close()
                upload.unlink()
                raise HTTPException(413, f"video is larger than {MAX_UPLOAD_BYTES // 2**20} MB")
            f.write(chunk)
    record = JobRecord(id=job_id, status="queued", phone_height=phone_height, created_at=time.time())
    with _lock:
        JOBS[job_id] = record
    _queue.put(job_id)
    return record


def _job(job_id: str) -> JobRecord:
    if job_id not in JOBS:
        raise HTTPException(404, "job not found")
    return JOBS[job_id]


@app.get("/jobs/{job_id}")
def get_job(job_id: str) -> JobRecord:
    return _job(job_id)


@app.get("/jobs/{job_id}/room.ply")
def get_room(job_id: str) -> FileResponse:
    record = _job(job_id)
    if record.status != "succeeded" or not _result(job_id).is_file():
        raise HTTPException(409, f"job is {record.status}")
    return FileResponse(_result(job_id), media_type="application/octet-stream", filename="room.ply")


@app.delete("/jobs/{job_id}", status_code=204)
def delete_job(job_id: str) -> None:
    if _job(job_id).status == "running":
        raise HTTPException(409, "job is running")
    _forget(job_id)
