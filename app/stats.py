"""Personal stats for the island's Stats tab ("mini Wrapped").

Kept per day in data/stats.json (the last 60 days):
  listening seconds and plays per song (a play counts after 30 s),
  focus seconds and finished focus sessions, assignments checked off and
  seconds played per Steam game.
Plus the day you first played each song (kept longer, for "song memories").
"""
from __future__ import annotations

import json
import random
import time
from datetime import date, datetime, timedelta

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QColor

from . import theme as T
from .store import DATA_DIR

STATS_PATH = DATA_DIR / "stats.json"
TICK = 5                    # seconds between samples
PLAY_AFTER = 30             # a song counts as played after this many seconds
STREAK_MIN_SECS = 10 * 60   # a day counts for the streak with 10+ min of focus
KEEP_DAYS = 60
KEEP_FIRSTS = 3000          # songs remembered for "you first played this on …"
MEMORY_GAP = 10 * 60        # at most one song memory every 10 minutes


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _short_date(iso: str) -> str:
    d = date.fromisoformat(iso)
    text = f"{d.day} {d.strftime('%b')}"
    return text if d.year == date.today().year else f"{text} {d.year}"


AD_MAX_SECS = 35            # Spotify ads run 15-30 s


def is_ad(m: dict) -> bool:
    """A Spotify ad: Spotify's own promos ("Spotify" as the artist) or a brand ad,
    which comes with no album and runs about 30 seconds. Real songs always have
    an album (a single's album is its own title)."""
    if "spotify" not in (m.get("app") or "").lower():
        return False
    if (m.get("artist") or "").strip().lower() == "spotify":
        return True
    if not (m.get("album") or "").strip():
        return True
    duration = m.get("duration") or 0
    return 0 < duration <= AD_MAX_SECS


def _today() -> str:
    return date.today().isoformat()


