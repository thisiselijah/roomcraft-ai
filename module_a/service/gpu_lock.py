"""One GPU, several services: whoever is about to use the GPU takes this lock first.

The lock is an flock on a file every service on this machine opens (GPU_LOCK_FILE; default: a
per-user file in the temp folder). The kernel drops it when a process dies, so a crash can't leave
the GPU locked. Hold it for the GPU step only, and don't nest it (a second gpu() in the same
process waits for the first).

The chat model (llama-server in router mode, CHAT_SERVER_URL) takes GPU memory without the lock, since
it must answer at once. Whoever gets the lock has it unloaded first; it loads again, within seconds,
for the next message after the lock is free (module_c/service asks gpu_busy()).

module_a/service and module_c/service carry identical copies, since each deploys on its own.
"""

from __future__ import annotations

import fcntl
import json
import os
import tempfile
import time
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path


def lock_file() -> Path:
    default = Path(tempfile.gettempdir()) / f"roomcraft-gpu-{os.getuid()}.lock"
    return Path(os.environ.get("GPU_LOCK_FILE") or default)


@contextmanager
def gpu(on_wait: Callable[[], None] | None = None) -> Iterator[None]:
    """Hold the GPU. `on_wait` is called once if another job has it."""
    with lock_file().open("a") as f:  # closing the file releases the lock
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if on_wait:
                on_wait()
            fcntl.flock(f, fcntl.LOCK_EX)
        _unload_chat()
        yield


def gpu_busy() -> bool:
    """Whether some job has the GPU."""
    with lock_file().open("a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False


def _unload_chat(seconds: float = 10) -> None:
    """Best effort: without a chat server, or one that can't unload, the job just runs."""
    url = (os.environ.get("CHAT_SERVER_URL") or "").rstrip("/")
    if not url:
        return
    try:
        def ask(path: str, body: dict | None = None) -> dict:
            data = None if body is None else json.dumps(body).encode()
            request = urllib.request.Request(url + path, data, {"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=5) as response:
                return json.loads(response.read())

        def loaded() -> list[str]:
            return [m["id"] for m in ask("/models")["data"] if m.get("status", {}).get("value") not in (None, "unloaded")]

        for model in loaded():
            ask("/models/unload", {"model": model})
        deadline = time.monotonic() + seconds
        while loaded() and time.monotonic() < deadline:
            time.sleep(0.1)
    except (OSError, ValueError, KeyError):
        pass
