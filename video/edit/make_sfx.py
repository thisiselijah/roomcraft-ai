"""Sound effects for the RoomCraft match-cut demo (timeline v4, 24 fps, 40.04 s).

Everything is synthesized (no sample libraries); the intro is silent until the
freeze frame. Event times are in timeline seconds, measured from full.mov
(the constants below). Writes:

    sfx/<name>.wav       each effect alone, for re-placing by hand in Resolve
    sfx_stem_v3.wav      the full mix, 48 kHz stereo, starting at 01:00:00:00

    module_c/.venv/bin/python video/edit/make_sfx.py
"""

import wave
from pathlib import Path

import numpy as np
from scipy.signal import butter, sosfilt

HERE = Path(__file__).resolve().parent
SR = 48_000
LENGTH = 961 / 24  # timeline v4
# A new name per revision: Resolve keeps using an imported file's cached audio.
STEM = "sfx_stem_v3.wav"
rng = np.random.default_rng(7)

# Timeline seconds (clip starts: 03 @ 143 f, 04 @ 287, 05 @ 469, 06 @ 589, 07 @ 721).
FREEZE = 143 / 24
ZOOM = ((143 + 6) / 24, (143 + 6 + 21) / 24)  # make_matchcut.py HOLD, ZOOM
ROOM_REVEAL = 10.31
CLICKS = [14.61, 18.41, 23.14]  # furniture panel, dog chip, shark chip
PLACED = [20.99, 25.04]  # "Placed in ..." replies
OBJECT_POP = [21.34, 25.44]  # dog / shark appear in the room
PANEL = [27.89, 29.79]  # panels collapse
CAMERA_DESCENT = (30.04, 31.94)  # the fly-through drops from the overview into the room


def t(sec: float) -> np.ndarray:
    return np.arange(int(sec * SR)) / SR


def bandpass(x, lo, hi, order=2):
    return sosfilt(butter(order, [lo, hi], "bandpass", fs=SR, output="sos"), x)


def lowpass(x, f, order=2):
    return sosfilt(butter(order, f, "lowpass", fs=SR, output="sos"), x)


def highpass(x, f, order=2):
    return sosfilt(butter(order, f, "highpass", fs=SR, output="sos"), x)


def stereo(mono, pan=0.0):
    """Equal-power pan, -1 left .. 1 right."""
    a = (pan + 1) * np.pi / 4
    return np.stack([mono * np.cos(a), mono * np.sin(a)], axis=1)


def norm(x, peak):
    return x / (np.abs(x).max() + 1e-12) * peak


# ---------------------------------------------------------------- effects

def freeze_hit():
    """Camera-shutter click + low thump: the frame freezes."""
    n = t(0.6)
    thump = np.sin(2 * np.pi * (55 + 70 * np.exp(-n * 30)) * n) * np.exp(-n * 7)
    click = highpass(rng.standard_normal(len(n)), 2500) * np.exp(-n * 160)
    click2 = np.roll(highpass(rng.standard_normal(len(n)), 3500) * np.exp(-n * 220), int(0.045 * SR))
    return stereo(norm(thump, 0.8) + norm(click, 0.45) + norm(click2, 0.3))


def whoosh(duration, lo=250, hi=3200, pan_from=0.0, pan_to=-0.5, pre=0.12, post=0.25, shape=None):
    """Band-passed noise whose band and level follow the motion speed (overlap-add)."""
    total = pre + duration + post
    n = int(total * SR)
    win, hop = 2048, 512
    noise = rng.standard_normal((2, n + win))
    out = np.zeros((2, n + win))
    window = np.hanning(win)
    freqs = np.fft.rfftfreq(win, 1 / SR)
    for start in range(0, n, hop):
        u = (start / SR - pre) / duration  # 0..1 over the motion
        speed = shape(u) if shape else np.exp(-((u - 0.5) / 0.28) ** 2)
        speed = max(speed, 0.0)
        fc = lo * (hi / lo) ** speed
        gain = speed ** 1.3
        band = np.exp(-0.5 * (np.log(np.maximum(freqs, 1) / fc) / 0.55) ** 2)
        for c in range(2):
            seg = np.fft.rfft(noise[c, start:start + win] * window)
            out[c, start:start + win] += np.fft.irfft(seg * band, win) * window * gain
    out = out[:, :n]
    pan = np.interp(np.arange(n) / n, [0, 1], [pan_from, pan_to])
    a = (pan + 1) * np.pi / 4
    mono = out.mean(axis=0)
    wide = 0.35 * (out[0] - out[1])
    res = np.stack([mono * np.cos(a) + wide, mono * np.sin(a) - wide], axis=1)
    return norm(res, 1.0), pre


