"""Match cut: the scan video's last frame zooms out onto the web-ui thumbnail.

Freeze frame (02_freeze.png) over the UI segment (03_ui_upload_reconstruct.mp4):
hold, then a homothety (fixed point P) shrinks it onto the thumbnail rect while
the UI behind pushes back from a slight zoom; motion blur comes from temporal
supersampling (shutter = SHUTTER frame intervals). Then the overlay fades,
leaving the real thumbnail. Writes 03_ui_matchcut.mp4.

    module_c/.venv/bin/python video/edit/make_matchcut.py
"""

import math
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
W, H = 1920, 1080
X0, Y0, W1 = 77.0, 294.0, 257.2  # thumbnail rect in the UI segment (template-matched)
S1 = W1 / W
P = (X0 / (1 - S1), Y0 / (1 - S1))  # fixed point of the full frame -> thumbnail homothety
HOLD, ZOOM, FADE = 6, 22, 6  # frames
BG_PUSH = 0.10  # UI starts this much zoomed in around P, settles to 1
SHUTTER = 1.0  # frame intervals the shutter stays open
SUBSAMPLES = 32

freeze = Image.open(HERE / "02_freeze.png").convert("RGB")


def ease(t: float) -> float:
    t = min(1.0, max(0.0, t))
    return 4 * t**3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def zoom_at(tau: float) -> float:
    return ease((tau - HOLD) / (ZOOM - 1))


def scale_about_p(img: Image.Image, s: float, size, resample) -> Image.Image:
    """img scaled by s about P (output pixel u comes from P + (u - P) / s)."""
    a = 1 / s
    return img.transform(size, Image.AFFINE, (a, 0, P[0] * (1 - a), 0, a, P[1] * (1 - a)), resample)


def render(ui: Image.Image, e: float, alpha: float, exact: bool) -> np.ndarray:
    s = math.exp(math.log(S1) * e)
    bg_s = 1 + BG_PUSH * (1 - e)
    bg = ui if bg_s == 1 else scale_about_p(ui, bg_s, (W, H), Image.BILINEAR)
    if alpha <= 0:
        return np.asarray(bg, dtype=np.float32)
    tx, ty = P[0] * (1 - s), P[1] * (1 - s)
    w, h = W * s, H * s
    # Minify first (antialiased), then place with a subpixel affine.
    mip = freeze if s >= 1 else freeze.resize((max(1, round(w)), max(1, round(h))),
                                              Image.LANCZOS if exact else Image.BILINEAR, reducing_gap=None if exact else 2.0)
    kx, ky = mip.width / w, mip.height / h
    ox, oy = math.floor(tx), math.floor(ty)
    aff = (kx, 0, -(tx - ox) * kx, 0, ky, -(ty - oy) * ky)
    box = (min(W, math.ceil(w) + 2), min(H, math.ceil(h) + 2))
    layer = mip.transform(box, Image.AFFINE, aff, Image.BICUBIC if exact else Image.BILINEAR)
    mask = Image.new("L", mip.size, 255).transform(box, Image.AFFINE, aff, Image.BILINEAR)
    if alpha < 1:
        mask = mask.point(lambda v: int(v * alpha))
    out = bg.copy()
    out.paste(layer, (ox, oy), mask)
    return np.asarray(out, dtype=np.float32)


def main() -> None:
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(HERE / "03_ui_upload_reconstruct.mp4"),
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, H, W, 3)
    enc = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                            "-s", f"{W}x{H}", "-r", "24", "-i", "-", "-c:v", "libx264", "-preset", "slow",
                            "-crf", "12", "-pix_fmt", "yuv420p", str(HERE / "03_ui_matchcut.mp4")],
                           stdin=subprocess.PIPE)
    for i, f in enumerate(frames):
        if i < HOLD + ZOOM + FADE:
            ui = Image.fromarray(f)
            alpha = 1.0 if i < HOLD + ZOOM else 1 - (i - HOLD - ZOOM + 1) / (FADE + 1)
            taus = [i + SHUTTER * ((k + 0.5) / SUBSAMPLES - 0.5) for k in range(SUBSAMPLES)]
            es = [zoom_at(t) for t in taus]
            if max(es) - min(es) < 1e-4:  # still: one exact render
                f = render(ui, es[0], alpha, exact=True)
            else:
                f = sum(render(ui, e, alpha, exact=False) for e in es) / len(es)
            f = np.clip(f + 0.5, 0, 255).astype(np.uint8)
        enc.stdin.write(np.ascontiguousarray(f).tobytes())
    enc.stdin.close()
    enc.wait()
    print(f"{len(frames)} frames -> 03_ui_matchcut.mp4")


if __name__ == "__main__":
    main()
