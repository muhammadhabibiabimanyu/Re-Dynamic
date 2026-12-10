"""Colours from your wallpaper, for the island when nothing is playing.

Wallpaper Engine: reads its config.json (next to wallpaper64.exe) for the
wallpaper on the first monitor, then that wallpaper's preview image (videos
and scenes always ship one). Otherwise the normal Windows wallpaper.
Checked every 30 s; only the file's timestamp is read unless it changed.
"""
from __future__ import annotations

import ctypes
import json
import logging
from pathlib import Path

import psutil
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage

log = logging.getLogger("personal_ui")

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp"}
SPI_GETDESKWALLPAPER = 0x0073


def _wallpaper_engine_dir() -> Path | None:
    for proc in psutil.process_iter(["name", "exe"]):
        try:
            if (proc.info["name"] or "").lower() in ("wallpaper64.exe", "wallpaper32.exe") and proc.info["exe"]:
                return Path(proc.info["exe"]).parent
        except (psutil.Error, OSError):
            continue
    return None


def _we_image(config: Path) -> Path | None:
    data = json.loads(config.read_text(encoding="utf-8", errors="ignore"))
    for user in data.values():
        if not isinstance(user, dict):
            continue
        sel = (((user.get("general") or {}).get("wallpaperconfig") or {}).get("selectedwallpapers")) or {}
        if not sel:
            continue
        mon = sel.get("Monitor0") or next(iter(sel.values()))
        f = Path((mon or {}).get("file") or "")
        if not str(f):
            continue
        folder = f.parent if f.suffix else f
        if f.suffix.lower() in IMAGE_EXT and f.exists():
            return f
        project = folder / "project.json"
        if project.exists():
            prev = json.loads(project.read_text(encoding="utf-8", errors="ignore")).get("preview")
            if prev and (folder / prev).exists():
                return folder / prev
        for name in ("preview.jpg", "preview.png", "preview.gif"):
            if (folder / name).exists():
                return folder / name
    return None


def _windows_wallpaper() -> Path | None:
    buf = ctypes.create_unicode_buffer(520)
    if ctypes.windll.user32.SystemParametersInfoW(SPI_GETDESKWALLPAPER, 520, buf, 0) and buf.value:
        p = Path(buf.value)
        return p if p.exists() else None
    return None


class WallpaperWatcher(QObject):
    changed = Signal(object)          # QImage (small) or None

    def __init__(self, parent=None):
        super().__init__(parent)
        self._we_dir: Path | None = None
        self._stamp = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.check)
        self.timer.start(30_000)
        QTimer.singleShot(2000, self.check)

    def current(self) -> Path | None:
        try:
            if self._we_dir is None or not (self._we_dir / "config.json").exists():
                self._we_dir = _wallpaper_engine_dir()
            if self._we_dir is not None:
                img = _we_image(self._we_dir / "config.json")
                if img:
                    return img
        except Exception:
            log.debug("wallpaper engine config unreadable", exc_info=True)
        return _windows_wallpaper()

    def check(self, force: bool = False):
        try:
            path = self.current()           # finds Wallpaper Engine's folder first
            cfg = self._we_dir / "config.json" if self._we_dir else None
            stamp = (cfg.stat().st_mtime if cfg and cfg.exists() else None, )
            stamp += (str(path), path.stat().st_mtime if path else None)
        except Exception:
            return
        if stamp == self._stamp and not force:
            return
        self._stamp = stamp
        img = QImage(str(path)) if path else None
        if img is not None and not img.isNull():
            img = img.scaled(64, 64)          # plenty for picking colours
            log.info("wallpaper colours from %s", path.name)
        else:
            img = None
        self.changed.emit(img)
