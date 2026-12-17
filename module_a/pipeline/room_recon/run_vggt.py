"""Step 2: run VGGT on a folder of frames and save the raw predictions.

The output is in VGGT's own world frame: the first frame's camera is the origin, axes follow
OpenCV (x right, y down, z forward), and there is no metric scale. Later steps fix all three.

Usage:
    python -m room_recon.run_vggt --images examples/kitchen/images --out output/kitchen/vggt.npz
"""
import argparse
import glob
import hashlib
import os
import time
import warnings

import numpy as np
import torch
from PIL import Image

from vggt.models.vggt import VGGT
from room_recon.geometry import unproject

# VGGT's own code (left unmodified) uses torch.cuda.amp.autocast, which PyTorch now flags as
# deprecated. It still works; hide that one warning so it does not look like an error.
warnings.filterwarnings("ignore", message=r".*torch\.cuda\.amp\.autocast.*", category=FutureWarning)
from vggt.utils.load_fn import load_and_preprocess_images
from vggt.utils.pose_enc import pose_encoding_to_extri_intri

WEIGHTS_URL = "https://huggingface.co/facebook/VGGT-1B/resolve/main/model.pt"
WEIGHTS_SHA256 = "d15bf50a8615c8225ed48b51ea5cac673d82442ec0309036df555a053253afe0"
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".bmp", ".webp")


def sha256_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 24):
            h.update(chunk)
    return h.hexdigest()


def weights_path() -> str:
    """Where the weights are read from: $VGGT_WEIGHTS, else weights/model.pt next to room_recon/
    (a copy handed over with the code), else torch's cache (downloaded there if missing)."""
    if os.environ.get("VGGT_WEIGHTS"):
        return os.environ["VGGT_WEIGHTS"]
    local = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "weights", "model.pt")
    if os.path.exists(local):
        return local
    return os.path.join(torch.hub.get_dir(), "checkpoints", "model.pt")


def device() -> str:
    return "cuda" if torch.cuda.is_available() else "cpu"


def ensure_weights() -> str:
    """The checkpoint's path, downloading and checking it first if missing."""
    path = weights_path()
    if not os.path.exists(path):
        print("Downloading VGGT weights (~5 GB)...")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".download"
        torch.hub.download_url_to_file(WEIGHTS_URL, tmp)
        # Verify the file: corrupted downloads have happened on this machine before.
        if sha256_of(tmp) != WEIGHTS_SHA256:
            raise RuntimeError(f"Downloaded weights fail the SHA256 check; left at {tmp}")
        os.replace(tmp, path)
    return path


def load_model(device: str) -> VGGT:
    path = ensure_weights()
    # mmap keeps host RAM low; building the model on the GPU avoids a second CPU copy.
    state = torch.load(path, map_location="cpu", mmap=True, weights_only=True)
    with torch.device(device):
        model = VGGT()
    model.load_state_dict(state)
    return model.to(device).eval()  # some buffers are created on the CPU regardless of the context


def free_memory():
    """Give freed host and GPU memory back: this machine has ~15 GB of RAM shared with a browser
    and VS Code, and the GUI was killed by the kernel's out-of-memory killer during a merge."""
    import ctypes
    import gc

    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except OSError:
        pass


def list_images(folder: str) -> list:
    paths = sorted(p for p in glob.glob(os.path.join(folder, "*")) if p.lower().endswith(IMAGE_EXTS))
    if not paths:
        raise SystemExit(f"No images found in {folder}")
    return paths


def predict(model: VGGT, paths: list, device: str, log=print) -> dict:
    """Run VGGT on image files; returns the arrays that save_predictions writes."""
    with Image.open(paths[0]) as im:
        w, h = im.size
    if h > w:
        log("WARNING: portrait frames; crop mode cuts off the top and bottom (often the floor). Record landscape.")
    images = load_and_preprocess_images(paths, mode="crop").to(device)
    log(f"{len(paths)} frames, model input {tuple(images.shape[-2:])}")
    use_bf16 = device == "cuda" and torch.cuda.get_device_capability()[0] >= 8
    dtype = torch.bfloat16 if use_bf16 else torch.float16

    t0 = time.time()
    if device == "cuda":
        torch.cuda.reset_peak_memory_stats()
    with torch.no_grad(), torch.amp.autocast(device, dtype=dtype, enabled=device == "cuda"):
        preds = model(images)
    if device == "cuda":
        torch.cuda.synchronize()
        log(f"Inference {time.time() - t0:.1f}s, peak GPU memory {torch.cuda.max_memory_allocated() / 2**30:.1f} GiB")

    extrinsic, intrinsic = pose_encoding_to_extri_intri(preds["pose_enc"], images.shape[-2:])
    extrinsic = extrinsic[0].float().cpu().numpy()
    intrinsic = intrinsic[0].float().cpu().numpy()
    depth = preds["depth"][0].float().cpu().numpy()  # (N, H, W, 1)
    result = {
        "image_paths": np.array([os.path.abspath(p) for p in paths]),
        "images": (images.permute(0, 2, 3, 1).cpu().numpy() * 255).round().astype(np.uint8),
        "extrinsic": extrinsic,
        "intrinsic": intrinsic,
        "depth": depth[..., 0],
        "depth_conf": preds["depth_conf"][0].float().cpu().numpy(),
        # Frame by frame in float32 (VGGT's helper builds float64 arrays for all frames at once).
        "world_points": unproject(depth[..., 0], extrinsic, intrinsic),
    }
    del preds, images
    if device == "cuda":
        torch.cuda.empty_cache()
    return result


def save_predictions(path: str, result: dict):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    np.savez(path, **result)  # uncompressed: zlib took ~4 s for little gain


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--images", required=True, help="Folder of frames, processed in sorted filename order")
    ap.add_argument("--out", required=True, help="Output .npz path")
    args = ap.parse_args()

    device = "cuda" if torch.cuda.is_available() else "cpu"
    paths = list_images(args.images)
    t0 = time.time()
    model = load_model(device)
    print(f"Model loaded in {time.time() - t0:.1f}s on {device}")
    save_predictions(args.out, predict(model, paths, device))
    print(f"Saved {args.out}")


if __name__ == "__main__":
    main()
