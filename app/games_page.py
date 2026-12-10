"""Games tab of the island: what you're playing, time played today and this
week, a 7-day chart and your top games (Steam games, from GameTracker)."""
from __future__ import annotations

import time
from datetime import date

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter

from . import theme as T
from .games import format_played
from .stats_page import StatsPage, _elide

CYAN, PURPLE, GREEN = QColor("#5CE1E6"), QColor("#C77DFF"), QColor("#5AD7A0")
DIM = QColor(255, 255, 255, 120)


def _played(secs: float) -> tuple[str, str]:
    """('2h 10m', '') or ('0', 'min') for a tile's big value and unit."""
    return (format_played(secs), "") if secs >= 60 else ("0", "min")


def _ago(iso: str) -> str:
    days = (date.today() - date.fromisoformat(iso)).days
    if days <= 0:
        return "today"
    if days == 1:
        return "yesterday"
    if days < 7:
        return date.fromisoformat(iso).strftime("%A")
    return date.fromisoformat(iso).strftime("%d %b").lstrip("0")


class GamesPage(StatsPage):
    def __init__(self, state, parent=None):
        super().__init__(state, parent)
        self.games = None

    def set_games(self, tracker):
        self.games = tracker
        tracker.started.connect(lambda _n: self.isVisible() and self.refresh())

    def refresh(self):
        self._sum = self.stats.games_summary() if self.stats is not None else None
        self.update()

    def showEvent(self, e):
        self.refresh()
        self.timer.start(5_000)      # live session time while a game runs

    def _now_playing(self) -> tuple[str, float] | None:
        if self.games is None:
            return None
        name = self.games.playing()
        if not name:
            return None
        s = self.games.sessions.get(name) or {}
        return name, time.monotonic() - s.get("start", time.monotonic())

    # ---- painting ---- #
    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._sum is None and self.stats is not None:
            self._sum = self.stats.games_summary()
        s = self._sum or {"today": 0, "week": 0, "total": 0, "week_sessions": 0, "longest": (0, None),
                          "per_day": [], "top": [], "keep_days": 60}
        w, h = self.width(), self.height()
        gap = 12
        tile_h = 84
        tw = (w - 3 * gap) / 4

        now = self._now_playing()
        if now:
            name, secs = now
            self._tile(p, QRectF(0, 0, tw, tile_h), "Playing now", *_played(secs), name)
            self._live_dot(p, QRectF(0, 0, tw, tile_h))
        else:
            n = sum(1 for g in s["top"] if g["today"] > 0)
            self._tile(p, QRectF(0, 0, tw, tile_h), "Today", *_played(s["today"]),
                       f"{n} game{'s' if n != 1 else ''}" if n else "Nothing played yet")
        self._tile(p, QRectF(tw + gap, 0, tw, tile_h), "This week", *_played(s["week"]),
                   f"Mostly {s['top'][0]['name']}" if s["top"] and s["top"][0]["week"] else
                   "Last 7 days")
        n = s["week_sessions"]
        self._tile(p, QRectF(2 * (tw + gap), 0, tw, tile_h), "Sessions", f"{n}",
                   "session" if n == 1 else "sessions", "This week")
        secs, game = s["longest"]
        self._tile(p, QRectF(3 * (tw + gap), 0, tw, tile_h), "Longest session",
                   *(_played(secs) if game else ("--", "")), game or "This week")

        top = tile_h + gap
        lw = w * 0.42
        self._chart(p, QRectF(0, top, lw, h - top), s)
        self._top_games(p, QRectF(lw + gap, top, w - lw - gap, h - top), s)

    def _live_dot(self, p: QPainter, r: QRectF):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(GREEN)
        p.drawEllipse(QRectF(r.right() - 20, r.top() + 14, 8, 8))

    def _chart(self, p: QPainter, r: QRectF, s: dict):
        self._card(p, r)
        self._label(p, r, "Last 7 days")
        days = s["per_day"]
        if not days or not any(v for _d, v in days):
            self._empty(p, r, "Play a Steam game: your daily play time shows up here")
            return
        peak = max(v for _d, v in days) or 1
        inner = QRectF(r.left() + 14, r.top() + 54, r.width() - 28, r.height() - 54 - 30)
        slot = inner.width() / 7
        bw = min(18.0, slot * 0.55)
        f_day, f_val = T.ui_font(8), T.ui_font(7.5, QFont.Weight.DemiBold)
        for i, (d, secs) in enumerate(days):
            cx = inner.left() + slot * (i + 0.5)
            hh = max(3.0, inner.height() * secs / peak) if secs else 3.0
            col = QColor(PURPLE if i == 6 else CYAN)
            col.setAlphaF(1.0 if secs else 0.25)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            p.drawRoundedRect(QRectF(cx - bw / 2, inner.bottom() - hh, bw, hh), 4, 4)
            if secs >= 60 and (secs == peak or i == 6):
                p.setFont(f_val)
                p.setPen(T.TEXT)
                p.drawText(QRectF(cx - slot / 2 - 8, inner.bottom() - hh - 16, slot + 16, 14),
                           Qt.AlignmentFlag.AlignCenter, format_played(secs))
            p.setFont(f_day)
            p.setPen(T.TEXT if i == 6 else DIM)
            label = "Today" if i == 6 else date.fromisoformat(d).strftime("%a")
            p.drawText(QRectF(cx - slot / 2 - 6, inner.bottom() + 6, slot + 12, 16),
                       Qt.AlignmentFlag.AlignCenter, label)

    def _top_games(self, p: QPainter, r: QRectF, s: dict):
        self._card(p, r)
        self._label(p, r, f"Top games · {format_played(s['total'])} in {s['keep_days']} days"
                    if s["total"] >= 60 else "Top games")
        games = s["top"]
        if not games:
            self._empty(p, r, "The Steam games you play, with time, sessions and your longest run")
            return
        row_h = 46.0
        rows = max(1, int((r.height() - 40) // row_h))
        peak = max(max(g["week"] for g in games), 1)
        f1, f2, f3 = (T.ui_font(9.5, QFont.Weight.DemiBold), T.ui_font(8),
                      T.ui_font(8.5, QFont.Weight.DemiBold))
        x = r.left() + 14
        bar_w = r.width() - 28
        for i, g in enumerate(games[:rows]):
            y = r.top() + 36 + i * row_h
            this_week = g["week"] >= 60
            amount = format_played(g["week"] if this_week else g["total"])
            aw = QFontMetricsF(f3).horizontalAdvance(amount)
            p.setFont(f3)
            p.setPen(CYAN if i == 0 and this_week else QColor(255, 255, 255, 170))
            p.drawText(QRectF(r.right() - 14 - aw, y, aw, 18), Qt.AlignmentFlag.AlignVCenter, amount)
            p.setFont(f1)
            p.setPen(T.TEXT)
            p.drawText(QRectF(x, y, bar_w - aw - 10, 18), Qt.AlignmentFlag.AlignVCenter,
                       _elide(g["name"], f1, bar_w - aw - 10))
            # this week's share as a thin bar
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 22))
            p.drawRoundedRect(QRectF(x, y + 21, bar_w, 4), 2, 2)
            if this_week:
                col = QColor(CYAN if i == 0 else PURPLE)
                p.setBrush(col)
                p.drawRoundedRect(QRectF(x, y + 21, max(4.0, bar_w * g["week"] / peak), 4), 2, 2)
            n = g["sessions"]
            bits = []
            if n:
                bits.append(f"{n} session{'s' if n != 1 else ''}")
            if g["longest"] >= 60:
                bits.append(f"best {format_played(g['longest'])}")
            bits.append(f"played {_ago(g['last'])}")
            p.setFont(f2)
            p.setPen(DIM)
            p.drawText(QRectF(x, y + 27, bar_w, 15), Qt.AlignmentFlag.AlignVCenter,
                       _elide("  ·  ".join(bits), f2, bar_w))
