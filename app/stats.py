"""Personal stats for the island's Stats tab ("mini Wrapped").

Kept per day in data/stats.json (the last 60 days):
  listening seconds and plays per song (a play counts after 30 s),
  focus seconds and finished focus sessions, and assignments checked off.
"""
from __future__ import annotations

import json
import time
from datetime import date, timedelta

from PySide6.QtCore import QObject, QTimer, Signal

from .store import DATA_DIR

STATS_PATH = DATA_DIR / "stats.json"
TICK = 5                    # seconds between samples
PLAY_AFTER = 30             # a song counts as played after this many seconds
STREAK_MIN_SECS = 10 * 60   # a day counts for the streak with 10+ min of focus
KEEP_DAYS = 60


def _today() -> str:
    return date.today().isoformat()


class Stats(QObject):
    changed = Signal()

    def __init__(self, state, focus, parent=None):
        super().__init__(parent)
        self.state = state
        self.focus = focus
        self.days: dict[str, dict] = {}
        self._load()
        self._dirty = False
        self._last_save = time.monotonic()
        self._track = None          # (title, artist) currently counted
        self._track_secs = 0.0      # seconds heard in this play
        self._counted = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(TICK * 1000)
        focus.finished.connect(self._focus_finished)
        state.task_completed.connect(self._task_done)

    # ---- storage ---- #
    def _load(self):
        try:
            self.days = json.loads(STATS_PATH.read_text(encoding="utf-8")).get("days", {})
        except (OSError, ValueError):
            self.days = {}

    def save(self, force: bool = False):
        if not self._dirty and not force:
            return
        cutoff = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
        self.days = {d: v for d, v in self.days.items() if d >= cutoff}
        tmp = STATS_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps({"days": self.days}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(STATS_PATH)
        self._dirty = False
        self._last_save = time.monotonic()

    def _day(self, d: str | None = None) -> dict:
        day = self.days.setdefault(d or _today(), {})
        day.setdefault("songs", {})
        day.setdefault("focus_secs", 0)
        day.setdefault("focus_sessions", 0)
        day.setdefault("tasks_done", 0)
        return day

    # ---- sampling ---- #
    def _tick(self):
        m = self.state.media
        changed = False
        if m.get("active") and m.get("playing") and m.get("title"):
            key = (m.get("title") or "", m.get("artist") or "")
            if key != self._track:
                self._track, self._track_secs, self._counted = key, 0.0, False
            self._track_secs += TICK
            song = self._day()["songs"].setdefault(f"{key[0]}␟{key[1]}",
                                                   {"title": key[0], "artist": key[1],
                                                    "plays": 0, "secs": 0})
            song["secs"] += TICK
            if not self._counted and self._track_secs >= PLAY_AFTER:
                self._counted = True
                song["plays"] += 1
                changed = True
            self._dirty = True
        elif not m.get("active"):
            self._track = None
        if self.focus.running and self.focus.mode == "focus":
            self._day()["focus_secs"] += TICK
            self._dirty = True
        if self._dirty and time.monotonic() - self._last_save > 60:
            self.save()
        if changed:
            self.changed.emit()

    def _focus_finished(self, mode: str):
        if mode == "focus":
            self._day()["focus_sessions"] += 1
            self._dirty = True
            self.save()
            self.changed.emit()

    def _task_done(self, done: bool):
        day = self._day()
        day["tasks_done"] = max(0, day["tasks_done"] + (1 if done else -1))
        self._dirty = True
        self.save()
        self.changed.emit()

    # ---- summaries ---- #
    def _last_days(self, n: int) -> list[str]:
        today = date.today()
        return [(today - timedelta(days=i)).isoformat() for i in range(n)]

    def summary(self) -> dict:
        week = self._last_days(7)
        songs: dict[str, dict] = {}
        artists: dict[str, float] = {}
        for d in week:
            for k, s in self.days.get(d, {}).get("songs", {}).items():
                agg = songs.setdefault(k, {"title": s["title"], "artist": s["artist"],
                                           "plays": 0, "secs": 0})
                agg["plays"] += s["plays"]
                agg["secs"] += s["secs"]
                if s["artist"]:
                    artists[s["artist"]] = artists.get(s["artist"], 0) + s["secs"]
        top_songs = sorted((s for s in songs.values() if s["plays"] > 0),
                           key=lambda s: (s["plays"], s["secs"]), reverse=True)[:5]
        top_artists = sorted(artists.items(), key=lambda a: a[1], reverse=True)[:4]
        today = self.days.get(_today(), {})
        focus_week = [self.days.get(d, {}).get("focus_secs", 0) for d in reversed(week)]
        return {
            "top_songs": top_songs,
            "top_artists": [{"artist": a, "minutes": round(secs / 60)} for a, secs in top_artists],
            "listen_minutes": round(sum(s["secs"] for s in songs.values()) / 60),
            "focus_today": round(today.get("focus_secs", 0) / 60),
            "sessions_today": today.get("focus_sessions", 0),
            "focus_week": focus_week,                      # oldest → today, seconds
            "streak": self.streak(),
            "tasks_week": sum(self.days.get(d, {}).get("tasks_done", 0) for d in week),
        }

    def streak(self) -> int:
        """Days in a row with 10+ minutes of focus (today counts once it gets there)."""
        n = 0
        day = date.today()
        if self.days.get(day.isoformat(), {}).get("focus_secs", 0) < STREAK_MIN_SECS:
            day -= timedelta(days=1)         # today isn't over yet: start from yesterday
        while self.days.get(day.isoformat(), {}).get("focus_secs", 0) >= STREAK_MIN_SECS:
            n += 1
            day -= timedelta(days=1)
        return n
