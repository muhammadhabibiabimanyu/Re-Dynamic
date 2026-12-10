"""Notices Steam games you play and how long you played them.

A game is anything run from a Steam library's steamapps\\common folder that
comes to the foreground (Wallpaper Engine and Steam's own tools excluded). Its
session lasts until none of the processes we saw for it are running any more;
then `finished(name, seconds)` fires. `played(name, seconds)` fires every tick
while it runs, so the weekly stats stay right even if this app closes first.
"""
from __future__ import annotations

import ctypes
import logging
import re
import time
from ctypes import wintypes
from pathlib import Path

import psutil
from PySide6.QtCore import QObject, QTimer, Signal

log = logging.getLogger("personal_ui")

TICK = 5                    # seconds between checks
MIN_SESSION = 60            # shorter sessions (a quick look, a crash) aren't reported
SKIP_FOLDERS = {"wallpaper_engine", "steamworks shared", "steamvr", "steam controller configs"}
SKIP_EXES = re.compile(r"crash|report|unins|redist|setup|vc_?redist|dxsetup|easyanticheat_setup",
                       re.I)

user32 = ctypes.windll.user32
user32.GetForegroundWindow.restype = wintypes.HWND


def _foreground_pid() -> int | None:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value or None


def game_folder(exe: str) -> tuple[Path, str] | None:
    """(steamapps dir, game folder name) if the exe belongs to a Steam game."""
    parts = Path(exe).parts
    low = [p.lower() for p in parts]
    for i in range(len(low) - 2):
        if low[i] == "steamapps" and low[i + 1] == "common" and i + 2 < len(parts) - 1:
            folder = parts[i + 2]
            if folder.lower() in SKIP_FOLDERS or SKIP_EXES.search(parts[-1]):
                return None
            return Path(*parts[:i + 1]), folder
    return None


_names: dict[str, str] = {}


def game_name(steamapps: Path, folder: str) -> str:
    """The game's name from Steam's appmanifest files, else its folder name."""
    key = f"{steamapps}|{folder}".lower()
    if key not in _names:
        name = folder
        try:
            for acf in steamapps.glob("appmanifest_*.acf"):
                text = acf.read_text(encoding="utf-8", errors="ignore")
                m = re.search(r'"installdir"\s+"([^"]*)"', text)
                if m and m.group(1).lower() == folder.lower():
                    n = re.search(r'"name"\s+"([^"]*)"', text)
                    if n and n.group(1).strip():
                        name = n.group(1).strip()
                    break
        except OSError:
            pass
        _names[key] = name
    return _names[key]


def format_played(secs: float) -> str:
    mins = int(round(secs / 60))
    h, m = divmod(mins, 60)
    if h and m:
        return f"{h}h {m}m"
    return f"{h}h" if h else f"{max(1, m)}m"


class GameTracker(QObject):
    played = Signal(str, float)       # game name, seconds since the last tick
    finished = Signal(str, float)     # game name, length of the whole session
    started = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.sessions: dict[str, dict] = {}     # name -> {"pids", "start", "last"}
        self._exe_cache: dict[int, str | None] = {}
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(TICK * 1000)

    def _exe(self, pid: int) -> str | None:
        if pid not in self._exe_cache:
            try:
                self._exe_cache[pid] = psutil.Process(pid).exe()
            except (psutil.Error, OSError):
                self._exe_cache[pid] = None
            if len(self._exe_cache) > 200:
                self._exe_cache.pop(next(iter(self._exe_cache)))
        return self._exe_cache[pid]

    def _tick(self):
        now = time.monotonic()
        try:
            pid = _foreground_pid()
            exe = self._exe(pid) if pid else None
            found = game_folder(exe) if exe else None
            if found:
                name = game_name(*found)
                s = self.sessions.get(name)
                if s is None:
                    s = self.sessions[name] = {"pids": set(), "start": now, "last": now}
                    log.info("game started: %s", name)
                    self.started.emit(name)
                s["pids"].add(pid)
        except Exception:
            log.exception("game check failed")
        for name, s in list(self.sessions.items()):
            alive = {p for p in s["pids"] if psutil.pid_exists(p)}
            s["pids"] = alive
            if alive:
                self.played.emit(name, now - s["last"])
                s["last"] = now
            else:
                del self.sessions[name]
                length = s["last"] - s["start"]
                log.info("game closed: %s after %s", name, format_played(length))
                if length >= MIN_SESSION:
                    self.finished.emit(name, length)

    def playing(self) -> str | None:
        return next(iter(self.sessions), None)
