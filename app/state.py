"""Shared app state: the island and the visualizer both listen to this."""
from __future__ import annotations

import time

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QImage

from .theme import palette_from_image

# Where the "now playing" info can come from, and how each is labelled.
SOURCE_LABELS = {
    "system": "",                 # Windows media controls (Spotify, browser, …)
    "discord": "via {app}",       # your helper bot reading Cloudy's messages
    "recognized": "Recognized from Discord audio",
}


class AppState(QObject):
    media_changed = Signal()
    weather_changed = Signal()
    system_changed = Signal()
    palette_changed = Signal()
    tasks_changed = Signal()
    task_completed = Signal(bool)       # an assignment was checked (True) or unchecked

    def __init__(self, config, tasks):
        super().__init__()
        self.config = config
        self.tasks = tasks
        self.sources: dict[str, dict] = {}
        self.received: dict[str, float] = {}
        self.media: dict = {"active": False}
        self.media_received = time.monotonic()
        self.art: QImage | None = None
        self._art_key = None
        self.weather: dict = {"ok": False}
        self.system: dict = {}
        self.colors = palette_from_image(None)

    # ---- media ---- #
    def set_media(self, data: dict, source: str = "system") -> None:
        data = dict(data)
        data["source"] = source
        self.sources[source] = data
        self.received[source] = time.monotonic()
        self._choose()

    def _pick(self) -> str | None:
        s = self.sources
        def active(name):
            return s.get(name, {}).get("active")
        if active("system") and s["system"].get("playing"):
            return "system"
        if active("discord"):
            return "discord"
        if active("recognized"):
            return "recognized"
        if active("system"):
            return "system"
        return None

    def wants_recognition(self) -> bool:
        """Only identify songs when nothing better knows what is playing."""
        s = self.sources
        if s.get("system", {}).get("active") and s["system"].get("playing"):
            return False
        return not s.get("discord", {}).get("active")

    def _choose(self) -> None:
        name = self._pick()
        data = self.sources[name] if name else {"active": False}
        art = data.get("art") if name else None
        key = (name, data.get("title"), data.get("artist"), len(art) if art else 0)
        if key != self._art_key:
            self._art_key = key
            img = QImage.fromData(art) if art else None
            new_art = img if img is not None and not img.isNull() else None
            self.art = new_art
            if new_art is None and self.wallpaper_colors is not None:
                self.colors = self.wallpaper_colors      # nothing playing: match the wallpaper
            else:
                self.colors = palette_from_image(new_art)
            self.palette_changed.emit()
        self.media = data
        self.media_received = self.received.get(name, time.monotonic()) if name else time.monotonic()
        self.media_changed.emit()

    wallpaper_colors = None      # palette from your wallpaper (used when no album art)
    wallpaper_bg = None          # dark wallpaper-coloured background for the island

    def island_bg(self) -> QColor:
        from .theme import ISLAND_BG
        return QColor(self.wallpaper_bg or ISLAND_BG)

    def set_wallpaper(self, img, colors: bool = True, tint: bool = True):
        from .theme import dark_tint
        pal = palette_from_image(img) if img is not None else None
        self.wallpaper_colors = pal if colors else None
        self.wallpaper_bg = dark_tint(pal[0]) if (tint and pal) else None
        self._art_key = None                          # re-pick colours now
        self._choose()

    def source_label(self) -> str:
        m = self.media
        fmt = SOURCE_LABELS.get(m.get("source", "system"), "")
        label = fmt.format(app=m.get("app") or "Discord")
        if m.get("requester"):
            by = f"queued by {m['requester']}"
            label = f"{label} · {by}" if label else by
        return label

    # ---- lyrics (filled in by LyricsService) ---- #
    lyrics_changed = Signal()
    lyrics = None            # [(seconds, line)] for the current song, or None
    lyrics_plain = None      # [line] when only unsynced lyrics exist
    lyrics_key = None
    lyrics_status = "none"   # "none" | "loading" | "ok" | "missing"
    lyrics_offset = 0.0      # set by tapping a line on songs that can't seek
    lyrics_extra_changed = Signal()
    lyrics_extra: dict = {}  # Japanese songs: {line: [romaji, english]}

    def set_lyrics(self, key, result):
        self.lyrics_key = key
        self.lyrics = (result or {}).get("synced")
        self.lyrics_plain = (result or {}).get("plain")
        self.lyrics_offset = 0.0
        self.lyrics_extra = {}
        if key is None:
            self.lyrics_status = "none"
        elif result is False:
            self.lyrics_status = "loading"
        else:
            self.lyrics_status = "ok" if (self.lyrics or self.lyrics_plain) else "missing"
        self.lyrics_changed.emit()

    def set_lyrics_extra(self, key, data):
        if key == self.lyrics_key:
            self.lyrics_extra = data or {}
            self.lyrics_extra_changed.emit()

    def lyric_pos(self) -> float:
        """Playback position used for lyrics (small lead so lines don't feel late)."""
        return self.media_position() + 0.3 + self.lyrics_offset

    def lyric_index(self) -> int:
        """Index of the line being sung, or -1 before the first line."""
        lines = self.lyrics
        if not lines:
            return -1
        pos, lo, hi = self.lyric_pos(), 0, len(lines)
        while lo < hi:
            mid = (lo + hi) // 2
            if lines[mid][0] <= pos:
                lo = mid + 1
            else:
                hi = mid
        return lo - 1

    def nudge_position(self, seconds: float):
        """Show a seek right away, before the player reports it."""
        self.media = dict(self.media, position=seconds)
        self.media_received = time.monotonic()
        src = self.media.get("source")
        if src in self.sources:
            self.sources[src] = dict(self.sources[src], position=seconds)
            self.received[src] = self.media_received
        self.media_changed.emit()

    def lyric_now(self) -> tuple[str, str] | None:
        """(current line, next line) at the playback position, or None."""
        lines = self.lyrics
        if not lines or not self.media.get("active"):
            return None
        pos = self.lyric_pos()
        cur, nxt = "", ""
        for i, (t, text) in enumerate(lines):
            if t <= pos:
                cur = text
                nxt = lines[i + 1][1] if i + 1 < len(lines) else ""
            else:
                if not cur:
                    nxt = text
                break
        return cur, nxt

    def media_position(self) -> float:
        m = self.media
        pos = m.get("position", 0.0)
        if m.get("playing"):
            pos += time.monotonic() - self.media_received
        dur = m.get("duration", 0.0)
        return min(pos, dur) if dur > 0 else pos

    # ---- weather / system ---- #
    def set_weather(self, data: dict) -> None:
        # Keep showing the last good reading if a refresh fails.
        if data.get("ok") or not self.weather.get("ok"):
            self.weather = data
            self.weather_changed.emit()

    def set_system(self, data: dict) -> None:
        self.system = data
        self.system_changed.emit()
