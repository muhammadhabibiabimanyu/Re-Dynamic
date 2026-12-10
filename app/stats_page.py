"""Stats tab of the island: your week in music, focus and assignments."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter
from PySide6.QtWidgets import QWidget

from . import theme as T
from .games import format_played

FOCUS_COL = QColor("#5AD7A0")
CARD = QColor(255, 255, 255, 14)


def _elide(text: str, font: QFont, width: float) -> str:
    return QFontMetricsF(font).elidedText(text, Qt.TextElideMode.ElideRight, max(0.0, width))


class StatsPage(QWidget):
    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.stats = None
        self._sum = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        state.palette_changed.connect(self.update)

    def set_stats(self, stats):
        self.stats = stats
        stats.changed.connect(lambda: self.isVisible() and self.refresh())

    def refresh(self):
        self._sum = self.stats.summary() if self.stats is not None else None
        self.update()

    def showEvent(self, e):
        self.refresh()
        self.timer.start(30_000)

    def hideEvent(self, e):
        self.timer.stop()

    # ---- painting ---- #
    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._sum is None and self.stats is not None:
            self._sum = self.stats.summary()
        s = self._sum or {"top_songs": [], "top_artists": [], "listen_minutes": 0, "focus_today": 0,
                          "sessions_today": 0, "focus_week": [0] * 7, "streak": 0, "tasks_week": 0,
                          "games_week": 0, "top_game": None}
        w, h = self.width(), self.height()
        gap = 12
        tile_h = 84
        tw = (w - 3 * gap) / 4
        self._tile_focus(p, QRectF(0, 0, tw, tile_h), s)
        self._tile(p, QRectF(tw + gap, 0, tw, tile_h), "Focus streak",
                   f"{s['streak']}", "day" if s["streak"] == 1 else "days",
                   "10+ min of focus a day", icon="🔥" if s["streak"] else "")
        n = s["tasks_week"]
        self._tile(p, QRectF(2 * (tw + gap), 0, tw, tile_h), "Done this week",
                   f"{n}", "task" if n == 1 else "tasks", "Assignments checked off")
        g = s["games_week"]
        self._tile(p, QRectF(3 * (tw + gap), 0, tw, tile_h), "Games this week",
                   format_played(g) if g >= 60 else "0", "" if g >= 60 else "min",
                   f"Mostly {s['top_game']}" if s["top_game"] else "Steam games you play")
        top = tile_h + gap
        lw = w * 0.58
        self._songs(p, QRectF(0, top, lw, h - top), s)
        self._artists(p, QRectF(lw + gap, top, w - lw - gap, h - top), s)

    def _card(self, p: QPainter, r: QRectF):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(CARD)
        p.drawRoundedRect(r, 16, 16)

    def _label(self, p: QPainter, r: QRectF, text: str):
        p.setPen(QColor(255, 255, 255, 140))
        p.setFont(T.ui_font(8.5, QFont.Weight.DemiBold))
        p.drawText(QRectF(r.left() + 14, r.top() + 10, r.width() - 28, 16),
                   Qt.AlignmentFlag.AlignVCenter, text)

    def _big(self, p: QPainter, x: float, y: float, value: str, unit: str) -> float:
        f = T.ui_font(20, QFont.Weight.Bold, display=True)
        p.setPen(T.TEXT)
        p.setFont(f)
        vw = QFontMetricsF(f).horizontalAdvance(value)
        p.drawText(QRectF(x, y, vw + 2, 30), Qt.AlignmentFlag.AlignVCenter, value)
        p.setPen(QColor(255, 255, 255, 170))
        p.setFont(T.ui_font(9.5, QFont.Weight.DemiBold))
        p.drawText(QRectF(x + vw + 5, y + 3, 120, 30), Qt.AlignmentFlag.AlignVCenter, unit)
        return vw

    def _tile(self, p, r, label, value, unit, sub, icon=""):
        self._card(p, r)
        self._label(p, r, label)
        x = r.left() + 14
        if icon:
            p.setFont(T.emoji_font(15))
            p.setPen(T.TEXT)
            p.drawText(QRectF(x, r.top() + 28, 24, 30), Qt.AlignmentFlag.AlignVCenter, icon)
            x += 24
        self._big(p, x, r.top() + 28, value, unit)
        p.setPen(QColor(255, 255, 255, 105))
        p.setFont(T.ui_font(8))
        p.drawText(QRectF(r.left() + 14, r.bottom() - 24, r.width() - 28, 16),
                   Qt.AlignmentFlag.AlignVCenter, _elide(sub, T.ui_font(8), r.width() - 28))

    def _tile_focus(self, p, r, s):
        self._card(p, r)
        self._label(p, r, "Focus today")
        self._big(p, r.left() + 14, r.top() + 28, f"{s['focus_today']}", "min")
        n = s["sessions_today"]
        p.setPen(QColor(255, 255, 255, 105))
        p.setFont(T.ui_font(8))
        p.drawText(QRectF(r.left() + 14, r.bottom() - 24, r.width() - 74, 16),
                   Qt.AlignmentFlag.AlignVCenter, f"{n} session{'s' if n != 1 else ''}")
        # last 7 days of focus as tiny bars (today on the right)
        week = s["focus_week"]
        peak = max(max(week), 1)
        bw, bg = 5, 2.5
        x0 = r.right() - 12 - 7 * bw - 6 * bg
        base = r.bottom() - 12
        p.setPen(Qt.PenStyle.NoPen)
        for i, secs in enumerate(week):
            hh = max(2.5, 24 * secs / peak)
            col = QColor(FOCUS_COL)
            col.setAlphaF(1.0 if i == 6 else 0.45)
            p.setBrush(col)
            p.drawRoundedRect(QRectF(x0 + i * (bw + bg), base - hh, bw, hh), 2, 2)

    def _songs(self, p, r, s):
        self._card(p, r)
        self._label(p, r, "Top songs · last 7 days")
        songs = s["top_songs"]
        if not songs:
            self._empty(p, r, "Play some music: your most-played songs show up here")
            return
        y = r.top() + 34
        row_h = min(34.0, (r.height() - 40) / max(5, len(songs)))
        f1, f2, f3 = T.ui_font(9.5, QFont.Weight.DemiBold), T.ui_font(8.5), T.ui_font(8.5, QFont.Weight.DemiBold)
        accent = self.state.colors[0].lighter(140)
        for i, song in enumerate(songs):
            ry = y + i * row_h
            p.setPen(accent if i == 0 else QColor(255, 255, 255, 120))
            p.setFont(T.ui_font(10, QFont.Weight.Bold))
            p.drawText(QRectF(r.left() + 14, ry, 18, row_h), Qt.AlignmentFlag.AlignVCenter, str(i + 1))
            plays = f"{song['plays']}×"
            pw = QFontMetricsF(f3).horizontalAdvance(plays)
            p.setFont(f3)
            p.setPen(QColor(255, 255, 255, 150))
            p.drawText(QRectF(r.right() - 14 - pw, ry, pw, row_h), Qt.AlignmentFlag.AlignVCenter, plays)
            x = r.left() + 36
            avail = r.right() - 14 - pw - 10 - x
            title = _elide(song["title"], f1, avail)
            p.setFont(f1)
            p.setPen(T.TEXT)
            p.drawText(QRectF(x, ry, avail, row_h), Qt.AlignmentFlag.AlignVCenter, title)
            tw = QFontMetricsF(f1).horizontalAdvance(title) + 6
            if song["artist"] and avail - tw > 30:
                p.setFont(f2)
                p.setPen(QColor(255, 255, 255, 120))
                p.drawText(QRectF(x + tw, ry, avail - tw, row_h), Qt.AlignmentFlag.AlignVCenter,
                           _elide(song["artist"], f2, avail - tw))

    def _artists(self, p, r, s):
        self._card(p, r)
        self._label(p, r, f"Top artists · {s['listen_minutes']} min listened")
        artists = s["top_artists"]
        if not artists:
            self._empty(p, r, "Your favorite artists of the week")
            return
        peak = max(a["minutes"] for a in artists) or 1
        y = r.top() + 36
        row_h = min(46.0, (r.height() - 44) / max(4, len(artists)))
        f1 = T.ui_font(9.5, QFont.Weight.DemiBold)
        bar_w = r.width() - 28
        c1 = QColor(self.state.colors[0])
        for i, a in enumerate(artists):
            ry = y + i * row_h
            mins = f"{a['minutes']} min"
            f2 = T.ui_font(8)
            mw = QFontMetricsF(f2).horizontalAdvance(mins)
            p.setFont(f1)
            p.setPen(T.TEXT)
            p.drawText(QRectF(r.left() + 14, ry, bar_w - mw - 8, 18), Qt.AlignmentFlag.AlignVCenter,
                       _elide(a["artist"], f1, bar_w - mw - 8))
            p.setFont(f2)
            p.setPen(QColor(255, 255, 255, 130))
            p.drawText(QRectF(r.right() - 14 - mw, ry, mw, 18), Qt.AlignmentFlag.AlignVCenter, mins)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 22))
            track = QRectF(r.left() + 14, ry + 21, bar_w, 4)
            p.drawRoundedRect(track, 2, 2)
            col = QColor(c1)
            col.setAlphaF(1.0 if i == 0 else 0.6)
            p.setBrush(col)
            p.drawRoundedRect(QRectF(track.left(), track.top(),
                                     max(4.0, bar_w * a["minutes"] / peak), 4), 2, 2)

    def _empty(self, p, r, text):
        p.setPen(QColor(255, 255, 255, 110))
        p.setFont(T.ui_font(8.5))
        p.drawText(QRectF(r.left() + 14, r.top() + 30, r.width() - 28, r.height() - 40),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop) | int(Qt.TextFlag.TextWordWrap),
                   text)
