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
    POST   /rooms/{room}/placements         {instruction, action, existing, suggest, outputs, render} -> 202
    POST   /chat                            {messages, items, room, placed, names, targets} -> what a message means, and a reply
    GET    /placements/{id}                 job status and result
    DELETE /placements/{id}                 forget a job once its result is fetched
    GET    /placements/{id}/files/{path}    exported PLY / HTML / RRD / PNG / Blender files

Rooms: a room cache is Module C's `live --room [--layout]` cache. With a
layout (SpatialLM's layout.txt) it is built on the CPU by the converter;
without one, SpatialLM recognizes the room (needs its CUDA environment).

Placements: each request builds a fresh Scene from the room cache, adds the
caller's already-placed objects (`existing`, oriented boxes in scan
coordinates) as obstacles, then runs interpret -> ground -> plan -> verify.
`action` says what goes where when the caller already knows (the web UI's chat works
out plain requests itself), so nothing is interpreted; `suggest` looks for other places
when there is no free spot.
`outputs` also exports Module C's point clouds, HTML walkthrough, Rerun file
and PNGs; `render` adds the Blender render (needs Blender).

Coordinates follow the scan: meters, Z up. A pose's `center` is the asset's
bounding-box center, `rotation` XYZ Euler degrees; `base_center` is the
asset's bottom center after the pose.

Privacy: an uploaded room belongs to the user and is only borrowed. SpatialLM
needs its colors; once the layout is recognized only the point positions stay
(collision checks), and GET /rooms/{room} returns the layout so the client can
keep it. The room is dropped after MODULE_C_ROOM_MINUTES without use; the
client then sends positions + layout again, which needs no GPU. Uploaded rooms
aren't listed. Placement jobs live in memory and go when the client deletes
them or after the same time. A restart forgets both. ROOMCRAFT_KEEP_DATA=1
keeps everything on disk, for testing. Rooms added by `scene` (the server's
own scans) and assets persist in MODULE_C_DATA_DIR.

Jobs: rooms to recognize, rooms sent with a layout, and placements each have
their own background thread, so waiting for the GPU doesn't hold up the rest. SpatialLM
and Blender take the GPU lock shared with the other services (gpu_lock.py).
The language model is loaded once and doesn't take the lock (llama-server, or
resident in this process with MODULE_C_LLM=transformers).

