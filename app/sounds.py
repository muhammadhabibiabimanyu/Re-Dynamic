"""Short reminder sounds, made in code (no sound files to ship).

Each sound is rendered once to a small .wav in data/sounds and played with
Windows' own player, so it costs nothing while idle and never blocks the UI.
"""
from __future__ import annotations

import logging
import wave
import winsound

import numpy as np

from .store import DATA_DIR

log = logging.getLogger("personal_ui")

RATE = 44100
VERSION = 1                     # bump after changing a sound, so the .wav is rendered again
SOUND_DIR = DATA_DIR / "sounds"
SOUNDS = {"drop": "Drop", "chime": "Chime", "bubbles": "Bubbles"}


def _t(secs: float) -> np.ndarray:
    return np.arange(int(RATE * secs)) / RATE


def _bloop(f0: float, f1: float, secs: float = 0.16, sweep: float = 0.05) -> np.ndarray:
    """A water drop: a sine whose pitch jumps up fast, then fades."""
    t = _t(secs)
    f = f1 - (f1 - f0) * np.exp(-t / sweep)
    phase = 2 * np.pi * np.cumsum(f) / RATE
    env = np.minimum(1, t / 0.004) * np.exp(-t / (secs * 0.32))
    return np.sin(phase) * env


def _bell(freq: float, secs: float = 0.9) -> np.ndarray:
    """A soft glassy bell: a few partials with their own decays."""
    t = _t(secs)
    out = np.zeros_like(t)
    for mult, amp, decay in ((1, 1.0, 0.45), (2.01, 0.35, 0.22), (3.0, 0.15, 0.12), (4.2, 0.06, 0.07)):
        out += amp * np.sin(2 * np.pi * freq * mult * t) * np.exp(-t / decay)
    return out * np.minimum(1, t / 0.003)


def _mix(parts, secs: float) -> np.ndarray:
    out = np.zeros(int(RATE * secs))
    for start, wave_ in parts:
        i = int(start * RATE)
        n = min(len(wave_), len(out) - i)
        out[i:i + n] += wave_[:n]
    return out


def render(name: str) -> np.ndarray:
    if name == "chime":
        w = _mix([(0.0, _bell(1318.5)), (0.14, _bell(1975.5, 1.0) * 0.8)], 1.25)
    elif name == "bubbles":
        w = _mix([(0.00, _bloop(380, 900, 0.12)), (0.09, _bloop(460, 1100, 0.12) * 0.8),
                  (0.17, _bloop(560, 1350, 0.13) * 0.7), (0.24, _bloop(700, 1650, 0.16) * 0.6)], 0.5)
    else:                                                  # "drop": two drops, the second softer
        w = _mix([(0.0, _bloop(500, 1250, 0.18)), (0.16, _bloop(620, 1500, 0.2) * 0.55)], 0.45)
    w = w / max(1e-6, float(np.abs(w).max())) * 0.42       # gentle: about -7.5 dBFS at the peak
    fade = min(len(w), int(RATE * 0.02))
    w[-fade:] *= np.linspace(1, 0, fade)                   # no click at the end
    return w


def path_for(name: str):
    name = name if name in SOUNDS else "drop"
    p = SOUND_DIR / f"{name}.v{VERSION}.wav"
    if not p.exists():
        SOUND_DIR.mkdir(parents=True, exist_ok=True)
        pcm = (render(name) * 32767).astype("<i2").tobytes()
        with wave.open(str(p), "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(RATE)
            f.writeframes(pcm)
        for old in SOUND_DIR.glob(f"{name}.v*.wav"):   # sounds from an older version
            if old != p:
                old.unlink(missing_ok=True)
    return p


def play(name: str) -> None:
    """Play a sound without waiting for it ('off' or '' does nothing)."""
    if not name or name == "off":
        return
    try:
        winsound.PlaySound(str(path_for(name)),
                           winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
    except Exception:
        log.warning("could not play sound %s", name, exc_info=True)
