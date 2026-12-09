"""Personal UI: Dynamic Island + audio visualizer for this PC.

Run with:  .venv\\Scripts\\pythonw.exe main.py   (or double-click "Personal UI.lnk")
"""
from __future__ import annotations

import ctypes
import logging
from logging.handlers import RotatingFileHandler
import os
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

from PySide6.QtCore import QAbstractNativeEventFilter, QLockFile, QTimer, QUrl
from PySide6.QtGui import QAction, QColor, QDesktopServices
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from app import theme
from app.discord_setup import DiscordSetup
from app.discord_source import DiscordService
from app.island import Island
from app.recognizer import RecognitionService
from app.settings import SettingsWindow
from app.alerts import Alerts
from app.focus import FocusTimer
from app.personal import Personal
from app.stats import Stats
from app.services import (AudioCapture, LyricsService, MediaService, SystemService,
                          VolumeWatcher, WeatherService)
from app.state import AppState
from app.store import DATA_DIR, ROOT, Assignments, Config
from app.visualizer import Visualizer

# keep the log small: 1 MB, plus two older copies
_log_handler = RotatingFileHandler(DATA_DIR / "app.log", maxBytes=1_000_000, backupCount=2,
                                   encoding="utf-8")
logging.basicConfig(level=logging.INFO, handlers=[_log_handler],
                    format="%(asctime)s %(levelname)s %(message)s")
sys.excepthook = lambda *exc: logging.error("Unhandled exception", exc_info=exc)

APP_NAME = "Re Dynamic"            # default; you can rename it in Settings → Personal
OLD_NAMES = ("Personal UI",)       # earlier names: their shortcuts get replaced
STARTUP_DIR = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup"


BAD_FILE_CHARS = set('<>:"/|?*') | {"\\"}


def _file_name(name: str) -> str:
    clean = "".join(ch for ch in (name or "") if ch not in BAD_FILE_CHARS).strip(" .")
    return clean or APP_NAME


def startup_lnk(name: str) -> Path:
    return STARTUP_DIR / f"{_file_name(name)}.lnk"


def local_lnk(name: str) -> Path:
    return ROOT / f"{_file_name(name)}.lnk"


# --------------------------------------------------------------------------- #
# Shortcuts (Startup folder + one in the project folder to double-click)
# --------------------------------------------------------------------------- #
def _pythonw() -> str:
    exe = Path(sys.executable)
    candidate = exe.with_name("pythonw.exe")
    return str(candidate if candidate.exists() else exe)


def make_shortcut(path: Path) -> None:
    def q(s) -> str:
        return "'" + str(s).replace("'", "''") + "'"
    if getattr(sys, "frozen", False):          # packaged .exe: start it directly
        target, args = sys.executable, ""
    else:
        target, args = _pythonw(), '"' + str(ROOT / "main.py") + '"'
    script = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut(" + q(path) + ");"
        "$s.TargetPath=" + q(target) + ";"
        "$s.Arguments=" + q(args) + ";"
        "$s.WorkingDirectory=" + q(ROOT) + ";"
        "$s.Description=" + q(path.stem) + ";"
        "$s.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                   creationflags=0x08000000, check=False)  # CREATE_NO_WINDOW


def sync_shortcuts(config, force: bool = False) -> None:
    """Shortcuts carry the app's name: drop ones with an old name, make the
    current ones (the Startup one only if "Start with Windows" is on)."""
    name = config.get("app_name") or APP_NAME
    stale = {*OLD_NAMES, config.get("shortcut_name") or ""} - {name, ""}
    for old in stale:
        for path in (startup_lnk(old), local_lnk(old)):
            if path.exists():
                path.unlink()
    for path, wanted in ((local_lnk(name), True),
                         (startup_lnk(name), bool(config.get("start_with_windows")))):
        if wanted and (force or not path.exists()):
            make_shortcut(path)
        elif not wanted and path.exists():
            path.unlink()
    config.set("shortcut_name", name)


# --------------------------------------------------------------------------- #
# Full-screen detection (hide widgets over games / full-screen video)
# --------------------------------------------------------------------------- #
class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


