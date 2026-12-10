"""Windows' taskbar in the sidebar's color, through TranslucentTB.

Windows 11 draws its taskbar itself and ignores colors set from outside, so the
tint goes through TranslucentTB (portable copy in tools/TranslucentTB, or the
Store version). TranslucentTB reloads its settings.json whenever it changes;
we keep the "desktop" appearance set to the sidebar's panel color and rewrite
it only when that color changes (e.g. a new wallpaper).
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import time
from pathlib import Path

import psutil
from PySide6.QtCore import QObject, QTimer

from .store import ROOT

log = logging.getLogger("personal_ui")

PORTABLE_DIR = ROOT / "tools" / "TranslucentTB"
STORE_SETTINGS = (Path(os.environ.get("LOCALAPPDATA", "")) / "Packages"
                  / "28017CharlesMilette.TranslucentTB_v826wp6bftszj" / "RoamingState" / "settings.json")
HEADER = "// See https://TranslucentTB.github.io/config for more information\n"


def settings_path() -> Path | None:
    for p in (PORTABLE_DIR / "settings.json", STORE_SETTINGS):
        if p.exists():
            return p
    return None


def _running() -> bool:
    for proc in psutil.process_iter(["name"]):
        if (proc.info["name"] or "").lower() == "translucenttb.exe":
            return True
    return False


def _stop_ours() -> None:
    """Quit the portable TranslucentTB we started (it holds the taskbar's styling
    hook, which Windhawk's Taskbar Styler needs when it does the coloring)."""
    ours = os.path.normcase(str(PORTABLE_DIR))
    for proc in psutil.process_iter(["name", "exe"]):
        try:
            if ((proc.info["name"] or "").lower() == "translucenttb.exe"
                    and os.path.normcase(proc.info["exe"] or "").startswith(ours)):
                proc.terminate()
                log.info("stopped TranslucentTB")
        except psutil.Error:
            pass


def _clean_env() -> dict:
    """Our environment minus the packaged app's own folders on PATH, so
    TranslucentTB doesn't load our DLLs (and lock them during a rebuild)."""
    import sys
    env = dict(os.environ)
    ours = [p for p in (getattr(sys, "_MEIPASS", None), os.path.dirname(sys.executable)) if p]
    keep = [p for p in env.get("PATH", "").split(os.pathsep)
            if p and not any(os.path.normcase(p).startswith(os.path.normcase(o)) for o in ours)]
    env["PATH"] = os.pathsep.join(keep)
    return env


def _read(path: Path) -> dict:
    text = path.read_text(encoding="utf-8-sig")
    body = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("//"))
    return json.loads(body)


class TaskbarTint(QObject):
    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.cfg = state.config
        self._written = None
        self._born = time.monotonic()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.sync)
        self.timer.start(3000)
        QTimer.singleShot(1500, self.start)

    def start(self):
        """Run the portable TranslucentTB if it isn't running yet."""
        if not self.cfg.get("taskbar_tint", True):
            return
        exe = PORTABLE_DIR / "TranslucentTB.exe"
        if exe.exists() and not _running():
            try:
                import ctypes, sys
                k32 = ctypes.windll.kernel32
                meipass = getattr(sys, "_MEIPASS", None)
                if meipass:
                    k32.SetDllDirectoryW(None)       # children inherit it: don't hand ours over
                try:
                    subprocess.Popen([str(exe)], cwd=str(PORTABLE_DIR), env=_clean_env(),
                                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
                finally:
                    if meipass:
                        k32.SetDllDirectoryW(meipass)
                log.info("started TranslucentTB")
            except OSError:
                log.warning("could not start TranslucentTB", exc_info=True)
        self.sync()

    def _color(self) -> str:
        """The sidebar's panel color, as TranslucentTB's #RRGGBBAA."""
        c = self.state.island_bg()
        a = max(0.92, min(1.0, float(self.cfg.get("island_opacity", 70)) / 100))
        return f"#{c.red():02X}{c.green():02X}{c.blue():02X}{round(a * 255):02X}"

    def sync(self):
        path = settings_path()
        if path is None:
            return
        on = bool(self.cfg.get("taskbar_tint", True))
        if not on:
            if self._written != "off":
                _stop_ours()
                self._written = "off"
            return
        if getattr(self.state, "wallpaper_bg", None) is None and time.monotonic() - self._born < 20:
            return                    # wait for the wallpaper color, so it doesn't flash at login
        want = ("clear", self._color())
        if want == self._written:
            return
        try:
            data = _read(path)
            desk = data.setdefault("desktop_appearance", {})
            if (desk.get("accent"), (desk.get("color") or "").upper()) != want:
                desk["accent"], desk["color"] = want
                desk["show_line"] = False
                tmp = path.with_suffix(".tmp")
                tmp.write_text(HEADER + json.dumps(data, indent=2), encoding="utf-8-sig")
                os.replace(tmp, path)
                log.info("taskbar color %s", want[1])
            self._written = want
        except Exception:
            log.warning("could not update TranslucentTB settings", exc_info=True)