def zoom_speed(u):
    # make_matchcut.py eases the zoom with cubic in-out: speed peaks mid-way.
    if u < 0 or u > 1:
        return np.exp(-((min(abs(u), abs(u - 1))) / 0.08) ** 2) * 0.15
    return (12 * u**2 if u < 0.5 else 12 * (1 - u) ** 2) / 3


def land_tick():
    """Soft 'snap' as the frame lands in the thumbnail."""
    n = t(0.35)
    tone = (np.sin(2 * np.pi * 1760 * n) + 0.5 * np.sin(2 * np.pi * 2640 * n)) * np.exp(-n * 38)
    body = np.sin(2 * np.pi * 180 * n) * np.exp(-n * 25)
    tick = highpass(rng.standard_normal(len(n)), 4000) * np.exp(-n * 400)
    return stereo(norm(tone, 0.5) + norm(body, 0.5) + norm(tick, 0.35), pan=-0.4)


def processing_riser(duration):
    """Reconstruction: a soft rising pad with a pulse, swelling into the reveal."""
    n = t(duration)
    u = n / duration
    f0 = 110 * 2 ** (u * 1.0)
    phase = 2 * np.pi * np.cumsum(f0) / SR
    pad = sum(np.sin(phase * k + k) / k for k in (1, 1.5, 2, 3))
    pad = lowpass(pad, 900) * (1 - u) + lowpass(pad, 3400) * u  # filter opens as it rises
    pulse = 0.6 + 0.4 * np.sin(2 * np.pi * (4 + 6 * u) * n) ** 2
    env = u**1.8 * pulse * np.minimum(1, (1 - u) * 40)
    return stereo(norm(pad * env, 1.0))


def reveal_shimmer():
    """The room appears: bright bell arpeggio over a low bloom."""
    n = t(2.4)
    out = np.zeros(len(n))
    for i, f in enumerate([523.25, 659.25, 783.99, 1046.5, 1318.5]):
        d = int(i * 0.06 * SR)
        m = n[: len(n) - d]
        bell = (np.sin(2 * np.pi * f * m) + 0.3 * np.sin(2 * np.pi * f * 2.76 * m) * np.exp(-m * 6)) * np.exp(-m * 2.2)
        out[d:] += bell * (0.9 - i * 0.1)
    bloom = np.sin(2 * np.pi * 65.4 * n) * np.minimum(1, n * 12) * np.exp(-n * 1.6)
    air = bandpass(rng.standard_normal(len(n)), 4000, 12000) * np.minimum(1, n * 6) * np.exp(-n * 2.5)
    mix = norm(out, 0.7) + norm(bloom, 0.55) + norm(air, 0.12)
    left, right = mix, np.roll(mix, int(0.012 * SR))
    return np.stack([left, right], axis=1)


def ui_click(pan=0.6):
    n = t(0.12)
    c = bandpass(rng.standard_normal(len(n)), 2500, 7000) * np.exp(-n * 450)
    tone = np.sin(2 * np.pi * 2200 * n) * np.exp(-n * 160)
    return stereo(norm(c, 0.6) + norm(tone, 0.3), pan)


def send_bloop(pan=0.6):
    n = t(0.25)
    f = 520 + 700 * (1 - np.exp(-n * 25))
    s = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.sin(np.pi * np.minimum(1, n / 0.16)) ** 2 * (n < 0.16)
    return stereo(norm(lowpass(s, 4000), 0.6), pan)