user32 = ctypes.windll.user32
user32.GetForegroundWindow.restype = wintypes.HWND
user32.MonitorFromWindow.restype = wintypes.HANDLE
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
GWL_STYLE, WS_CAPTION = -16, 0x00C00000
SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


def foreground_is_fullscreen(own: set[int]) -> bool:
    hwnd = user32.GetForegroundWindow()
    if not hwnd or int(hwnd) in own:
        return False
    cls = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, cls, 256)
    if cls.value in SHELL_CLASSES:
        return False
    if (user32.GetWindowLongW(hwnd, GWL_STYLE) & WS_CAPTION) == WS_CAPTION:
        return False  # normal / maximised window with a title bar
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 2), ctypes.byref(mi))
    m = mi.rcMonitor
    return (rect.left <= m.left and rect.top <= m.top
            and rect.right >= m.right and rect.bottom >= m.bottom)


SWP_NOZORDER, SWP_NOACTIVATE, SWP_NOOWNERZORDER = 0x0004, 0x0010, 0x0200


def heal_native_geometry(widget) -> bool:
    """Put a window back to its intended size and place.

    A game that switches resolution or display scaling can shrink our windows
    (e.g. the island to 696 px instead of 870 px at 125 %). Qt quietly accepts
    the smaller size even for fixed-size windows, so the island stays cut off
    and clicks land in the wrong spot until it's resized back."""
    if (not widget.isVisible() or widget.isFullScreen() or widget.isMaximized()
            or widget.isMinimized()):
        return False
    lo, hi = widget.minimumSize(), widget.maximumSize()
    if lo == hi and widget.size() != lo:                  # fixed-size window got squeezed
        logging.info("window %r was %sx%s, should be %sx%s: fixed", widget.windowTitle(),
                     widget.width(), widget.height(), lo.width(), lo.height())
        widget.resize(lo)
        return True
    # Qt and Windows disagree (Qt thinks it already has the right size)
    hwnd = wintypes.HWND(int(widget.winId()))
    scr = widget.screen() or QApplication.primaryScreen()
    dpr = scr.devicePixelRatio()
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 2), ctypes.byref(mi)):
        return False
    g, sg = widget.geometry(), scr.geometry()
    want = (round(mi.rcMonitor.left + (g.x() - sg.x()) * dpr),
            round(mi.rcMonitor.top + (g.y() - sg.y()) * dpr),
            round(g.width() * dpr), round(g.height() * dpr))
    r = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return False
    have = (r.left, r.top, r.right - r.left, r.bottom - r.top)
    if all(abs(x - y) <= 2 for x, y in zip(want, have)):
        return False
    logging.info("window %r is %s on screen, should be %s: fixed", widget.windowTitle(), have, want)
    user32.SetWindowPos(hwnd, None, *want, SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOOWNERZORDER)
    widget.update()
    return True


# --------------------------------------------------------------------------- #
# App
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# Global shortcut: Win+Alt+I opens / closes the island
# --------------------------------------------------------------------------- #
WM_HOTKEY = 0x0312
HOTKEY_ID = 0x5049            # "PI"
MOD_ALT, MOD_WIN, MOD_NOREPEAT = 0x0001, 0x0008, 0x4000


class HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, callbacks: dict):
        super().__init__()
        self.callbacks = callbacks          # hotkey id -> function

    def nativeEventFilter(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam in self.callbacks:
                QTimer.singleShot(0, self.callbacks[msg.wParam])
                return True, 0
        return False, 0


class PersonalUI:
    def __init__(self, app: QApplication):
        self.app = app
        self.config = Config()
        self.state = AppState(self.config, Assignments())

        self.media = MediaService()
        self.media.changed.connect(lambda d: self.state.set_media(d, "system"))
        self.media.start()

        self.weather = WeatherService(self.config)
        self.weather.changed.connect(self.state.set_weather)
        self.weather.start()

        self.system = SystemService()
        self.system.changed.connect(self.state.set_system)
        self.system.poll()

        self.audio = AudioCapture()

        # Discord music bot (Cloudy) via your helper bot, plus Shazam fallback
        self.discord = DiscordService(self.config)
        self.discord.changed.connect(lambda d: self.state.set_media(d, "discord"))
        self.discord.start()
        self.recognizer = RecognitionService(self.config, self.audio)
        self.recognizer.changed.connect(lambda d: self.state.set_media(d, "recognized"))
        self.state.media_changed.connect(
            lambda: self.recognizer.set_wanted(self.state.wants_recognition()))
        self.recognizer.set_wanted(self.state.wants_recognition())
        self.recognizer.start()
        self._setup_dialog = None
        self._settings = None

        self.island = Island(self.state, self.media)
        self.island.stats_callback = self.system.poll
        self.island.settings_callback = self.open_settings
        self.island.audio = self.audio
        self.visualizer = Visualizer(self.state, self.audio, "widget")
        self.visualizer.moved.connect(
            lambda p: self.config.set("visualizer_pos", [p.x(), p.y()]))
        self.taskbar_viz = Visualizer(self.state, self.audio, "taskbar")
        self.visualizers = (self.visualizer, self.taskbar_viz)

        # notifications in the island: volume, reminders, rain, focus timer
        self.volume = VolumeWatcher()
        self.volume.changed.connect(self._on_volume)
        self.volume.start()
        self.alerts = Alerts(self.state)
        self.alerts.note.connect(lambda n: self.island.notify(**n))
        self.focus = FocusTimer(self.config)
        self.focus.finished.connect(self._on_focus_done)
        self.focus.changed.connect(self._sync_focus_action)
        self.island.set_focus(self.focus)
        self.island.option_callback = self.set_option
        # personal: weekly stats, greeting, your notes, favorite artists
        self.stats = Stats(self.state, self.focus)
        self.island.panel.stats.set_stats(self.stats)
        self.personal = Personal(self.state)
        self.personal.note.connect(lambda n: self.island.notify(**n))
        self.personal.react.connect(self.island.eyes_react)
        self.lyrics = LyricsService()
        self.lyrics.ready.connect(self._on_lyrics)
        self.lyrics.start()
        self.state.media_changed.connect(self._want_lyrics)

        if self.config.get("show_island"):
            self.island.show()
        self._fullscreen = False
        self._show_visualizers()
        self.fs_timer = QTimer()
        self.fs_timer.timeout.connect(self._check_fullscreen)
        self.fs_timer.start(1000)

        sync_shortcuts(self.config, force=not self.config.get("first_run_done"))
        self.config.set("first_run_done", True)

        self._build_tray()
        self._register_hotkey()
        app.aboutToQuit.connect(self.shutdown)
        app.screenAdded.connect(lambda *_: self._after_display_change())
        scr = app.primaryScreen()
        scr.geometryChanged.connect(lambda *_: self._after_display_change())
        scr.logicalDotsPerInchChanged.connect(lambda *_: self._after_display_change())

    # ---- settings (one path for the Settings window and the tray menu) ---- #
    def _handlers(self) -> dict:
        island = lambda _: self.island.apply_settings()          # noqa: E731
        return {
            "show_island": lambda v: self.island.setVisible(v and not self._fullscreen),
            "show_visualizer": lambda _: self._show_visualizers(),
            "visualizer_style": lambda _: self._show_visualizers(),
            "visualizer_on_top": lambda _: [v.apply_flags() for v in self.visualizers],
            "visualizer_locked": lambda _: self.visualizer.apply_flags(),
            "visualizer_bars": self.visualizer.set_bars,
            "hide_in_fullscreen": lambda _: self._check_fullscreen(force=True),
            "clock_24h": lambda _: (self.island.update(), self.island.panel.update()),
            "start_with_windows": lambda _: sync_shortcuts(self.config),
            "app_name": lambda _: self._apply_name(),
            "city": lambda _: self.weather.refresh(),
            "temperature_unit": lambda _: self.weather.refresh(),
            "island_attached": island,
            "island_minimize": island,
            "island_peek": island,
            "island_open": island,
            "island_hover_ms": island,
            "island_opacity": lambda _: (self.island.apply_settings(), self.visualizer.apply_look()),
            "island_eyes": island,
            "focus_minutes": lambda _: self._sync_focus_action(),
            "rain_alerts": lambda v: v and self.alerts.check_rain(),
            "reminders": lambda v: v and self.alerts.check_tasks(),
            "lyrics": lambda _: self.island.panel.update(),
            "favorite_artists": lambda _: self.island.panel.lyrics._sync_favorite(),
            "island_blur": lambda _: (self.island.apply_settings(), self.visualizer.apply_look()),
        }

    def set_option(self, key: str, value) -> None:
        if self.config.get(key) == value:
            return
        self.config.set(key, value)
        handler = self._handlers().get(key)
        if handler:
            handler(value)
        act = self._actions.get(key)
        if act is not None and act.isChecked() != bool(value):
            act.blockSignals(True)
            act.setChecked(bool(value))
            act.blockSignals(False)
        if self._settings is not None:
            self._settings.sync(key, value)

    def open_settings(self):
        if self._settings is None:
            self._settings = SettingsWindow(self)
        self._settings.show()
        self._settings.raise_()
        self._settings.activateWindow()

    def open_discord_setup(self):
        if self._setup_dialog is None:
            self._setup_dialog = DiscordSetup(self.config, self.discord, self.discord.restart)
        self._setup_dialog.show()
        self._setup_dialog.raise_()
        self._setup_dialog.activateWindow()

    def open_data_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(DATA_DIR)))

    def reset_visualizer_position(self):
        self.config.set("visualizer_pos", None)
        self.visualizer.reset_position()

    # ---- tray ---- #
    def _toggle(self, label: str, key: str) -> QAction:
        act = QAction(label, self.menu, checkable=True)
        act.setChecked(bool(self.config.get(key)))
        act.toggled.connect(lambda on, k=key: self.set_option(k, on))
        self.menu.addAction(act)
        self._actions[key] = act
        return act

    def _build_tray(self):
        self._actions: dict[str, QAction] = {}
        self.menu = QMenu()
        settings = self.menu.addAction("Settings…", self.open_settings)
        f = settings.font()
        f.setBold(True)
        settings.setFont(f)
        self.menu.addSeparator()
        self._toggle("Show island", "show_island")
        self._toggle("Show visualizer", "show_visualizer")
        self._toggle("Lock visualizer", "visualizer_locked")
        self.menu.addSeparator()
        self.menu.addAction("Lyrics", self.show_lyrics)
        self._focus_action = self.menu.addAction("", self.focus.toggle)
        self._sync_focus_action()
        self.menu.addSeparator()
        self.menu.addAction("Discord music setup…", self.open_discord_setup)
        self.menu.addAction("Open data folder", self.open_data_folder)
        self.menu.addSeparator()
        self.menu.addAction("Quit", self.app.quit)

        self.tray = QSystemTrayIcon(theme.app_icon())
        self.tray.setToolTip(f"{self.name()} · click for settings")
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self._tray_clicked)
        self.tray.show()

    # ---- name ---- #
    def name(self) -> str:
        return (self.config.get("app_name") or APP_NAME).strip() or APP_NAME

    def _apply_name(self):
        self.app.setApplicationDisplayName(self.name())
        self.tray.setToolTip(f"{self.name()} · click for settings")
        if self._settings is not None:
            self._settings.setWindowTitle(f"Settings · {self.name()}")
        sync_shortcuts(self.config)

    # ---- island notifications ---- #
    def _on_volume(self, level: float, muted: bool):
        if not self.config.get("volume_osd", True):
            return
        if muted:
            icon, text = "", "Muted"
        else:
            icon = "" if level < 0.34 else "" if level < 0.67 else ""
            text = "Volume"
        self.island.notify("volume", text, icon=icon, seconds=1.8, queue=False,
                           progress=0.0 if muted else level, color=QColor("#F5F5F7"))

    def _want_lyrics(self):
        m = self.state.media
        key = (m.get("title"), m.get("artist")) if m.get("active") and m.get("title") else None
        if key == self.state.lyrics_key:
            return
        want = key is not None          # the setting only hides the island's lyric line
        self.state.set_lyrics(key, False if want else None)
        if want:
            self.lyrics.request(key, key[0], key[1] or "", float(m.get("duration") or 0))

    def _on_lyrics(self, key, result):
        if key == self.state.lyrics_key:
            self.state.set_lyrics(key, result)
            self.island.panel.update()

    def _on_focus_done(self, mode: str):
        if mode == "focus":
            mins = int(self.config.get("break_minutes", 5))
            self.island.notify("focus", "Focus done", sub=f"{mins}-min break started",
                               icon="", color=QColor("#5AD7A0"), seconds=8)
        else:
            self.island.notify("focus", "Break over", sub="Ready for another round?",
                               icon="", color=QColor("#5AB0FF"), seconds=8)
        self.island.eyes_react("happy")

    def _sync_focus_action(self):
        act = getattr(self, "_focus_action", None)
        if act is not None:
            mins = int(self.config.get("focus_minutes", 25))
            act.setText("Stop focus timer" if self.focus.running else f"Start focus ({mins} min)")

    def _register_hotkey(self):
        keys = {HOTKEY_ID: ("I", self.toggle_island), HOTKEY_ID + 1: ("L", self.toggle_lyrics)}
        self._hotkey_filter = HotkeyFilter({i: fn for i, (_, fn) in keys.items()})
        self.app.installNativeEventFilter(self._hotkey_filter)
        for hid, (key, _) in keys.items():
            ok = ctypes.windll.user32.RegisterHotKey(None, hid, MOD_WIN | MOD_ALT | MOD_NOREPEAT,
                                                     ord(key))
            logging.info("shortcut Win+Alt+%s %s", key, "ready" if ok else "is taken by another app")

    # ---- lyrics (the island's Lyrics tab) ---- #
    def show_lyrics(self):
        self.island.show_lyrics(4.0)

    def toggle_lyrics(self):
        isl = self.island
        if isl._expanded and isl.panel.stack.currentIndex() == 2:
            isl.collapse()
        else:
            self.show_lyrics()

    def toggle_island(self):
        logging.info("shortcut: %s the island", "closing" if self.island._expanded else "opening")
        if not self.island.isVisible():
            self.island.show()
        if self.island._expanded:
            self.island.collapse()
        else:
            self.island.expand()
            self.island.pin_open(4.0)    # stay open a moment even if the mouse is elsewhere

    def _tray_clicked(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.open_settings()

    # ---- full-screen handling ---- #
    def _check_fullscreen(self, force: bool = False):
        own = {int(self.island.winId())} | {int(v.winId()) for v in self.visualizers}
        fs = bool(self.config.get("hide_in_fullscreen")) and foreground_is_fullscreen(own)
        if fs == self._fullscreen and not force:
            self._heal_windows()
            return
        self._fullscreen = fs
        if fs:
            self.island.hide()
            if self.config.get("visualizer_on_top"):
                for v in self.visualizers:
                    v.hide()
        else:
            if self.config.get("show_island"):
                self.island.show()
            self._show_visualizers()
            self._after_display_change()

    def _after_display_change(self):
        """Games often change resolution/scaling on the way out: re-place and
        re-check our windows once things have settled."""
        self.island.place()
        for ms in (300, 1500, 4000):
            QTimer.singleShot(ms, self._heal_windows)

    def _heal_windows(self):
        for w in (self.island, *self.visualizers):
            try:
                if heal_native_geometry(w) and w is self.island:
                    self.island.place()
                    self.island._apply_blur()
            except Exception:
                logging.exception("window check failed")

    def _show_visualizers(self):
        """Show the taskbar strip and/or the glass widget, per Settings."""
        style = self.config.get("visualizer_style", "taskbar")
        on = bool(self.config.get("show_visualizer"))
        hidden = self._fullscreen and self.config.get("visualizer_on_top")
        self.taskbar_viz.setVisible(on and not hidden and style in ("taskbar", "both"))
        self.visualizer.setVisible(on and not hidden and style in ("widget", "floating", "both"))

    def shutdown(self):
        self.audio.close()
        self.discord.stop()
        self.recognizer.stop()
        self.media.stop()
        self.weather.stop()
        self.volume.stop()
        self.lyrics.stop()
        self.stats.save(force=True)
        self.tray.hide()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(Config().get("app_name") or APP_NAME)
    app.setQuitOnLastWindowClosed(False)

    lock = QLockFile(str(DATA_DIR / "app.lock"))
    if not lock.tryLock(100):
        return 0  # already running

    ui = PersonalUI(app)  # noqa: F841 (keep a reference)
    logging.info("started")
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
