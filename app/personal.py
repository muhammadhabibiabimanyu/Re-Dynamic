"""The personal touches: greeting you by name, your own notes, favorite artists.

* Greeting: shortly after the app starts, and whenever you come back after
  10+ minutes away from the keyboard and mouse, the eyes wake up and the island
  says "Good morning, Re" (or "Selamat pagi, Re"), with a one-line look at the day.
* Notes: every N minutes while you're at the PC, one of your own short notes
  shows for a few seconds (in order, looping).
* Favorites: when a song by one of your favorite artists starts, the eyes get
  excited (sparkly star eyes with a little hop).
* Water: every N minutes at the PC, a 💧 reminder with today's litres. Click it
  (or "Drink" in the Water tab, or "I drank water" in the tray menu) to log a
  cup; that also restarts the countdown. Time away from the PC doesn't count.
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
WATER = "#5CE1E6"
WATER_RETRY = 15 * 60       # an ignored reminder comes back this much sooner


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


def litres(ml: int) -> str:
    """1500 -> '1.5', 2000 -> '2', 750 -> '0.75'."""
    return f"{ml / 1000:.2f}".rstrip("0").rstrip(".") or "0"


def water_progress(ml: int, goal: int) -> str:
    return f"{litres(ml)}/{litres(goal)} L"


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
        self.stats = None                                  # set by the app (glasses per day)
        self._water_due = self._water_every()              # seconds at the PC until the next one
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
        self._maybe_water(idle)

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

    # ---- water ---- #
    def _water_every(self) -> int:
        if not self.cfg.get("water_on", True):
            return 0
        return max(1, int(self.cfg.get("water_every", 45) or 45)) * 60

    def _maybe_water(self, idle: float):
        every = self._water_every()
        if every <= 0:
            return
        if idle > ACTIVE_WITHIN:                        # away: the countdown waits
            return
        self._water_due = min(self._water_due, every) - self.timer.interval() / 1000
        if self._water_due <= 0:
            self.remind_water()

    def _amount(self) -> tuple[int, int]:
        """(ml today, daily goal in ml)."""
        ml = self.stats.water_today() if self.stats is not None else 0
        return ml, max(100, int(self.cfg.get("water_goal_ml", 2000) or 2000))

    def water_due_in(self) -> int | None:
        """Seconds at the PC until the next reminder (None: reminders are off)."""
        return max(0, int(self._water_due)) if self._water_every() > 0 else None

    def reset_water_timer(self):
        self._water_due = self._water_every() or WATER_RETRY

    def remind_water(self):
        ml, goal = self._amount()
        self._water_due = min(WATER_RETRY, self._water_every() or WATER_RETRY)  # until a drink is logged
        lang = self.cfg.get("greeting_lang", "en")
        cup = int(self.cfg.get("water_cup_ml", 250) or 250)
        if lang == "id":
            text = "Waktunya minum air" if ml < goal else "Minum lagi, yuk"
            sub = f"klik kalau sudah minum {cup} ml"
        else:
            text = "Time for some water" if ml < goal else "Another sip?"
            sub = f"click when you've had {cup} ml"
        self.react.emit("blink")
        from .sounds import play
        play(self.cfg.get("water_sound", "drop"))
        self.note.emit({"kind": "water", "icon": "💧", "emoji": True, "color": WATER,
                        "text": text, "sub": sub, "seconds": 12.0,
                        "progress": min(1.0, ml / goal), "progress_text": water_progress(ml, goal)})

    def drank_water(self, ml: int | None = None):
        """A drink logged (one cup by default): count it, cheer, restart the countdown."""
        ml = int(ml or self.cfg.get("water_cup_ml", 250) or 250)
        before, goal = self._amount()
        if self.stats is not None:
            self.stats.add_water(ml)
        total, goal = self._amount()
        self.reset_water_timer()
        lang = self.cfg.get("greeting_lang", "en")
        reached = before < goal <= total
        if reached:
            text = "Goal reached!" if lang != "id" else "Target tercapai!"
        else:
            text = "Nice, stay hydrated" if lang != "id" else "Mantap, tetap terhidrasi"
        self.react.emit("excited" if reached else "blink")
        self.note.emit({"kind": "water", "face": "excited" if reached else "happy", "color": WATER,
                        "text": text, "sub": f"+{ml} ml", "seconds": 4.0,
                        "progress": min(1.0, total / goal), "progress_text": water_progress(total, goal)})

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