class Stats(QObject):
    changed = Signal()
    note = Signal(dict)             # a song memory for the island

    def __init__(self, state, focus, parent=None):
        super().__init__(parent)
        self.state = state
        self.focus = focus
        self.days: dict[str, dict] = {}
        self.firsts: dict[str, str] = {}    # song key -> ISO date first played
        self._load()
        self._last_memory = 0.0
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
            data = json.loads(STATS_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        self.days = data.get("days", {})
        self.firsts = data.get("firsts", {})
        for d in sorted(self.days):          # older files: learn first plays from the days
            for k, song in self.days[d].get("songs", {}).items():
                if song.get("plays") and k not in self.firsts:
                    self.firsts[k] = d

    def save(self, force: bool = False):
        if not self._dirty and not force:
            return
        cutoff = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
        self.days = {d: v for d, v in self.days.items() if d >= cutoff}
        tmp = STATS_PATH.with_suffix(".tmp")
        if len(self.firsts) > KEEP_FIRSTS:
            keep = sorted(self.firsts.items(), key=lambda kv: kv[1])[-KEEP_FIRSTS:]
            self.firsts = dict(keep)
        tmp.write_text(json.dumps({"days": self.days, "firsts": self.firsts}, ensure_ascii=False),
                       encoding="utf-8")
        tmp.replace(STATS_PATH)
        self._dirty = False
        self._last_save = time.monotonic()

    def _day(self, d: str | None = None) -> dict:
        day = self.days.setdefault(d or _today(), {})
        day.setdefault("songs", {})
        day.setdefault("focus_secs", 0)
        day.setdefault("focus_sessions", 0)
        day.setdefault("tasks_done", 0)
        day.setdefault("games", {})
        return day

    # ---- sampling ---- #
    def _tick(self):
        m = self.state.media
        changed = False
        if m.get("active") and m.get("playing") and m.get("title") and not m.get("unknown")                 and not is_ad(m):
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
                self._memory(f"{key[0]}␟{key[1]}", key[0])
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

    # ---- song memories ---- #
    def plays_this_week(self, key: str) -> int:
        return sum(self.days.get(d, {}).get("songs", {}).get(key, {}).get("plays", 0)
                   for d in self._last_days(7))

    def memory_text(self, key: str) -> str | None:
        """Something worth saying about this play, or None. Call after counting it."""
        today = _today()
        first = self.firsts.setdefault(key, today)
        week = self.plays_this_week(key)
        age = (date.today() - date.fromisoformat(first)).days
        if week in (3, 5, 10) or (week > 10 and week % 5 == 0):
            return f"Your {_ordinal(week)} play this week"
        if age >= 7 and week == 1:
            return f"You first played this on {_short_date(first)}"     # back after a while
        if age >= 30 and random.random() < 0.3:
            return f"You first played this on {_short_date(first)}"
        return None

    def _memory(self, key: str, title: str):
        text = self.memory_text(key)
        if not text or not self.state.config.get("song_memories", True):
            return
        if time.monotonic() - self._last_memory < MEMORY_GAP:
            return
        self._last_memory = time.monotonic()
        self.note.emit({"kind": "memory", "text": text, "sub": title, "icon": T.ICON_MUSIC,
                        "color": QColor(self.state.colors[0]).lighter(130), "seconds": 5.0})

    # ---- water ---- #
    def water_today(self) -> int:
        """Millilitres logged today."""
        return int(self.days.get(_today(), {}).get("water_ml", 0))

    def add_water(self, ml: int) -> int:
        day = self._day()
        day["water_ml"] = day.get("water_ml", 0) + int(ml)
        day.setdefault("water_log", []).append([datetime.now().strftime("%H:%M"), int(ml)])
        self._water_saved()
        return day["water_ml"]

    def undo_water(self) -> int:
        """Take back today's last drink (a mis-click). Returns today's new total."""
        day = self.days.get(_today())
        if day and day.get("water_log"):
            _t, ml = day["water_log"].pop()
            day["water_ml"] = max(0, day.get("water_ml", 0) - ml)
            self._water_saved()
        return self.water_today()

    def _water_saved(self):
        self._dirty = True
        self.save(force=True)
        self.changed.emit()

    def water_summary(self, goal_ml: int) -> dict:
        days = self._last_days(7)[::-1]                  # oldest first, today last
        per_day = [(d, int(self.days.get(d, {}).get("water_ml", 0))) for d in days]
        streak = 0                         # days in a row at the goal (today counts once it's met)
        for d, ml in reversed(per_day):
            if ml >= goal_ml:
                streak += 1
            elif d != _today():
                break
        today = self.days.get(_today(), {})
        return {"today": int(today.get("water_ml", 0)), "log": list(today.get("water_log", [])),
                "per_day": per_day, "streak": streak,
                "met": sum(1 for _d, ml in per_day if ml >= goal_ml)}

    # ---- games ---- #
    def add_game_time(self, name: str, secs: float):
        games = self._day()["games"]
        games[name] = games.get(name, 0) + secs
        self._dirty = True

    def game_session(self, name: str, secs: float):
        s = self._day().setdefault("game_sessions", {}).setdefault(name, {"n": 0, "longest": 0})
        s["n"] += 1
        s["longest"] = max(s["longest"], secs)
        self._dirty = True
        self.save(force=True)
        self.changed.emit()

    def games_summary(self) -> dict:
        """Everything the Games tab shows. Totals cover the days kept (KEEP_DAYS)."""
        week = set(self._last_days(7))
        today = _today()
        games: dict[str, dict] = {}
        week_sessions = 0
        longest = (0.0, None)
        for d in sorted(self.days):
            day = self.days[d]
            for name, secs in day.get("games", {}).items():
                g = games.setdefault(name, {"name": name, "week": 0.0, "total": 0.0, "today": 0.0,
                                            "sessions": 0, "longest": 0.0, "last": d})
                g["total"] += secs
                g["last"] = d
                if d in week:
                    g["week"] += secs
                if d == today:
                    g["today"] += secs
            for name, s in day.get("game_sessions", {}).items():
                g = games.get(name)
                if g is None:
                    continue
                g["sessions"] += s.get("n", 0)
                g["longest"] = max(g["longest"], s.get("longest", 0))
                if d in week:
                    week_sessions += s.get("n", 0)
                    if s.get("longest", 0) > longest[0]:
                        longest = (s["longest"], name)
        days7 = self._last_days(7)
        return {
            "today": sum(g["today"] for g in games.values()),
            "week": sum(g["week"] for g in games.values()),
            "total": sum(g["total"] for g in games.values()),
            "week_sessions": week_sessions,
            "longest": longest,                       # (seconds, game) this week
            "per_day": [(d, sum(self.days.get(d, {}).get("games", {}).values()))
                        for d in reversed(days7)],    # oldest -> today
            "top": sorted(games.values(), key=lambda g: (g["week"], g["total"]), reverse=True),
            "keep_days": KEEP_DAYS,
        }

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
        games: dict[str, float] = {}
        for d in week:
            for name, secs in self.days.get(d, {}).get("games", {}).items():
                games[name] = games.get(name, 0) + secs
        top_game = max(games.items(), key=lambda g: g[1])[0] if games else None
        return {
            "top_songs": top_songs,
            "top_artists": [{"artist": a, "minutes": round(secs / 60)} for a, secs in top_artists],
            "listen_minutes": round(sum(s["secs"] for s in songs.values()) / 60),
            "focus_today": round(today.get("focus_secs", 0) / 60),
            "sessions_today": today.get("focus_sessions", 0),
            "focus_week": focus_week,                      # oldest → today, seconds
            "streak": self.streak(),
            "tasks_week": sum(self.days.get(d, {}).get("tasks_done", 0) for d in week),
            "games_week": sum(games.values()),             # seconds
            "top_game": top_game,
        }

    def today(self) -> dict:
        """Today so far, for the island's Home tab."""
        d = self.days.get(_today(), {})
        return {"focus_min": d.get("focus_secs", 0) / 60,
                "listen_min": sum(s["secs"] for s in d.get("songs", {}).values()) / 60,
                "streak": self.streak()}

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