Environment:
    MODULE_C_DATA_DIR       storage (default: service/data)
    MODULE_C_LLM            llamacpp (default) or transformers (CUDA BF16)
    LLAMA_SERVER_URL        llama-server URL (default http://127.0.0.1:8090)
    MODULE_C_ROOM_MINUTES   forget uploaded rooms and finished jobs unused this long (default: 30)
    ROOMCRAFT_KEEP_DATA     1 = keep uploaded rooms and jobs on disk, for testing (default: off)
    GPU_LOCK_FILE           lock shared by the services using this GPU (default: in the temp folder)
    MODULE_C_TOKEN          if set, requests need "Authorization: Bearer <token>"
    MODULE_C_SPATIAL_PYTHON SpatialLM interpreter (default: module_c/.venv-spatiallm/bin/python)
    MODULE_C_SPATIAL_MODEL  SpatialLM weights (default: module_c/models/spatiallm)
    MODULE_C_BLENDER        Blender binary (default: BLENDER_BIN, module_c/runtime/..., or PATH)
    MODULE_C_SAMPLES        Blender render samples (default: 24)
    MODULE_C_SCENE_DIR      rooms that can be added by id: <id>/<id>.ply, and <id>/layout.txt if the
                            layout is already known (default: ../../scene)
    MODULE_C_OBJECT_DIR     the web UI's bundled furniture: placement_assets.json and
                            <folder>/pointcloud.ply (default: ../../object)
"""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import sys
import threading
import time
import traceback
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Annotated, Any, Literal

import numpy as np
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from plyfile import PlyData
from pydantic import BaseModel, Field

from gpu_lock import gpu, gpu_busy

SERVICE_DIR = Path(__file__).resolve().parent
MODULE_DIR = SERVICE_DIR.parent
PIPELINE_DIR = MODULE_DIR / "pipeline"
sys.path.insert(0, str(PIPELINE_DIR))

import run as cli  # noqa: E402  (pipeline/run.py: scan, Blender helpers)
from Integrate.chat import chat_json as _chat_json  # noqa: E402
from Integrate.grounding import detector_categories, file_hash, inventory, read  # noqa: E402
from Integrate.live import get_cache, process  # noqa: E402
from Integrate.placement import Scene, vertices, write_cloud  # noqa: E402
from Integrate.portable import CASE  # noqa: E402
from Integrate.prepare import build_demo_assets  # noqa: E402
from Integrate.run_placement import load_llm  # noqa: E402
from Integrate.targets import alternatives, find as find_target  # noqa: E402

DATA_DIR = Path(os.environ.get("MODULE_C_DATA_DIR", SERVICE_DIR / "data")).resolve()
LLM_BACKEND = os.environ.get("MODULE_C_LLM", "llamacpp")
# llama-server with a larger model to talk with. Without it, or while a job needs its GPU memory
# (gpu_lock.py), the small placement model talks.
CHAT_URL = (os.environ.get("CHAT_SERVER_URL") or "").rstrip("/")
LLAMA_URL = (os.environ.get("LLAMA_SERVER_URL") or "http://127.0.0.1:8090").rstrip("/")
TOKEN = os.environ.get("MODULE_C_TOKEN") or None
SPATIAL_PYTHON = Path(os.environ.get("MODULE_C_SPATIAL_PYTHON", MODULE_DIR / ".venv-spatiallm/bin/python"))
SPATIAL_MODEL = Path(os.environ.get("MODULE_C_SPATIAL_MODEL", MODULE_DIR / "models/spatiallm"))
BLENDER = os.environ.get("MODULE_C_BLENDER") or None
SAMPLES = int(os.environ.get("MODULE_C_SAMPLES", "24"))
ROOM_SECONDS = float(os.environ.get("MODULE_C_ROOM_MINUTES", "30")) * 60
KEEP_DATA = os.environ.get("ROOMCRAFT_KEEP_DATA") == "1"
SCENE_DIR = Path(os.environ.get("MODULE_C_SCENE_DIR", MODULE_DIR.parent / "scene"))

OBJECT_DIR = Path(os.environ.get("MODULE_C_OBJECT_DIR", MODULE_DIR.parent / "object"))

ROOMS_DIR = DATA_DIR / "rooms"
BUILTIN_ASSET_DIR = DATA_DIR / "canonical"
FURNITURE_ASSET_DIR = DATA_DIR / "furniture"  # built from OBJECT_DIR at every start
CUSTOM_ASSET_DIR = DATA_DIR / "assets"
PLACEMENTS_DIR = DATA_DIR / "placements"
BUILTIN_ALIASES = read(PIPELINE_DIR / "Integrate/asset_names.json")
ROOM_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
ASSET_NAME = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
MAX_ASSET_POINTS = 50_000
SPATIAL_SEEDS = (42, 43, 44)  # one per attempt at recognizing a room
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


def chat_json(messages: list[dict[str, str]], schema: dict[str, Any]) -> str:
    if CHAT_URL and not gpu_busy():
        try:
            return _chat_json(CHAT_URL, messages, schema)
        except OSError:
            pass
    return _chat_json(LLAMA_URL, messages, schema)


def spatiallm_status() -> dict[str, Any]:
    reason = None
    if not SPATIAL_PYTHON.is_file():
        reason = f"SpatialLM environment missing ({SPATIAL_PYTHON}); run module_c/setup/setup_linux.sh --spatiallm"
    elif not (SPATIAL_MODEL / "config.json").is_file():
        reason = f"SpatialLM weights missing ({SPATIAL_MODEL}); run module_c/setup/setup_linux.sh --spatiallm"
    elif not shutil.which("nvidia-smi"):
        reason = "SpatialLM needs an NVIDIA GPU (nvidia-smi not found)"
    return {"available": reason is None, "reason": reason}


DEMO_ROOM_FILE = CASE / "points" / "room_filled.ply"
BUILTIN_ASSET_FILES = [CASE / "points" / f"{name}.ply" for name in ("dog", "shark", "single_chair")]


def _files_status(files: list[Path]) -> dict[str, Any]:
    missing = [str(p.relative_to(CASE.parent.parent)) for p in files if not p.is_file()]
    if missing:
        return {"available": False, "reason": "missing " + ", ".join(missing)}
    return {"available": True, "reason": None}


def examples_status() -> dict[str, Any]:
    """The bundled demo room and the built-in assets (examples/room/points/*.ply, not in git).

    Each is optional on its own: the built-in assets don't need the demo room.
    """
    return {"room": _files_status([DEMO_ROOM_FILE]), "assets": _files_status(BUILTIN_ASSET_FILES)}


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
        self.layout = (cache / "01_spatiallm/layout.txt").read_text(encoding="utf-8")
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
            "openings": {kind: [[o["position_x"], o["position_y"]] for o in self.meta.get(kind) or []]
                         for kind in ("windows", "doors")},
            "walls": len(self.meta["world_boundary"]),
            "layout": self.layout,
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
    stage: str | None = None
    private: bool = False  # uploaded by a user: never listed, dropped when unused


ROOMS: dict[str, Room] = {}
RECORDS: dict[str, RoomRecord] = {}
_last_used: dict[str, float] = {}  # private rooms
_lock = threading.Lock()


def _room_dir(room_id: str) -> Path:
    return ROOMS_DIR / room_id


def _save_record(record: RoomRecord) -> None:
    with _lock:
        RECORDS[record.id] = record
        if record.method != "bundled" and (KEEP_DATA or not record.private):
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


def _scan(record: RoomRecord, cloud: Path, layout: Path, python: Path, model: Path, seed: int, log: Path) -> None:
    def stage(text: str) -> None:
        _save_record(RECORDS[record.id].model_copy(update={"stage": text}))

    with gpu(on_wait=lambda: stage("Waiting for the GPU")):
        stage("Recognizing the layout (SpatialLM)")
        try:
            cli.scan(cloud, layout, python, model, seed, log)
        except RuntimeError:
            if log.is_file():  # the log is deleted with the room
                print("\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-15:]), flush=True)
            raise


def _minimize(room_dir: Path) -> None:
    """Keep only what placements read: measured point positions, the layout and its boxes."""
    cache = room_dir / "cache"
    cloud = cache / "01_spatiallm/room_original.ply"
    raw = PlyData.read(cloud)["vertex"].data
    if "inferred" in raw.dtype.names:
        raw = raw[raw["inferred"] == 0]
    write_cloud(cloud, np.column_stack([raw[k] for k in "xyz"]), np.full((len(raw), 3), 128, np.uint8))
    for path in (room_dir / "room.ply", room_dir / "layout.txt", cache / "01_spatiallm/spatiallm.log",
                 *(cache / "02_converted").glob("*.ply")):
        path.unlink(missing_ok=True)
    shutil.rmtree(room_dir / "build", ignore_errors=True)


def _build_room(record: RoomRecord) -> None:
    """live --room [--layout]: copy the cloud, run SpatialLM if needed, convert."""
    room_dir = _room_dir(record.id)
    cloud = room_dir / "room.ply"
    layout = room_dir / "layout.txt"
    build = room_dir / "build"
    build.mkdir(exist_ok=True)
    given = layout if layout.is_file() else None
    cli.set_environment(build)
    seeds = (42,) if given else SPATIAL_SEEDS
    for seed in seeds:
        args = SimpleNamespace(cache=room_dir / "cache", room=cloud, layout=given, output=build,
                               spatial_python=SPATIAL_PYTHON, spatial_model=SPATIAL_MODEL, spatial_seed=seed)
        try:
            get_cache(args, partial(_scan, record))
            break
        except ValueError as exc:  # SpatialLM samples: now and then a layout has impossible walls
            if seed == seeds[-1]:
                raise
            print(f"Unusable layout ({exc}); recognizing the room again", flush=True)
    if record.private and not KEEP_DATA:
        _minimize(room_dir)
    _load_room(record)


# --- Assets -----------------------------------------------------------------------------


def _build_furniture_assets() -> None:
    """The bundled furniture of the web UI (object/) in Module C's frame: meters, Z up, centered.

    Optional: without object/ (e.g. in the container) these assets are just not offered.
    """
    shutil.rmtree(FURNITURE_ASSET_DIR, ignore_errors=True)
    FURNITURE_ASSET_DIR.mkdir(parents=True)
    listing = OBJECT_DIR / "placement_assets.json"
    names = {}
    for name, asset in (read(listing) if listing.is_file() else {}).items():
        source = OBJECT_DIR / asset["folder"] / "pointcloud.ply"
        if not source.is_file():
            continue
        points, rgb, _ = vertices(source)
        step = -(-len(points) // MAX_ASSET_POINTS)  # enough for the collision checks
        matrix = np.asarray(asset["source_to_canonical"])
        points = (points @ matrix[:3, :3].T + matrix[:3, 3])
        lo, hi = points.min(axis=0), points.max(axis=0)
        # Keep the extreme points, so that the size stays exact.
        keep = np.unique(np.concatenate([np.arange(0, len(points), step), points.argmin(axis=0), points.argmax(axis=0)]))
        write_cloud(FURNITURE_ASSET_DIR / f"{name}.ply", points[keep] - (lo + hi) / 2, rgb[keep])
        names[name] = [*asset["aliases"], name, f"{name}.ply"]
    (FURNITURE_ASSET_DIR / "asset_names.json").write_text(json.dumps(names, ensure_ascii=False, indent=2),
                                                         encoding="utf-8")


def _asset_catalog() -> dict[str, Path]:
    assets = {p.stem: p for folder in (BUILTIN_ASSET_DIR, FURNITURE_ASSET_DIR) for p in sorted(folder.glob("*.ply"))}
    assets.update({p.stem: p for p in sorted(CUSTOM_ASSET_DIR.glob("*.ply"))})
    return assets


def _custom_aliases(folder: Path = CUSTOM_ASSET_DIR) -> dict[str, list[str]]:
    path = folder / "asset_names.json"
    return read(path) if path.is_file() else {}


def _asset_info(name: str, path: Path) -> dict[str, Any]:
    points, _, _ = vertices(path)
    lo, hi = points.min(axis=0), points.max(axis=0)
    aliases = BUILTIN_ALIASES.get(name) or _custom_aliases(path.parent).get(name) or [name, f"{name}.ply"]
    return {
        "name": name,
        "builtin": path.parent != CUSTOM_ASSET_DIR,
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


class Target(BaseModel):
    """What to place something beside, on or under."""

    kind: Literal["object", "window", "wall", "placed"] = "object"
    id: int = Field(0, ge=0, description="Object id in the room, or index of the window, wall or `existing` box")


class Action(BaseModel):
    """What goes where, when the caller already knows: skips interpreting the instruction."""

    asset: str
    relation: Literal["next_to", "on", "under"] = "next_to"
    targets: list[Target] = Field(min_length=1, max_length=12, description="The first with a free spot is used")


class PlacementRequest(BaseModel):
    instruction: str = Field(min_length=1, max_length=200)
    existing: list[Box] = Field(default_factory=list, max_length=60)
    assets: list[str] | None = Field(None, max_length=20, description="Custom assets this instruction may use "
                                     "(default: all); built-in ones always can")
    action: Action | None = Field(None, description="What the instruction means; without it the model interprets it")
    suggest: bool = Field(False, description="When there is no free spot, look for places where the asset does fit")
    outputs: bool = Field(False, description="Also export PLYs, HTML walkthrough, Rerun file and PNGs")
    render: bool = Field(False, description="Also render with Blender (needs Blender)")


Short = Annotated[str, Field(max_length=200)]


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    text: str = Field(max_length=500)


class ChatRequest(BaseModel):
    """A message the web UI's own rules aren't sure about. `items`, `room` and `placed` describe what
    there is; `names` and `targets` are the furniture and places the answer may name."""

    messages: list[ChatTurn] = Field(min_length=1, max_length=12)
    items: list[Short] = Field(default_factory=list, max_length=40)
    room: list[Short] = Field(default_factory=list, max_length=40)
    placed: list[Short] = Field(default_factory=list, max_length=60)
    names: list[Short] = Field(default_factory=list, max_length=40)
    targets: list[Short] = Field(default_factory=list, max_length=60)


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


def _prepare(request: PlacementRequest, room: Room, catalog: dict[str, Path]) -> tuple[dict[str, Any], list[dict]]:
    action = request.action
    if action.asset not in catalog:
        raise ValueError(f"unknown asset: {action.asset}")
    if action.relation != "next_to" and any(t.kind != "object" for t in action.targets):
        raise ValueError("only objects recognized in the room can have something on or under them")
    placed = [{"id": f"placed:{i}", "category": box.label or "object", "center": list(box.center),
               "size": list(box.size), "rotation": [0, 0, box.yaw], "provenance": "placed"}
              for i, box in enumerate(request.existing)]
    refs = [find_target(t.kind, t.id, room.objects, room.meta, room.world["scene_height"], placed)
            for t in action.targets]
    if None in refs:
        raise ValueError("the room has no such target")
    info = {"asset": action.asset, "reference": refs[0]["category"], "relation": action.relation, "selector": None}
    return info, refs


def _renderer(room: Room):
    binary, env = cli.blender_executable(BLENDER)
    from Integrate.live_blender import build_manifest

    def render(case: Path, cache: Path, scene: Scene) -> None:
        manifest = build_manifest(case, cache, scene, room.session)
        with gpu():
            cli.execute([binary, "-b", "--threads", "8", "--python-exit-code", "1", "--python",
                         PIPELINE_DIR / "Integrate/render.py", "--", case, "--samples", SAMPLES,
                         "--live-manifest", manifest], case / "04_blender/render.log", env=env)

    return render


def _place(job: Job) -> tuple[dict[str, Any], list[str]]:
    room = ROOMS.get(job.room)
    if room is None:
        raise RuntimeError("the room was deleted before this placement ran")
    llm = _get_llm()
    scene = Scene(room.world, room.meta, room.objects, room.cloud)
    for box in job.request.existing:
        points = _box_points(box)
        scene.add(points, np.zeros((len(points), 3), dtype=np.uint8))
    allowed = job.request.assets
    catalog = {name: path for name, path in _asset_catalog().items()
               if allowed is None or path.parent != CUSTOM_ASSET_DIR or name in allowed}
    prepared = _prepare(job.request, room, catalog) if job.request.action else None
    job_dir = PLACEMENTS_DIR / job.id
    job_dir.mkdir(parents=True, exist_ok=True)
    out = job_dir / "run"
    render = _renderer(room) if job.request.render else None
    cli.set_environment(job_dir)
    status = process(llm, job.request.instruction, out, scene, catalog, room.objects, room.meta,
                     room.categories, room.cache, room.sha256, True, render,
                     export_outputs=job.request.outputs or job.request.render, verbose=KEEP_DATA,
                     prepared=prepared)
    summary = read(out / "summary.json")
    infos = {a["asset"]: _asset_info(a["asset"], catalog[a["asset"]]) for a in summary.get("accepted", [])}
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
            "blocks_door": a.get("blocks_door"),
            "back_to_wall": a.get("back_to_wall"),  # null when it needn't stand against one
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
    other_places = None
    if job.request.suggest and status == "no_verified_pose":
        failed = summary["actions"][-1]
        # "On the bed" failing says nothing about beside the bed.
        tried = [c["id"] for c in failed["candidates"]] if failed["relation"] == "next_to" else []
        other_places = alternatives(scene, room.objects, room.meta, room.world["scene_height"],
                                    catalog[failed["asset"]], tried)
    files = sorted(p.relative_to(job_dir).as_posix() for p in out.rglob("*")
                   if p.is_file() and p.suffix in {".ply", ".html", ".rrd", ".png", ".json", ".blend", ".log"})
    result = {
        "status": status,
        "instruction": job.request.instruction,
        "room_sha256": room.sha256,
        "actions": actions,
        "accepted": accepted,
        "alternatives": other_places,
        "render_error": summary.get("render_error"),
        "model": {k: summary.get("model", {}).get(k) for k in ("backend", "checkpoint", "model_path")},
        "inference_seconds": summary.get("total_inference_seconds"),
        "wall_seconds": summary.get("instruction_wall_seconds"),
    }
    return result, files


# --- Jobs -------------------------------------------------------------------------------------

JOBS: dict[str, Job] = {}
_scan_queue: queue.Queue[str] = queue.Queue()  # rooms for SpatialLM (GPU)
_layout_queue: queue.Queue[str] = queue.Queue()  # rooms with a layout (CPU)
_placement_queue: queue.Queue[str] = queue.Queue()


def _job_path(job_id: str) -> Path:
    return PLACEMENTS_DIR / job_id / "job.json"


def _save_job(job: Job) -> None:
    JOBS[job.id] = job
    if not KEEP_DATA:
        return
    path = _job_path(job.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(job.model_dump_json(indent=2), encoding="utf-8")
    tmp.replace(path)


def _load_job(job_id: str) -> Job:
    if job_id not in JOBS:
        raise HTTPException(404, "placement job not found")
    return JOBS[job_id]


def _forget_job(job_id: str) -> None:
    JOBS.pop(job_id, None)
    shutil.rmtree(PLACEMENTS_DIR / job_id, ignore_errors=True)


def _forget_room(room_id: str) -> None:
    with _lock:
        RECORDS.pop(room_id, None)
        ROOMS.pop(room_id, None)
        _last_used.pop(room_id, None)
        shutil.rmtree(_room_dir(room_id), ignore_errors=True)


def _touch(room_id: str) -> None:
    if room_id in RECORDS and RECORDS[room_id].private:
        _last_used[room_id] = time.time()


def _expire() -> None:
    """Forget uploaded rooms and finished jobs nobody has used for ROOM_SECONDS."""
    if KEEP_DATA:
        return
    cutoff = time.time() - ROOM_SECONDS
    jobs = list(JOBS.values())
    busy = {j.room for j in jobs if j.status in ("queued", "running")}
    for job in jobs:
        if job.finished_at is not None and job.finished_at <= cutoff:
            _forget_job(job.id)
    for record in list(RECORDS.values()):
        if (record.private and record.status in ("succeeded", "failed") and record.id not in busy
                and _last_used.get(record.id, 0) <= cutoff):
            _forget_room(record.id)


def _janitor() -> None:
    while True:
        time.sleep(30)
        try:
            _expire()
        except Exception:  # noqa: BLE001 - keep expiring
            traceback.print_exc()


def _run_room(room_id: str) -> None:
    _save_record(RECORDS[room_id].model_copy(update={"status": "running"}))
    try:
        _build_room(RECORDS[room_id])
        done = {"status": "succeeded"}
    except Exception as exc:  # noqa: BLE001 - reported to the client
        traceback.print_exc()
        done = {"status": "failed", "error": str(exc) or type(exc).__name__}
        if RECORDS[room_id].private and not KEEP_DATA:
            shutil.rmtree(_room_dir(room_id), ignore_errors=True)
    _touch(room_id)
    _save_record(RECORDS[room_id].model_copy(update={**done, "stage": None, "finished_at": time.time()}))


def _run_placement(job_id: str) -> None:
    if job_id not in JOBS:  # deleted while queued
        return
    job = JOBS[job_id].model_copy(update={"status": "running"})
    _save_job(job)
    try:
        result, files = _place(job)
        done = {"status": "succeeded", "result": result, "files": files}
    except Exception as exc:  # noqa: BLE001 - reported to the client
        traceback.print_exc()
        done = {"status": "failed", "error": str(exc) or type(exc).__name__}
    if not KEEP_DATA and not (job.request.outputs or job.request.render):
        shutil.rmtree(PLACEMENTS_DIR / job.id, ignore_errors=True)  # the result is all there is to fetch
        done["files"] = []
    _touch(job.room)
    _save_job(job.model_copy(update={**done, "finished_at": time.time()}))


def _worker(jobs: queue.Queue[str], run: Callable[[str], None]) -> None:
    while True:
        item_id = jobs.get()
        try:
            run(item_id)
        except Exception:  # noqa: BLE001 - keep the worker alive
            traceback.print_exc()
        finally:
            jobs.task_done()


def _startup() -> None:
    for d in (ROOMS_DIR, CUSTOM_ASSET_DIR, PLACEMENTS_DIR):
        d.mkdir(parents=True, exist_ok=True)
    # The built-in assets and the demo room are optional: without the example point
    # clouds the service still builds rooms from layouts and takes uploaded assets.
    examples = examples_status()
    if examples["assets"]["available"] and not BUILTIN_ASSET_DIR.is_dir():
        build_demo_assets(BUILTIN_ASSET_DIR)
    _build_furniture_assets()
    if examples["room"]["available"]:
        demo = RoomRecord(id="demo", name="Module C demo room", status="succeeded", method="bundled",
                          source="examples/room", created_at=0)
        _save_record(demo)
        _load_room(demo)
    if not KEEP_DATA:  # nothing in memory refers to these any more
        for path in PLACEMENTS_DIR.iterdir():
            shutil.rmtree(path, ignore_errors=True)
    for path in sorted(p for p in ROOMS_DIR.iterdir() if p.is_dir()):
        saved = path / "room.json"
        record = RoomRecord.model_validate_json(saved.read_text(encoding="utf-8")) if saved.is_file() else None
        if record is None or (record.private and not KEEP_DATA):
            shutil.rmtree(path, ignore_errors=True)
            continue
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
            job = job.model_copy(update={"status": "failed", "error": "interrupted by a service restart"})
        _save_job(job)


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
        for name, args in (("scans", (_scan_queue, _run_room)), ("layouts", (_layout_queue, _run_room)),
                           ("placements", (_placement_queue, _run_placement))):
            threading.Thread(target=_worker, args=args, name=f"module-c-{name}", daemon=True).start()
        threading.Thread(target=_janitor, name="module-c-janitor", daemon=True).start()
    yield


app = FastAPI(title="Module C service", version="0.2.0", lifespan=lifespan,
              dependencies=[Depends(require_token)])


@app.get("/health")
def health() -> dict[str, Any]:
    info: dict[str, Any] = {"ok": True, "llm_backend": LLM_BACKEND, "keep_data": KEEP_DATA,
                            "queued": sum(q.qsize() for q in (_scan_queue, _layout_queue, _placement_queue)),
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
            for r in sorted(RECORDS.values(), key=lambda r: r.created_at) if not r.private]


@app.post("/rooms", status_code=202)
async def create_room(
    room_id: Annotated[str | None, Form()] = None,
    name: Annotated[str | None, Form(max_length=80)] = None,
    scene: Annotated[str | None, Form()] = None,
    cloud: Annotated[UploadFile | None, File()] = None,
    layout: Annotated[UploadFile | None, File()] = None,
) -> RoomRecord:
    """A room from a PLY (meters, Z up) given as `scene` (an id under MODULE_C_SCENE_DIR) or
    an uploaded `cloud`. With `layout` (SpatialLM layout.txt, or the scene folder's own) it is
    built on the CPU; without it SpatialLM recognizes the room (CUDA) and the cloud needs colors. An uploaded room is
    reachable by anyone who knows its id, so leave room_id out or make it random."""
    if (scene is None) == (cloud is None):
        raise HTTPException(422, "give either scene or cloud")
    room_id = room_id or (scene if scene and ROOM_ID.match(scene) else uuid.uuid4().hex)
    if not ROOM_ID.match(room_id) or room_id == "demo":
        raise HTTPException(422, "room_id must be 1-40 of a-z, 0-9, _ or - (and not 'demo')")
    if room_id in RECORDS and RECORDS[room_id].status != "failed":
        raise HTTPException(409, f"room {room_id} already exists")
    known = SCENE_DIR / scene / "layout.txt" if scene and ROOM_ID.match(scene) else None
    has_layout = layout is not None or (known is not None and known.is_file())
    if not has_layout:
        status = spatiallm_status()
        if not status["available"]:
            raise HTTPException(503, f"no layout given and SpatialLM is unavailable: {status['reason']}")
    room_dir = _room_dir(room_id)
    shutil.rmtree(room_dir, ignore_errors=True)  # a failed build being retried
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
            if layout is None and b" red\n" not in data[:4096].replace(b"\r\n", b"\n"):
                raise HTTPException(422, "recognizing the layout needs a cloud with colors (red green blue)")
            (room_dir / "room.ply").write_bytes(data)
        if layout is not None:
            (room_dir / "layout.txt").write_bytes(await layout.read(5 * 1024 * 1024))
        elif has_layout:
            shutil.copyfile(known, room_dir / "layout.txt")
    except HTTPException:
        shutil.rmtree(room_dir, ignore_errors=True)
        raise
    record = RoomRecord(id=room_id, name=name or scene or room_id, status="queued",
                        method="layout" if has_layout else "spatiallm",
                        source=f"scene:{scene}" if scene else (cloud.filename or "upload"), created_at=time.time(),
                        private=scene is None)
    _save_record(record)
    _touch(room_id)
    (_layout_queue if has_layout else _scan_queue).put(room_id)
    return record


@app.get("/rooms/{room_id}")
def get_room(room_id: str) -> dict[str, Any]:
    if room_id not in RECORDS:
        raise HTTPException(404, "room not found")
    _touch(room_id)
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
    _forget_room(room_id)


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
    if not ASSET_NAME.match(name) or name in BUILTIN_ALIASES or any(
            (folder / f"{name}.ply").is_file() for folder in (BUILTIN_ASSET_DIR, FURNITURE_ASSET_DIR)):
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


CHAT_ACTIONS = ("chat", "place", "move", "remove", "swap", "turn", "up", "down", "undo", "clear", "ask_room")


def _chat_rules(request: ChatRequest) -> str:
    return f"""你是 RoomCraft 的室內擺設助理，個性親切、講話自然像朋友。一律用台灣的繁體中文。讀懂使用者最後一句話想做什麼，輸出 JSON。

action：
place 放一件新家具（item）｜move 移動已放的家具（item）｜remove 拿掉已放的家具（item）｜swap 把已放的 item 換成 new_item｜turn 旋轉｜up 升高｜down 降低｜undo 復原上一步｜clear 全部拿掉｜ask_room 問房間裡有什麼｜chat 其他：聊天、問意見、問問題
沒說到或不確定的欄位填 ""，不要猜。target 是放在哪個東西旁邊；使用者說隨便或讓你決定才填「你決定」。
單純抱怨、感想、問意見都是 chat。
reply：回使用者的話，一到兩句，不超過 60 字。action 是 chat 時好好回答；建議時只推薦可以放的家具。不要說已經放好了，也不要編造你不知道的事（天氣、新聞、價格）。

可以放的家具（寬×深×高，公分）：{'、'.join(request.items) or '無'}
房間原本有（不能動）：{'、'.join(request.room) or '還不知道'}
使用者已經放了：{'、'.join(request.placed) or '還沒有'}"""


def _chat_schema(request: ChatRequest) -> dict[str, Any]:
    items = {"enum": [*dict.fromkeys(request.names), ""]}
    fields = {"action": {"enum": list(CHAT_ACTIONS)}, "item": items, "new_item": items,
              "target": {"enum": [*dict.fromkeys([*request.targets, "你決定"]), ""]},
              "relation": {"enum": ["旁邊", "上面", "底下", ""]}, "reply": {"type": "string", "maxLength": 160}}
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


@app.post("/chat")
def chat(request: ChatRequest) -> dict[str, str]:
    """What a message means (action, item, new_item, target, relation; "" when not said) and a short
    reply. Nothing of the conversation is kept here."""
    messages = [{"role": "system", "content": _chat_rules(request)},
                *({"role": m.role, "content": m.text} for m in request.messages)]
    try:
        return json.loads(chat_json(messages, _chat_schema(request)))
    except Exception as exc:  # noqa: BLE001 - the UI has an answer of its own for this
        raise HTTPException(503, str(exc)) from exc


@app.post("/rooms/{room_id}/placements", status_code=202)
def create_placement(room_id: str, request: PlacementRequest) -> Job:
    if room_id not in ROOMS:
        status = RECORDS[room_id].status if room_id in RECORDS else None
        raise HTTPException(409 if status else 404, f"room {room_id} is {status}" if status else "room not found")
    if (request.outputs or request.render) and RECORDS[room_id].private and not KEEP_DATA:
        raise HTTPException(409, "outputs and render need the room's colors, which aren't kept for uploaded rooms "
                                 "(set ROOMCRAFT_KEEP_DATA=1 to test them)")
    if request.render:
        status = blender_status()
        if not status["available"]:
            raise HTTPException(503, f"render requested but Blender is unavailable: {status['reason']}")
    job = Job(id=uuid.uuid4().hex, room=room_id, status="queued", created_at=time.time(), request=request)
    _touch(room_id)
    _save_job(job)
    _placement_queue.put(job.id)
    return job


@app.get("/placements/{job_id}")
def get_placement(job_id: str) -> Job:
    return _load_job(job_id)


@app.delete("/placements/{job_id}", status_code=204)
def delete_placement(job_id: str) -> None:
    if _load_job(job_id).status == "running":
        raise HTTPException(409, "placement is running")
    _forget_job(job_id)


@app.get("/placements/{job_id}/files/{path:path}")
def get_placement_file(job_id: str, path: str) -> FileResponse:
    job = _load_job(job_id)
    root = (PLACEMENTS_DIR / job.id).resolve()
    target = (root / path).resolve()
    if not target.is_relative_to(root) or not target.is_file() or path not in job.files:
        raise HTTPException(404, "file not found")
    return FileResponse(target, filename=target.name if target.suffix in {".ply", ".rrd", ".blend"} else None)