def placed_chime(pan=0.6):
    """Two-note confirmation (C6 -> E6)."""
    n = t(1.0)
    out = np.zeros(len(n))
    for i, f in enumerate([1046.5, 1318.5]):
        d = int(i * 0.09 * SR)
        m = n[: len(n) - d]
        out[d:] += (np.sin(2 * np.pi * f * m) + 0.25 * np.sin(2 * np.pi * 2 * f * m) * np.exp(-m * 10)) * np.exp(-m * 5)
    return stereo(norm(out, 0.6), pan)


def object_pop(pan=0.0):
    """Furniture drops into the room: a soft rounded pop."""
    n = t(0.5)
    f = 140 + 260 * np.exp(-n * 40)
    body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-n * 12)
    puff = lowpass(rng.standard_normal(len(n)), 1800) * np.exp(-n * 60)
    return stereo(norm(body, 0.75) + norm(puff, 0.2), pan)


# ---------------------------------------------------------------- mix

def main() -> None:
    (HERE / "sfx").mkdir(exist_ok=True)
    for old in (HERE / "sfx").glob("*.wav"):  # only this run's effects
        old.unlink()
    mix = np.zeros((int(LENGTH * SR) + SR, 2))

    def place(name, audio, at, gain_db, save=True):
        audio = audio * 10 ** (gain_db / 20)
        i = int(round(at * SR))
        j = min(len(mix), i + len(audio))
        mix[max(0, i):j] += audio[max(0, -i): j - i]
        if save:
            write_wav(HERE / "sfx" / f"{name}.wav", audio)

    place("freeze_hit", freeze_hit(), FREEZE, -6)
    w, pre = whoosh(ZOOM[1] - ZOOM[0], shape=zoom_speed, pan_from=0.0, pan_to=-0.6, pre=0.15, post=0.3)
    place("zoom_whoosh", w, ZOOM[0] - pre, -3)
    place("land_tick", land_tick(), ZOOM[1], -9)
    riser = processing_riser(ROOM_REVEAL - 7.45)
    place("reconstruct_riser", riser, 7.45, -14)
    place("room_reveal", reveal_shimmer(), ROOM_REVEAL, -7)
    for k, at in enumerate(CLICKS):
        place(f"click_{k + 1}", ui_click(pan=-0.5 if k == 0 else 0.6), at, -10)
    for k, at in enumerate(CLICKS[1:]):
        place(f"send_{k + 1}", send_bloop(), at + 0.05, -13)
    for k, at in enumerate(PLACED):
        place(f"placed_chime_{k + 1}", placed_chime(), at, -11)
    for k, at in enumerate(OBJECT_POP):
        place(f"object_pop_{k + 1}", object_pop(), at, -8)
    for k, at in enumerate(PANEL):
        place(f"panel_click_{k + 1}", ui_click(pan=0.7 - 1.3 * k), at, -13)
        pw, ppre = whoosh(0.3, lo=300, hi=1800, pan_from=0.6 - 1.2 * k, pan_to=0.2 - 0.4 * k, pre=0.05, post=0.15)
        place(f"panel_whoosh_{k + 1}", pw, at - ppre, -20)
    # The camera drops into the room: one swell over the descent only.
    a, b = CAMERA_DESCENT
    cw, cpre = whoosh(b - a, lo=120, hi=1100, pan_from=-0.2, pan_to=0.2, pre=0.25, post=0.6,
                      shape=lambda u: np.sin(np.pi * np.clip(u, 0, 1)) ** 0.6)
    place("camera_push", cw, a - cpre, -14)

    mix = mix[: int(LENGTH * SR)]
    mix *= 10 ** (-1.0 / 20) / max(1e-9, np.abs(mix).max())  # peak -1 dBFS
    write_wav(HERE / STEM, mix)
    print(f"{STEM} {len(mix) / SR:.2f}s, {len(list((HERE / 'sfx').glob('*.wav')))} effects")


def write_wav(path: Path, x: np.ndarray) -> None:
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(SR)
        f.writeframes(pcm.tobytes())


if __name__ == "__main__":
    main()
