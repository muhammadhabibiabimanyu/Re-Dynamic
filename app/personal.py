"""The personal touches: greeting you by name, your own notes, favorite artists.

* Greeting: shortly after the app starts, and whenever you come back after
  10+ minutes away from the keyboard and mouse, the eyes wake up and the island
  says "Good morning, Re" (or "Selamat pagi, Re"), with a one-line look at the day.
* Notes: every N minutes while you're at the PC, one of your own short notes
  shows for a few seconds (in order, looping).
* Favorites: when a song by one of your favorite artists starts, the eyes get
  excited (sparkly star eyes with a little hop).
"""
from __future__ import annotations

import ctypes
import random
import time
from ctypes import wintypes
from datetime import datetime

from PySide6.QtCore import QObject, QTimer, Signal

from .store import parse_due

AWAY_AFTER = 10 * 60        # s without input before you count as "away"
GREET_GAP = 30 * 60         # at most one greeting per half hour
ACTIVE_WITHIN = 90          # notes only show if you touched the PC this recently
PINK = "#FF6FA8"


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def idle_seconds() -> float:
    info = _LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return max(0, ctypes.windll.kernel32.GetTickCount() - info.dwTime) / 1000.0


def is_favorite(artist: str, favorites) -> bool:
    a = (artist or "").casefold()
    if not a:
        return False
    for fav in favorites or []:
        f = (fav or "").strip().casefold()
        if f and (f in a or a in f):
            return True
    return False


def greeting(name: str, lang: str, hour: int | None = None) -> str:
    h = datetime.now().hour if hour is None else hour
    name = (name or "").strip()
    if lang == "id":
        if h < 4:
            return f"Belum tidur, {name}?" if name else "Belum tidur?"
        word = ("Selamat pagi" if h < 11 else "Selamat siang" if h < 15
                else "Selamat sore" if h < 18 else "Selamat malam")
    else:
        if h < 4:
            return f"Still up, {name}?" if name else "Still up?"
        word = ("Good morning" if h < 12 else "Good afternoon" if h < 17 else "Good evening")
    return f"{word}, {name}" if name else word


class Personal(QObject):
    note = Signal(dict)         # for Island.notify(**note)
    react = Signal(str)         # for Island.eyes_react

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.cfg = state.config
        self._away = False
        self._last_greet = -1e9
        self._last_note = time.monotonic()
        self._note_i = None
        self._fav_key = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(5000)
        state.media_changed.connect(self._on_media)
        QTimer.singleShot(7000, self.greet)              # hello after start-up

    # ---- greeting ---- #
    def _tick(self):
        idle = idle_seconds()
        if idle >= AWAY_AFTER:
            self._away = True
        elif self._away and idle < 5:
            self._away = False
            self.greet()                                   # you're back
        self._maybe_note(idle)

    def greet(self, force: bool = False):
        if not self.cfg.get("greet", True) and not force:
            return
        now = time.monotonic()
        if not force and now - self._last_greet < GREET_GAP:
            return
        self._last_greet = now
        lang = self.cfg.get("greeting_lang", "en")
        self.react.emit("blink")
        self.note.emit({"kind": "greeting", "face": "happy", "seconds": 6.0, "color": "#F5F5F7",
                        "text": greeting(self.cfg.get("user_name", ""), lang),
                        "sub": self._day_line(lang)})

    def _day_line(self, lang: str) -> str:
        today = datetime.now().date()
        due_today = [it for it in self.state.tasks.pending()
                     if (d := parse_due(it.get("due", ""))) and d.date() == today]
        if due_today:
            n = len(due_today)
            if lang == "id":
                return f"{n} tugas tenggat hari ini"
            return f"{n} assignment{'s' if n > 1 else ''} due today"
        w = self.state.weather
        if w.get("ok"):
            return f"{round(w.get('temp', 0))}{w.get('unit', '°')[:1]} {w.get('label', '')}".strip()
        return ""

    # ---- your notes ---- #
    def _maybe_note(self, idle: float):
        notes = [n.strip() for n in self.cfg.get("my_notes") or [] if n.strip()]
        every = int(self.cfg.get("notes_every", 30) or 0)
        if not notes or every <= 0 or idle > ACTIVE_WITHIN:
            return
        if time.monotonic() - self._last_note < every * 60:
            return
        self.show_note()

    def show_note(self):
        notes = [n.strip() for n in self.cfg.get("my_notes") or [] if n.strip()]
        if not notes:
            return
        self._last_note = time.monotonic()
        if self._note_i is None:
            self._note_i = random.randrange(len(notes))
        self._note_i = (self._note_i + 1) % len(notes)
        self.note.emit({"kind": "note", "text": notes[self._note_i], "icon": "",
                        "color": "#C9A7FF", "seconds": 7.0})

    # ---- favorite artists ---- #
    def _on_media(self):
        m = self.state.media
        if not (m.get("active") and m.get("playing") and m.get("title")) or m.get("unknown"):
            return
        key = (m.get("title"), m.get("artist"))
        if key == self._fav_key:
            return
        self._fav_key = key
        if is_favorite(m.get("artist", ""), self.cfg.get("favorite_artists")):
            self.react.emit("excited")
            self.note.emit({"kind": "favorite", "face": "excited", "color": PINK, "seconds": 5.0,
                            "text": m.get("title") or "", "sub": "♥ " + (m.get("artist") or "")})
