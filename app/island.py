"""The Dynamic Island: a pill at the top centre that expands on hover."""
from __future__ import annotations

import math
import time
from datetime import datetime, timedelta

from PySide6.QtCore import (QDateTime, QEasingCurve, QPointF, QRectF, QSize, QSizeF, Qt, QTime,
                            QTimer, QVariantAnimation, Signal)
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractButton, QAbstractSpinBox, QApplication,
                               QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QLineEdit,
                               QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout,
                               QWidget)

import sys

from . import theme as T
from .due_picker import DueChip
from . import glass
from .eyes import Eyes
from .store import parse_due, reached_stages

TOP_GAP = 8          # distance from the top of the screen
MARGIN = 24          # room around the pill for the bounce animation
COMPACT_H = 32
PILL_H = 24          # "pill" shape: level with the top bar's chips (centred 16 px down)
PILL_GAP = 4
MOVING_TINT = 0.92   # frosted island while it opens or closes (no blur under it then)
PILL_PAD_L = 6       # music pill: art inset
PILL_PAD_R = 12
PILL_ART = 20
PILL_SEP = 7         # gap between title and artist
PILL_TEXT_MAX = 210  # longest title+artist before eliding
PILL_MIN_W = 170
PILL_MIN_W_IDLE = 150
EQ_BARS = 4
NOTE_BAR_W = 64     # volume bar in notifications
FOCUS_COL = QColor("#5AD7A0")
BREAK_COL = QColor("#5AB0FF")
ICON_TIMER = "\uE916"
ICON_STOP = "\uE71A"
EQ_W = 17
FACE_W = 74          # idle: short notch showing only the eyes
FACE_H_ATTACHED = 26
FACE_H_FLOAT = 24
# expanded size per tab: Home, Assignments, Lyrics (bigger)
EXPANDED_SIZE = {0: (648, 292), 1: (648, 348), 2: (780, 452), 3: (648, 352),   # + Stats
                 4: (648, 352), 5: (648, 400)}                                   # + Games, Water
ICON_GAMES = ""
ICON_WATER = "\uEB42"
ICON_STATS = ""
ICON_LYRICS = ""
PAD = 18
MIN_W = 132          # minimized bar width
MIN_H_ATTACHED = 7   # minimized bar height when glued to the top edge
MIN_H_FLOAT = 6
FLARE = 9            # notch flare where the island meets the screen edge
PEEK_SECONDS = 5     # show the compact pill this long when a new song starts


def fmt_time(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


def elide(text: str, font: QFont, width: float) -> str:
    return QFontMetricsF(font).elidedText(text, Qt.TextElideMode.ElideRight, width)


def due_status(item: dict) -> tuple[str, QColor]:
    if item.get("done"):
        return "Done", T.TEXT_FAINT
    due = parse_due(item.get("due", ""))
    if not due:
        return "", T.TEXT_DIM
    delta = due - datetime.now()
    if delta.total_seconds() < 0:
        return "Overdue", QColor("#FF5A5F")
    if delta < timedelta(hours=24):
        hours = max(1, math.ceil(delta.total_seconds() / 3600))
        if hours < 24:
            return f"in {hours}h", QColor("#FFB340")
        return "Tomorrow", QColor("#FFD60A")
    if delta < timedelta(days=2):
        return "Tomorrow", QColor("#FFD60A")
    return f"in {delta.days}d", T.TEXT_DIM


# --------------------------------------------------------------------------- #
# Small building blocks
# --------------------------------------------------------------------------- #
class IconButton(QAbstractButton):
    def __init__(self, glyph: str, size: int = 32, glyph_pt: float = 11, parent=None):
        super().__init__(parent)
        self.glyph = glyph
        self.glyph_pt = glyph_pt
        self.filled = False
        self.subtle = False        # faint circle even when not hovered
        self.color = None          # glyph colour (default: white)
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hover = False

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(Qt.PenStyle.NoPen)
        if self.filled:
            p.setBrush(QColor(255, 255, 255, 235 if not self.isDown() else 200))
            p.drawEllipse(r)
            p.setPen(QColor(10, 10, 12))
        else:
            if self._hover or self.isDown():
                p.setBrush(QColor(255, 255, 255, 38 if self.isDown() else 26))
                p.drawEllipse(r)
            elif self.subtle:
                p.setBrush(QColor(255, 255, 255, 14))
                p.drawEllipse(r)
            p.setPen(self.color or T.TEXT)
        p.setFont(T.icon_font(self.glyph_pt))
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.glyph)


class ElideLabel(QLabel):
    """A label that shrinks with the space it gets, cutting its text with '…'."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._full = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)
        self.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    def setText(self, text: str):
        self._full = text
        self._fit()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def _fit(self):
        super().setText(QFontMetricsF(self.font()).elidedText(
            self._full, Qt.TextElideMode.ElideRight, max(0, self.width())))


class TabButton(QAbstractButton):
    def __init__(self, glyph: str, text: str, parent=None):
        super().__init__(parent)
        self.glyph, self.label = glyph, text
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hover = False
        self.setFixedHeight(28)
        self._resize()

    def setLabel(self, text: str):
        self.label = text
        self._resize()
        self.update()

    def _resize(self):
        w = QFontMetricsF(T.ui_font(9, QFont.Weight.DemiBold)).horizontalAdvance(self.label)
        self.setFixedWidth(int(w + 40))

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        p.setPen(Qt.PenStyle.NoPen)
        if self.isChecked():
            p.setBrush(QColor(255, 255, 255, 30))
        elif self._hover:
            p.setBrush(QColor(255, 255, 255, 14))
        else:
            p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r, 14, 14)
        color = T.TEXT if self.isChecked() else T.TEXT_DIM
        p.setPen(color)
        p.setFont(T.icon_font(9.5))
        p.drawText(QRectF(11, 0, 16, r.height()), Qt.AlignmentFlag.AlignVCenter, self.glyph)
        p.setFont(T.ui_font(9, QFont.Weight.DemiBold))
        p.drawText(QRectF(29, 0, r.width() - 29, r.height()), Qt.AlignmentFlag.AlignVCenter, self.label)


class CheckCircle(QAbstractButton):
    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.setCheckable(True)
        self.setFixedSize(22, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(3, 3, 16, 16)
        if self.isChecked():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self.state.colors[0])
            p.drawEllipse(r)
            p.setPen(QColor(10, 10, 12))
            p.setFont(T.icon_font(7))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, T.ICON_CHECK)
        else:
            p.setPen(QPen(QColor(255, 255, 255, 120), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(r)


class Card(QWidget):
    """Rounded translucent card background."""

    def paint_card(self, p: QPainter):
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(T.CARD_BG)
        p.drawRoundedRect(QRectF(self.rect()), 18, 18)


# --------------------------------------------------------------------------- #
# Home page
# --------------------------------------------------------------------------- #
class MediaCard(Card):
    def __init__(self, state, media_service, parent=None):
        super().__init__(parent)
        self.state = state
        self._lyric_timer = QTimer(self)
        self._lyric_timer.timeout.connect(
            lambda: self.isVisible() and self.state.lyrics and self.update())
        self._lyric_timer.start(250)
        self.prev_btn = IconButton(T.ICON_PREV, 36, 11, self)
        self.play_btn = IconButton(T.ICON_PLAY, 44, 13, self)
        self.play_btn.filled = True
        self.next_btn = IconButton(T.ICON_NEXT, 36, 11, self)
        self.prev_btn.clicked.connect(media_service.previous)
        self.play_btn.clicked.connect(media_service.play_pause)
        self.next_btn.clicked.connect(media_service.next)
        # opens the Now Playing window (big lyrics); also by clicking the cover
        self.lyrics_btn = IconButton("\uE90B", 30, 11, self)
        self.lyrics_btn.subtle = True
        self.lyrics_btn.setToolTip("Lyrics (Win+Alt+L)")
        self.lyrics_btn.clicked.connect(self._open_now_playing)
        self.setMouseTracking(True)
        self._art_px = None
        self._art_src = None
        state.media_changed.connect(self._on_media)
        self._on_media()

    def _open_now_playing(self):
        win = self.window()
        if hasattr(win, "show_lyrics"):
            win.show_lyrics()

    def mousePressEvent(self, e):
        if (e.button() == Qt.MouseButton.LeftButton and self.state.media.get("active")
                and QRectF(16, 16, 68, 68).contains(e.position())):
            self._open_now_playing()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        over = self.state.media.get("active") and QRectF(16, 16, 68, 68).contains(e.position())
        self.setCursor(Qt.CursorShape.PointingHandCursor if over else Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(e)

    def _on_media(self):
        m = self.state.media
        active = m.get("active", False)
        # Discord / recognised songs can't be controlled from Windows
        controllable = active and m.get("source", "system") == "system"
        for b in (self.prev_btn, self.play_btn, self.next_btn):
            b.setVisible(controllable)
        self.lyrics_btn.setVisible(active)
        self.play_btn.glyph = T.ICON_PAUSE if m.get("playing") else T.ICON_PLAY
        if self.state.art is not self._art_src:
            self._art_src = self.state.art
            self._art_px = None
        self.update()

    def resizeEvent(self, e):
        w, h = self.width(), self.height()
        cy = h - 40
        self.play_btn.move(int(w / 2 - 22), int(cy - 22))
        self.prev_btn.move(int(w / 2 - 22 - 12 - 36), int(cy - 18))
        self.next_btn.move(int(w / 2 + 22 + 12), int(cy - 18))
        self.lyrics_btn.move(int(w - 30 - 10), 12)

    def paintEvent(self, e):
        p = QPainter(self)
        self.paint_card(p)
        m = self.state.media
        w = self.width()
        if not m.get("active"):
            p.setPen(T.TEXT_FAINT)
            p.setFont(T.icon_font(22))
            p.drawText(QRectF(0, 0, w, self.height() - 30), Qt.AlignmentFlag.AlignCenter, T.ICON_MUSIC)
            p.setFont(T.ui_font(9.5))
            p.setPen(T.TEXT_DIM)
            p.drawText(QRectF(0, self.height() / 2 + 12, w, 24), Qt.AlignmentFlag.AlignCenter,
                       "Nothing playing")
            return

        art_rect = QRectF(16, 16, 68, 68)
        if self.state.art is not None:
            if self._art_px is None:
                self._art_px = T.rounded_pixmap(self.state.art, 68, 12, self.devicePixelRatioF())
            p.drawPixmap(art_rect.topLeft(), self._art_px)
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 20))
            p.drawRoundedRect(art_rect, 12, 12)
            p.setPen(T.TEXT_DIM)
            p.setFont(T.icon_font(20))
            p.drawText(art_rect, Qt.AlignmentFlag.AlignCenter, T.ICON_MUSIC)

        tx = 98
        tw = w - tx - 14
        f_title = T.ui_font(11, QFont.Weight.DemiBold)
        title_w = tw - 30            # the lyrics button sits at the top right
        f_artist = T.ui_font(9.5)
        p.setPen(T.TEXT)
        p.setFont(f_title)
        p.drawText(QRectF(tx, 22, title_w, 24), Qt.AlignmentFlag.AlignVCenter,
                   elide(m.get("title") or "Unknown title", f_title, title_w))
        p.setPen(T.TEXT_DIM)
        p.setFont(f_artist)
        p.drawText(QRectF(tx, 46, tw, 20), Qt.AlignmentFlag.AlignVCenter,
                   elide(m.get("artist") or "", f_artist, tw))
        album = m.get("album") or ""
        lyric = self.state.lyric_now() if self.state.config.get("lyrics", True) else None
        if lyric is not None:
            # the line being sung now, tinted with the album colour
            cur, nxt = lyric
            f_lyric = T.ui_font(9.2, QFont.Weight.DemiBold)
            p.setFont(f_lyric)
            if cur:
                p.setPen(self.state.colors[0].lighter(150))
                p.drawText(QRectF(tx, 64, tw, 18), Qt.AlignmentFlag.AlignVCenter,
                           elide(cur, f_lyric, tw))
            else:
                p.setPen(T.TEXT_FAINT)
                p.drawText(QRectF(tx, 64, tw, 18), Qt.AlignmentFlag.AlignVCenter, "♪ ♪ ♪")
        elif album:
            p.setPen(T.TEXT_FAINT)
            p.drawText(QRectF(tx, 64, tw, 18), Qt.AlignmentFlag.AlignVCenter,
                       elide(album, f_artist, tw))

        label = self.state.source_label()
        if label:
            # pill under the controls area saying where the info came from
            f_src = T.ui_font(8, QFont.Weight.DemiBold)
            p.setFont(f_src)
            text = elide(label, f_src, w - 60)
            lw = QFontMetricsF(f_src).horizontalAdvance(text) + 22
            pill = QRectF((w - lw) / 2, self.height() - 52, lw, 24)
            p.setPen(Qt.PenStyle.NoPen)
            col = QColor(self.state.colors[0])
            col.setAlpha(40)
            p.setBrush(col)
            p.drawRoundedRect(pill, 12, 12)
            p.setPen(self.state.colors[0].lighter(130))
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)

        # progress
        dur = m.get("duration", 0.0)
        y = 102
        bar = QRectF(16, y, w - 32, 4)
        if dur > 0:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 36))
            p.drawRoundedRect(bar, 2, 2)
            pos = self.state.media_position()
            frac = max(0.0, min(1.0, pos / dur))
            p.setBrush(self.state.colors[0])
            p.drawRoundedRect(QRectF(bar.x(), y, max(4, bar.width() * frac), 4), 2, 2)
            p.setFont(T.ui_font(8))
            p.setPen(T.TEXT_FAINT)
            p.drawText(QRectF(16, y + 8, 60, 16), Qt.AlignmentFlag.AlignLeft, fmt_time(pos))
            p.drawText(QRectF(w - 76, y + 8, 60, 16), Qt.AlignmentFlag.AlignRight,
                       "-" + fmt_time(dur - pos))


class ClockWeatherCard(Card):
    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        state.weather_changed.connect(self.update)

    def paintEvent(self, e):
        p = QPainter(self)
        self.paint_card(p)
        now = datetime.now()
        h = self.height()
        half = self.width() * 0.5
        fmt = "%H:%M" if self.state.config.get("clock_24h", True) else "%I:%M"
        p.setPen(T.TEXT)
        p.setFont(T.ui_font(28, QFont.Weight.DemiBold, display=True))
        p.drawText(QRectF(18, 14, half, 50), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   now.strftime(fmt).lstrip("0") if fmt.startswith("%I") else now.strftime(fmt))
        p.setPen(T.TEXT_DIM)
        p.setFont(T.ui_font(9.5))
        p.drawText(QRectF(20, 66, half, 20), Qt.AlignmentFlag.AlignLeft, now.strftime("%A"))
        p.drawText(QRectF(20, 86, half, 20), Qt.AlignmentFlag.AlignLeft,
                   f"{now.day} {now.strftime('%B %Y')}")

        p.setPen(QPen(QColor(255, 255, 255, 22), 1))
        p.drawLine(QPointF(half, 18), QPointF(half, h - 18))

        wx = half + 16
        ww = self.width() - wx - 14
        wthr = self.state.weather
        if not wthr.get("ok"):
            p.setPen(T.TEXT_FAINT)
            p.setFont(T.ui_font(9))
            p.drawText(QRectF(wx, 0, ww, h), Qt.AlignmentFlag.AlignCenter, "Loading weather…")
            return
        p.setFont(T.emoji_font(20))
        p.setPen(T.TEXT)
        p.drawText(QRectF(wx, 14, 40, 40), Qt.AlignmentFlag.AlignCenter, wthr["icon"])
        p.setFont(T.ui_font(20, QFont.Weight.DemiBold, display=True))
        p.drawText(QRectF(wx + 44, 14, ww - 44, 40), Qt.AlignmentFlag.AlignVCenter,
                   f"{round(wthr['temp'])}°")
        f = T.ui_font(9)
        p.setFont(f)
        p.setPen(T.TEXT_DIM)
        p.drawText(QRectF(wx, 58, ww, 18), Qt.AlignmentFlag.AlignLeft,
                   elide(wthr["label"], f, ww))
        p.setPen(T.TEXT_FAINT)
        detail = f"H {round(wthr['high'])}°  L {round(wthr['low'])}°"
        if wthr.get("rain") is not None:
            detail += f"  ☂ {wthr['rain']}%"
        p.drawText(QRectF(wx, 76, ww, 18), Qt.AlignmentFlag.AlignLeft, elide(detail, f, ww))
        p.drawText(QRectF(wx, 94, ww, 18), Qt.AlignmentFlag.AlignLeft,
                   elide(wthr.get("place", ""), f, ww))


class StatsCard(Card):
    """Your day so far: focus minutes, music minutes and focus streak (CPU / RAM
    live in the sidebar now)."""
    FOCUS_SESSIONS_GOAL = 4          # a full ring = four focus sessions
    MUSIC_GOAL_MIN = 120
    STREAK_GOAL = 7

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.stats = None
        state.palette_changed.connect(self.update)

    def set_stats(self, stats):
        self.stats = stats
        stats.changed.connect(self.update)
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        self.paint_card(p)
        t = self.stats.today() if self.stats is not None else {}
        focus, music, streak = t.get("focus_min", 0), t.get("listen_min", 0), t.get("streak", 0)
        goal = self.FOCUS_SESSIONS_GOAL * int(self.state.config.get("focus_minutes", 25))
        items = [
            ("Focus", "min today", f"{focus:.0f}", focus / goal, QColor("#5AD7A0")),
            ("Music", "min today", f"{music:.0f}", music / self.MUSIC_GOAL_MIN, self.state.colors[0]),
            ("Streak", "day" if streak == 1 else "days", str(streak), streak / self.STREAK_GOAL,
             QColor("#FF9F5A")),
        ]
        col_w = self.width() / len(items)
        for i, (label, sub, value, frac, color) in enumerate(items):
            x0 = i * col_w + 14
            ring = QRectF(x0, (self.height() - 40) / 2, 40, 40)
            p.setPen(QPen(QColor(255, 255, 255, 30), 4))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(ring.adjusted(2, 2, -2, -2))
            if frac > 0:
                pen = QPen(color, 4)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                span = int(-360 * 16 * max(0.02, min(1.0, frac)))
                p.drawArc(ring.adjusted(2, 2, -2, -2), 90 * 16, span)
            p.setPen(T.TEXT)
            p.setFont(T.ui_font(8.5, QFont.Weight.DemiBold))
            p.drawText(ring, Qt.AlignmentFlag.AlignCenter, value)
            tw = col_w - 62
            p.setPen(T.TEXT_DIM)
            f = T.ui_font(8.5)
            p.setFont(f)
            p.drawText(QRectF(ring.right() + 8, ring.top() + 3, tw, 18),
                       Qt.AlignmentFlag.AlignVCenter, elide(label, f, tw))
            p.setPen(T.TEXT_FAINT)
            f = T.ui_font(7.5)
            p.setFont(f)
            p.drawText(QRectF(ring.right() + 8, ring.top() + 19, tw, 16),
                       Qt.AlignmentFlag.AlignVCenter, elide(sub, f, tw))


class HomePage(QWidget):
    def __init__(self, state, media_service, parent=None):
        super().__init__(parent)
        self.media = MediaCard(state, media_service, self)
        self.clock = ClockWeatherCard(state, self)
        self.stats = StatsCard(state, self)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(500)

    def _tick(self):
        if self.isVisible():
            self.media.update()
            self.clock.update()
            self.stats.update()

    def resizeEvent(self, e):
        w, h = self.width(), self.height()
        mw = 276
        gap = 12
        self.media.setGeometry(0, 0, mw, h)
        rw = w - mw - gap
        ch = int(h * 0.6)
        self.clock.setGeometry(mw + gap, 0, rw, ch)
        self.stats.setGeometry(mw + gap, ch + 10, rw, h - ch - 10)


# --------------------------------------------------------------------------- #
# Assignments page
# --------------------------------------------------------------------------- #
EDIT_QSS = """
QLineEdit {
    background: transparent; border: none; color: #F5F5F7;
    padding: 3px 6px; border-radius: 7px;
    selection-background-color: rgba(255,255,255,70);
}
QLineEdit:hover { background: rgba(255,255,255,12); }
QLineEdit:focus { background: rgba(255,255,255,22); }
QLineEdit#course { color: rgba(255,255,255,150); }
QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; border: none; }
QScrollBar:vertical { width: 6px; background: transparent; margin: 2px; }
QScrollBar::handle:vertical { background: rgba(255,255,255,50); border-radius: 3px; min-height: 24px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QLabel { color: rgba(255,255,255,150); }
"""

class TaskRow(QWidget):
    changed = Signal()

    def __init__(self, state, item: dict, parent=None):
        super().__init__(parent)
        self.state = state
        self.item = item
        self.setFixedHeight(38)
        self._hover = False
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 0, 4, 0)
        lay.setSpacing(6)

        self.check = CheckCircle(state, self)
        self.check.setChecked(item.get("done", False))
        self.check.toggled.connect(self._toggle)

        self.title = QLineEdit(item.get("title", ""), self)
        self.title.setFont(T.ui_font(10, QFont.Weight.Medium))
        self.title.editingFinished.connect(self._save_title)
        if item.get("done"):
            f = self.title.font()
            f.setStrikeOut(True)
            self.title.setFont(f)
            self.title.setStyleSheet("color: rgba(255,255,255,90);")

        self.course = QLineEdit(item.get("course", ""), self)
        self.course.setObjectName("course")
        self.course.setPlaceholderText("Course")
        self.course.setFont(T.ui_font(9))
        self.course.setFixedWidth(104)
        self.course.editingFinished.connect(
            lambda: state.tasks.update(item["id"], course=self.course.text().strip()))

        due = parse_due(item.get("due", ""))
        self.due = DueChip(QDateTime(due) if due else None, state, self)
        self.due.changed.connect(self._save_due)

        self.status = QLabel(self)
        self.status.setFixedWidth(62)
        self.status.setFont(T.ui_font(8.5, QFont.Weight.DemiBold))
        self.status.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._refresh_status()

        self.delete = IconButton(T.ICON_DELETE, 24, 7.5, self)
        self.delete.setToolTip("Delete")
        self.delete.clicked.connect(self._remove)
        self.delete.setVisible(False)
        self._del_spacer = QWidget(self)
        self._del_spacer.setFixedSize(24, 24)

        lay.addWidget(self.check)
        lay.addWidget(self.title, 1)
        lay.addWidget(self.course)
        lay.addWidget(self.due)
        lay.addWidget(self.status)
        lay.addWidget(self.delete)
        lay.addWidget(self._del_spacer)

    def _refresh_status(self):
        text, color = due_status(self.item)
        self.status.setText(text)
        self.status.setStyleSheet(f"color: {color.name(QColor.NameFormat.HexArgb)};")

    def _toggle(self, done):
        self.state.tasks.update(self.item["id"], done=done)
        self.item["done"] = done
        self.state.task_completed.emit(bool(done))
        win = self.window()
        if done and hasattr(win, "eyes_react"):
            win.eyes_react("wink")
        QTimer.singleShot(250, self.changed.emit)

    def _save_title(self):
        text = self.title.text().strip()
        if text:
            self.state.tasks.update(self.item["id"], title=text)
            self.item["title"] = text
            self.state.tasks_changed.emit()
        else:
            self.title.setText(self.item.get("title", ""))

    def _save_due(self, qdt):
        value = qdt.toPython().isoformat(timespec="minutes") if qdt is not None else ""
        if value == self.item.get("due", ""):
            return
        self.item["due"] = value
        # moving a deadline: no instant reminder for stages it has already passed
        reminded = reached_stages(qdt.toPython() if qdt is not None else None)
        self.item["reminded"] = reminded
        self.state.tasks.update(self.item["id"], due=value, reminded=reminded)
        self._refresh_status()
        self.state.tasks_changed.emit()
        QTimer.singleShot(200, self.changed.emit)   # re-sort the list by deadline

    def _remove(self):
        self.state.tasks.remove(self.item["id"])
        self.changed.emit()

    def enterEvent(self, e):
        self._hover = True
        self.delete.setVisible(True)
        self._del_spacer.setVisible(False)
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.delete.setVisible(False)
        self._del_spacer.setVisible(True)
        self.update()

    def paintEvent(self, e):
        if self._hover:
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 10))
            p.drawRoundedRect(QRectF(self.rect()), 10, 10)


class AddBar(Card):
    added = Signal()

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.setFixedHeight(44)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 6, 0)
        lay.setSpacing(6)
        self.title = QLineEdit(self)
        self.title.setPlaceholderText("Add an assignment…")
        self.title.setFont(T.ui_font(10))
        self.title.returnPressed.connect(self._add)
        self.course = QLineEdit(self)
        self.course.setObjectName("course")
        self.course.setPlaceholderText("Course")
        self.course.setFont(T.ui_font(9))
        self.course.setFixedWidth(104)
        self.course.returnPressed.connect(self._add)
        self.due = DueChip(self._default_due(), state, self)
        self.add_btn = IconButton(T.ICON_ADD, 32, 10, self)
        self.add_btn.filled = True
        self.add_btn.setToolTip("Add")
        self.add_btn.clicked.connect(self._add)
        lay.addWidget(self.title, 1)
        lay.addWidget(self.course)
        lay.addWidget(self.due)
        lay.addWidget(self.add_btn)

    @staticmethod
    def _default_due() -> QDateTime:
        d = QDateTime.currentDateTime().addDays(1)
        d.setTime(QTime(23, 59))
        return d

    def _add(self):
        title = self.title.text().strip()
        if not title:
            self.title.setFocus()
            return
        due = self.due.value()
        self.state.tasks.add(title, self.course.text(), due.toPython() if due is not None else None)
        self.title.clear()
        self.due.setValue(self._default_due())
        self.title.setFocus()
        self.added.emit()

    def paintEvent(self, e):
        p = QPainter(self)
        self.paint_card(p)


class TasksPage(QWidget):
    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.setStyleSheet(EDIT_QSS)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list = QWidget()
        self.list_lay = QVBoxLayout(self.list)
        self.list_lay.setContentsMargins(0, 0, 4, 0)
        self.list_lay.setSpacing(2)
        self.scroll.setWidget(self.list)

        self.empty = QLabel("No assignments yet. Add one below.", self)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setFont(T.ui_font(9.5))

        self.add_bar = AddBar(state, self)
        self.add_bar.added.connect(self.reload)

        lay.addWidget(self.scroll, 1)
        lay.addWidget(self.empty, 1)
        lay.addWidget(self.add_bar)
        self.reload()

        # keep the "in 3h" / "Overdue" labels fresh
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._refresh_labels)
        self.timer.start(60_000)

    def reload(self):
        while self.list_lay.count():
            w = self.list_lay.takeAt(0).widget()
            if w:
                w.deleteLater()
        items = self.state.tasks.sorted()
        for item in items:
            row = TaskRow(self.state, item, self.list)
            row.changed.connect(self.reload)
            self.list_lay.addWidget(row)
        self.list_lay.addStretch(1)
        self.scroll.setVisible(bool(items))
        self.empty.setVisible(not items)
        self.state.tasks_changed.emit()

    def _refresh_labels(self):
        for i in range(self.list_lay.count()):
            w = self.list_lay.itemAt(i).widget()
            if isinstance(w, TaskRow):
                w._refresh_status()


# --------------------------------------------------------------------------- #
# Expanded panel
# --------------------------------------------------------------------------- #
class Panel(QWidget):
    tab_changed = Signal(int)
    settings_requested = Signal()
    focus_requested = Signal()

    def __init__(self, state, media_service, parent=None):
        super().__init__(parent)
        self.state = state
        root = QVBoxLayout(self)
        root.setContentsMargins(PAD, 14, PAD, PAD)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(4)
        self.tab_home = TabButton(T.ICON_HOME, "Home", self)
        self.tab_tasks = TabButton(T.ICON_TASKS, "Assignments", self)
        self.tab_lyrics = TabButton(ICON_LYRICS, "Lyrics", self)
        self.tab_stats = TabButton(ICON_STATS, "Stats", self)
        self.tab_stats.clicked.connect(lambda: self.set_tab(3))
        self.tab_games = TabButton(ICON_GAMES, "Games", self)
        self.tab_games.clicked.connect(lambda: self.set_tab(4))
        self.tab_water = TabButton(ICON_WATER, "Water", self)
        self.tab_water.clicked.connect(lambda: self.set_tab(5))
        self.tab_home.setChecked(True)
        self.tab_home.clicked.connect(lambda: self.set_tab(0))
        self.tab_tasks.clicked.connect(lambda: self.set_tab(1))
        self.tab_lyrics.clicked.connect(lambda: self.set_tab(2))
        self.next_due = ElideLabel(self)
        self.next_due.setFont(T.ui_font(8.5))
        self.next_due.setStyleSheet("color: rgba(255,255,255,120);")
        header.addWidget(self.tab_home)
        header.addWidget(self.tab_tasks)
        header.addWidget(self.tab_lyrics)
        header.addWidget(self.tab_stats)
        header.addWidget(self.tab_games)
        header.addWidget(self.tab_water)
        header.addSpacing(8)
        header.addWidget(self.next_due, 1)      # takes the spare room; cut with … when tight
        header.addSpacing(6)
        self.focus_lbl = QLabel(self)
        self.focus_lbl.setFont(T.ui_font(9, QFont.Weight.DemiBold))
        self.focus_lbl.hide()
        header.addWidget(self.focus_lbl)
        self.focus_btn = IconButton(ICON_TIMER, 30, 11, self)
        self.focus_btn.subtle = True
        self.focus_btn.setToolTip("Start a focus session")
        self.focus_btn.clicked.connect(self.focus_requested.emit)
        header.addWidget(self.focus_btn)
        self.settings_btn = IconButton(T.ICON_SETTINGS, 30, 12, self)
        self.settings_btn.subtle = True
        self.settings_btn.setToolTip("Settings")
        self.settings_btn.clicked.connect(self.settings_requested.emit)
        header.addWidget(self.settings_btn)
        root.addLayout(header)

        self.stack = QStackedWidget(self)
        self.home = HomePage(state, media_service, self.stack)
        self.tasks = TasksPage(state, self.stack)
        from .lyrics_page import LyricsPage
        self.lyrics = LyricsPage(state, media_service, self.stack)
        self.stack.addWidget(self.home)
        self.stack.addWidget(self.tasks)
        self.stack.addWidget(self.lyrics)
        from .stats_page import StatsPage
        self.stats = StatsPage(state, self.stack)
        self.stack.addWidget(self.stats)
        from .games_page import GamesPage
        self.games = GamesPage(state, self.stack)
        self.stack.addWidget(self.games)
        from .water_page import WaterPage
        self.water = WaterPage(state, self.stack)
        self.stack.addWidget(self.water)
        root.addWidget(self.stack, 1)

        state.tasks_changed.connect(self._update_header)
        self._update_header()

    def set_tab(self, index: int):
        self.tab_home.setChecked(index == 0)
        self.tab_tasks.setChecked(index == 1)
        self.tab_lyrics.setChecked(index == 2)
        self.tab_stats.setChecked(index == 3)
        self.tab_games.setChecked(index == 4)
        self.tab_water.setChecked(index == 5)
        self.stack.setCurrentIndex(index)
        self.tab_changed.emit(index)

    def _update_header(self):
        pending = self.state.tasks.pending()
        self.tab_tasks.setLabel(f"Assignments · {len(pending)}" if pending else "Assignments")
        nxt = next((it for it in pending if it.get("due")), None)
        if nxt:
            text, _ = due_status(nxt)
            f = self.next_due.font()
            self.next_due.setText(elide(f"Next: {nxt['title']} · {text}", f, 170))
        else:
            self.next_due.setText("")


# --------------------------------------------------------------------------- #
# The island window
# --------------------------------------------------------------------------- #
class Island(QWidget):
    note_clicked = Signal(str)          # a clickable notification (the water reminder)

    def __init__(self, state, media_service):
        super().__init__(None)
        self.state = state
        self.cfg = state.config
        self.setWindowTitle("Personal UI Island")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        self._t = 0.0                       # 0 = compact/minimized, 1 = expanded
        idle_eyes = bool(self.cfg.get("island_eyes", True)) and not state.media.get("active")
        self._m = 1.0 if (self.minimize or idle_eyes) else 0.0   # 0 = pill, 1 = bar/notch
        self._m_target = self._m
        self._expanded = False
        self._compact_w = float(PILL_MIN_W_IDLE)
        self._exp_w, self._exp_h = (float(v) for v in EXPANDED_SIZE[0])
        self._in_since = None
        self._out_since = None
        self._hovering = False              # cursor over the collapsed island
        self._peek_until = 0.0
        self._note = None                   # active notification (see notify)
        self._queued: dict = {}             # notes that arrived while the island was open
        self._note_timer = QTimer(self)
        self._note_timer.setSingleShot(True)
        self._note_timer.timeout.connect(self._end_note)
        self._note_anim = QTimer(self)
        self._note_anim.timeout.connect(lambda: self.update(self.pill_rect().toRect().adjusted(0, 0, 0, 4)))
        self._track_key = None

        w = max(v[0] for v in EXPANDED_SIZE.values()) + 2 * MARGIN
        h = max(v[1] for v in EXPANDED_SIZE.values()) + TOP_GAP + MARGIN
        self.setFixedSize(w, h)

        self.panel = Panel(state, media_service, self)
        self.panel.hide()
        self.panel.tab_changed.connect(self._on_tab)
        self.panel.settings_requested.connect(self._open_settings)
        self._fade = QGraphicsOpacityEffect(self.panel)
        self._fade.setOpacity(0.0)
        self.panel.setGraphicsEffect(self._fade)

        self.anim = QVariantAnimation(self)
        self.anim.valueChanged.connect(self._set_t)
        self.anim.finished.connect(self._anim_done)

        self.fade_anim = QVariantAnimation(self)
        self.fade_anim.setDuration(160)
        self.fade_anim.valueChanged.connect(lambda v: self._fade.setOpacity(v))

        self.w_anim = QVariantAnimation(self)
        self.w_anim.setDuration(380)
        self.w_anim.setEasingCurve(QEasingCurve(QEasingCurve.Type.OutCubic))
        self.w_anim.valueChanged.connect(self._set_compact_w)

        self.h_anim = QVariantAnimation(self)
        self.h_anim.setDuration(320)
        self.h_anim.setEasingCurve(QEasingCurve(QEasingCurve.Type.OutCubic))
        self.h_anim.valueChanged.connect(self._set_exp_h)

        self.m_anim = QVariantAnimation(self)
        self.m_anim.setDuration(360)
        self.m_anim.setEasingCurve(QEasingCurve(QEasingCurve.Type.OutCubic))
        self.m_anim.valueChanged.connect(self._set_m)

        # idle eyes
        self.eyes = Eyes()
        QTimer.singleShot(0, self._update_worry)
        self._face = 1.0 if self._eyes_wanted() else 0.0
        # background that adapts to what's behind the island (see _sample_behind)
        self._behind_bg = None
        self.bg_anim = QVariantAnimation(self)
        self.bg_anim.setDuration(600)
        self.bg_anim.setEasingCurve(QEasingCurve(QEasingCurve.Type.InOutQuad))
        self.bg_anim.valueChanged.connect(self._set_behind_bg)
        self.face_anim = QVariantAnimation(self)
        self.face_anim.setDuration(420)
        self.face_anim.setEasingCurve(QEasingCurve(QEasingCurve.Type.OutBack))
        self.face_anim.valueChanged.connect(self._set_face)
        self.eye_timer = QTimer(self)
        self.eye_timer.timeout.connect(self._eye_tick)
        self.eye_timer.start(33)
        self.audio = None                   # set by the app: drives the mini equalizer
        self.eq_timer = QTimer(self)
        self.eq_timer.timeout.connect(self._eq_tick)
        self.eq_timer.start(40)

        self.hover_timer = QTimer(self)
        self.hover_timer.timeout.connect(self._check_hover)
        self.hover_timer.start(50)
        self.tick = QTimer(self)
        self.tick.timeout.connect(self._on_tick)
        self.tick.start(1000)

        state.media_changed.connect(self._on_media)
        state.weather_changed.connect(self._update_width)
        state.tasks_changed.connect(self._update_width)
        state.tasks_changed.connect(self._update_worry)
        self.place()

    # ---- settings ---- #
    @property
    def shape(self) -> str:
        """notch (glued to the top edge), float (rounded, a little below it) or
        pill (small, level with the top bar's chips)."""
        s = self.cfg.get("island_shape")
        if s in ("notch", "float", "pill"):
            return s
        return "notch" if self.cfg.get("island_attached", True) else "float"

    @property
    def attached(self) -> bool:
        return self.shape == "notch"

    @property
    def pill(self) -> bool:
        return self.shape == "pill"

    @property
    def compact_h(self) -> float:
        return PILL_H if self.pill else COMPACT_H

    @property
    def minimize(self) -> bool:
        """Shrink to a thin bar when idle; playing music doesn't count as idle."""
        m = self.state.media
        playing = bool(m.get("active") and m.get("playing"))
        return bool(self.cfg.get("island_minimize", True)) and not playing

    def gap(self) -> float:
        if self.attached:
            return 0.0
        return float(PILL_GAP if self.pill else TOP_GAP)

    def apply_settings(self):
        """Called by the Settings window after any island option changes."""
        self._update_face()
        self._apply_blur()
        self._update_minimized()
        if self._expanded:
            self.panel.setGeometry(self._expanded_rect().toRect())
        self.update()

    # ---- blur (Windows compositor) ---- #
    @property
    def blur(self) -> bool:
        return sys.platform == "win32" and bool(self.cfg.get("island_blur", True))

    def showEvent(self, e):
        super().showEvent(e)
        self._apply_blur()

    def hideEvent(self, e):
        super().hideEvent(e)
        if getattr(self, "_backdrop", None) is not None:
            self._backdrop.hide()
        self._blur_shape = None

    def _apply_blur(self):
        if sys.platform != "win32":
            return
        self._region_key = None
        if not self.blur and getattr(self, "_backdrop", None) is not None:
            self._backdrop.hide()
        self.update()

    def _blur_rects(self, r: QRectF, rad: float) -> list[tuple[int, int, int, int]]:
        """The island's shape as a body rectangle plus bands stepping in along
        the rounded corners (physical px). Every band stays inside the shape."""
        dpr = self.devicePixelRatioF()
        left, top, right, bottom = r.left(), r.top(), r.right(), r.bottom()
        if self.attached:
            f = min(FLARE, r.height() / 2)
            rad = max(0.0, min(rad, r.height() - f, r.width() / 2))
            top_rad, bot_rad = 0.0, rad
        else:
            rad = max(0.0, min(rad, r.height() / 2, r.width() / 2))
            top_rad = bot_rad = rad

        from .winblur import shape_bands
        return shape_bands(left, top, right, bottom, top_rad, bot_rad, dpr)

    def _opening_or_closing(self) -> bool:
        return 0.0 < self._t < 1.0

    def _closed_shape(self) -> tuple[QRectF, float]:
        """The island's shape when closed (t = 0): inside every frame of opening/closing."""
        bw, bh = self._base_size()
        r0 = QRectF((self.width() - bw) / 2, self.gap(), bw, bh)
        start = 13.0 if self.attached else self.compact_h / 2
        return r0, (start if self.attached else min(start, bh / 2))

    def _update_region(self, r: QRectF, rad: float):
        """Move the blur windows (just below us) to follow the island's shape."""
        if not self.blur or not self.isVisible():
            return
        # Windows shows moved blur windows a few frames before or after our picture, so
        # while the island opens or closes the blur could stick out past the edge as a
        # dark strip. During that animation the blur stays at the small closed shape
        # (inside every frame) and the island is painted nearly solid; at the end the
        # blur fills the final shape. Smaller moves (a new song's width) only use what
        # this frame and the last one share, then settle with a follow-up paint.
        prev = getattr(self, "_blur_shape", None)
        self._blur_shape = (QRectF(r), rad)
        use_r, use_rad = r, rad
        if self._opening_or_closing():
            use_r, use_rad = self._closed_shape()
            use_rad = max(use_rad, rad)
            QTimer.singleShot(60, self.update)
        elif prev is not None and prev[0] != r:
            use_r = r.intersected(prev[0])
            use_rad = max(rad, prev[1])
            QTimer.singleShot(60, self.update)
        pos = self.pos()
        key = (round(use_r.x(), 1), round(use_r.y(), 1), round(use_r.width(), 1),
               round(use_r.height(), 1), round(use_rad, 1), self.attached, pos.x(), pos.y())
        if key == getattr(self, "_region_key", None):
            return
        self._region_key = key
        try:
            if getattr(self, "_backdrop", None) is None:
                from .winblur import BlurBackdrop
                self._backdrop = BlurBackdrop()
            self._blur_applied = self._blur_rects(use_r, use_rad)
            self._backdrop.update(int(self.winId()), self._blur_applied)
        except Exception:
            self.cfg["island_blur"] = False      # not supported here; stay clean

    # ---- geometry ---- #
    def place(self):
        """Centered at the top of the screen, just under any bar docked there
        (a taskbar moved to the top, Seelen UI's toolbar…)."""
        scr = QApplication.primaryScreen()
        screen, avail = scr.geometry(), scr.availableGeometry()
        bar = getattr(self, "topbar", None)
        ours = bar.reserved if bar is not None and bar.isVisible() else 0     # we sit inside our own bar
        top = avail.top() - ours
        if not screen.top() <= top < screen.top() + screen.height() // 4:
            top = screen.top()
        self.move(screen.center().x() - self.width() // 2, top)

    def _base_size(self) -> tuple[float, float]:
        m = self._m
        f = max(0.0, self._face)
        min_h = MIN_H_ATTACHED if self.attached else MIN_H_FLOAT
        face_h = FACE_H_ATTACHED if self.attached else FACE_H_FLOAT
        min_w = MIN_W + (FACE_W - MIN_W) * f
        min_h = min_h + (face_h - min_h) * f
        return (self._compact_w + (min_w - self._compact_w) * m,
                self.compact_h + (min_h - self.compact_h) * m)

    def pill_rect(self) -> QRectF:
        t = self._t
        bw, bh = self._base_size()
        w = bw + (self._exp_w - bw) * t
        h = bh + (self._exp_h - bh) * t
        return QRectF((self.width() - w) / 2, self.gap(), w, h)

    def _radius(self, r: QRectF) -> float:
        t = max(0.0, min(1.0, self._t))
        start = 13.0 if self.attached else self.compact_h / 2
        rad = start + (30 - start) * t
        return min(rad, r.height() / 2) if not self.attached else rad

    def _expanded_rect(self) -> QRectF:
        return QRectF((self.width() - self._exp_w) / 2, self.gap(), self._exp_w, self._exp_h)

    def _shape(self, r: QRectF, rad: float) -> QPainterPath:
        path = QPainterPath()
        if not self.attached:
            path.addRoundedRect(r, rad, rad)
            return path
        # Notch: flush with the top edge, rounded bottom corners and small
        # concave flares where it meets the screen edge.
        left, top, right, bottom = r.left(), r.top(), r.right(), r.bottom()
        f = min(FLARE, r.height() / 2)
        rad = max(0.0, min(rad, r.height() - f, r.width() / 2))
        path.moveTo(left - f, top)
        path.quadTo(left, top, left, top + f)
        path.lineTo(left, bottom - rad)
        path.arcTo(QRectF(left, bottom - 2 * rad, 2 * rad, 2 * rad), 180, 90)
        path.lineTo(right - rad, bottom)
        path.arcTo(QRectF(right - 2 * rad, bottom - 2 * rad, 2 * rad, 2 * rad), 270, 90)
        path.lineTo(right, top + f)
        path.quadTo(right, top, right + f, top)
        path.closeSubpath()
        return path

    # ---- animation plumbing ---- #
    def _set_t(self, v):
        if v is None:
            return
        self._t = float(v)
        self.update()

    def _set_m(self, v):
        if v is None:
            return
        self._m = float(v)
        self.update()

    def _set_compact_w(self, v):
        if v is None:
            return
        self._compact_w = float(v)
        self.update()

    def _set_exp_h(self, v):
        if v is None:
            return
        self._exp_w, self._exp_h = float(v.width()), float(v.height())
        if self._expanded:
            self.panel.setGeometry(self._expanded_rect().toRect())
        self.update()

    def _anim_done(self):
        if self._expanded:
            self.panel.setGeometry(self._expanded_rect().toRect())
            self.panel.show()
            self.fade_anim.stop()
            self.fade_anim.setStartValue(0.0)
            self.fade_anim.setEndValue(1.0)
            self.fade_anim.start()

    def _animate_m(self, target: float):
        if target == self._m_target:
            return
        self._m_target = target
        self.m_anim.stop()
        self.m_anim.setStartValue(self._m)
        self.m_anim.setEndValue(target)
        self.m_anim.start()

    def _update_minimized(self):
        """Thin bar when idle (if enabled); compact pill while hovered/peeking."""
        if self._expanded or self._note is not None:
            target = 0.0
        elif ((self.minimize or self._eyes_wanted()) and not self._hovering
              and time.monotonic() > self._peek_until):
            # idle with eyes on: always shrink to the small eyes-only notch
            target = 1.0
        else:
            target = 0.0
        self._animate_m(target)

    def show_lyrics(self, seconds: float = 3.0):
        """Open the island on the Lyrics tab (shortcut, tray, music card)."""
        if not self.isVisible():
            self.show()
        if not self._expanded:
            self.expand()
        self.panel.set_tab(2)          # after expand(), which leaves Lyrics when nothing plays
        self.pin_open(seconds)

    def expand(self):
        if self._expanded:
            return
        if self.panel.stack.currentIndex() == 2 and not self.state.media.get("active"):
            self.panel.set_tab(0)
        self._expanded = True
        self.unsetCursor()
        self.window_requests_stats()
        self._update_minimized()
        self.anim.stop()
        self.anim.setDuration(460)
        curve = QEasingCurve(QEasingCurve.Type.OutBack)
        curve.setOvershoot(0.9)
        self.anim.setEasingCurve(curve)
        self.anim.setStartValue(self._t)
        self.anim.setEndValue(1.0)
        self.anim.start()

    def collapse(self):
        if not self._expanded:
            return
        self._expanded = False
        self._hovering = False
        focus = QApplication.focusWidget()
        if focus and self.isAncestorOf(focus):
            focus.clearFocus()
        self.fade_anim.stop()
        self._fade.setOpacity(0.0)
        self.panel.hide()
        self.anim.stop()
        self.anim.setDuration(340)
        self.anim.setEasingCurve(QEasingCurve(QEasingCurve.Type.InOutCubic))
        self.anim.setStartValue(self._t)
        self.anim.setEndValue(0.0)
        self.anim.start()
        self._update_minimized()
        QTimer.singleShot(700, self._flush_queued)

    # set by main.py so expanding polls stats immediately
    stats_callback = None
    # set by main.py: opens the Settings window
    settings_callback = None
    # set by main.py: change a setting (keeps the Settings window in step)
    option_callback = None

    def _open_settings(self):
        self.collapse()
        if self.settings_callback:
            self.settings_callback()

    def window_requests_stats(self):
        if self.stats_callback:
            self.stats_callback()

    def _on_tab(self, index: int):
        self.h_anim.stop()
        self.h_anim.setStartValue(QSizeF(self._exp_w, self._exp_h))
        self.h_anim.setEndValue(QSizeF(*EXPANDED_SIZE[index]))
        self.h_anim.start()

    # ---- eyes ---- #
    def _eyes_wanted(self) -> bool:
        return bool(self.cfg.get("island_eyes", True)) and not self.state.media.get("active")

    def _set_face(self, v):
        if v is None:
            return
        self._face = float(v)
        self.update()

    def _update_face(self):
        self._update_minimized()
        target = 1.0 if self._eyes_wanted() else 0.0
        if self.face_anim.state() == QVariantAnimation.State.Running:
            if self.face_anim.endValue() == target:
                return
        elif abs(self._face - target) < 0.01:
            return
        self.face_anim.stop()
        self.face_anim.setStartValue(self._face)
        self.face_anim.setEndValue(target)
        self.face_anim.start()

    def _eye_tick(self):
        if (self._face < 0.01 or self._t > 0.5 or not self.isVisible()
                or self._focus_on()):
            return
        pending = getattr(self, "_eye_pending", None)
        if pending is not None:
            self._eye_pending = None
            if time.monotonic() < pending[1]:
                self.eyes.react(pending[0])
        r = self.pill_rect()
        c = r.center()
        if self._m < 0.4:                        # hovered pill: eyes sit between clock and weather
            c = QPointF(c.x() + getattr(self, "_pill_eye_x", 0.0), c.y())
        self.eyes.step(QPointF(QCursor.pos()), QPointF(self.mapToGlobal(c.toPoint())),
                       self._hovering)
        # repaint just the eyes' neighbourhood, and only when they changed
        key = (self.eyes.key(), int(c.x()), int(r.top()), int(r.height()))
        if key == getattr(self, "_eye_key", None):
            return
        self._eye_key = key
        self.update(int(c.x()) - 40, int(r.top()), 80, int(r.height()) + 2)

    def _soon_tasks(self) -> list:
        now = datetime.now()
        return [it for it in self.state.tasks.pending()
                if (d := parse_due(it.get("due", ""))) and d - now < timedelta(hours=48)]

    def _update_width(self):
        target = float(math.ceil(self._compact_target_w()))
        running = self.w_anim.state() == QVariantAnimation.State.Running
        if (running and self.w_anim.endValue() != target) or \
                (not running and abs(self._compact_w - target) > 0.5):
            self.w_anim.stop()
            self.w_anim.setStartValue(self._compact_w)
            self.w_anim.setEndValue(target)
            self.w_anim.start()
        self.update()

    def _on_media(self):
        m = self.state.media
        if not m.get("active") and getattr(self, "_was_active", False):
            self.eyes_react("blink")
        self._was_active = bool(m.get("active"))
        self._update_face()
        self._update_width()
        self._update_minimized()        # music playing keeps the pill open
        # peek: show the compact pill for a few seconds when a new song starts
        key = (m.get("title"), m.get("artist")) if m.get("active") else None
        if key != self._track_key:
            self._track_since = time.monotonic()
            if m.get("requester"):        # back to the artist once "queued by" has shown
                self._update_width()
                QTimer.singleShot(int(self.REQUESTER_SECS * 1000) + 50, self._update_width)
            first = self._track_key is None and key is None
            self._track_key = key
            if key and not first and self.cfg.get("island_peek", True):
                self._peek_until = time.monotonic() + PEEK_SECONDS
                self._update_minimized()
        if self._t < 0.5:
            self.update()

    # ---- background matching what's behind ---- #
    def _bg_mode(self) -> str:
        mode = self.cfg.get("island_bg", "behind")
        if mode == "behind" and glass.frosted(self.cfg) and self.blur:
            return "wallpaper"     # the real blur already shows what's behind: skip the screen grabs
        return mode

    def _island_bg(self) -> QColor:
        if self._bg_mode() == "behind" and self._behind_bg is not None:
            return QColor(self._behind_bg)
        if self._bg_mode() == "black":
            return QColor(T.ISLAND_BG)
        return self.state.island_bg()

    def _set_behind_bg(self, c):
        self._behind_bg = QColor(c)
        self.update()

    def _sample_behind(self):
        """Average the screen just beside and below the island (not the island itself)."""
        scr = self.screen()
        if scr is None:
            return
        r = self.pill_rect()
        tl = self.mapToGlobal(r.topLeft().toPoint())
        x, y, w, h = tl.x(), tl.y(), int(r.width()), int(r.height())
        side, pad = 40, 8
        hs = max(8, min(h, 44))
        areas = [(x - pad - side, y, side, hs), (x + w + pad, y, side, hs),
                 (x + 24, y + h + pad, max(8, w - 48), 16)]
        geo = scr.geometry()
        # one grab of the box around all three areas (each grab has a fixed cost), then crop
        bx0 = max(min(a[0] for a in areas), geo.left())
        by0 = max(min(a[1] for a in areas), geo.top())
        bx1 = min(max(a[0] + a[2] for a in areas), geo.right() + 1)
        by1 = min(max(a[1] + a[3] for a in areas), geo.bottom() + 1)
        if bx1 - bx0 < 3 or by1 - by0 < 3:
            return
        box = scr.grabWindow(0, bx0 - geo.left(), by0 - geo.top(), bx1 - bx0, by1 - by0).toImage()
        dpr = box.width() / max(1, bx1 - bx0)
        shots = []
        for ax, ay, aw, ah in areas:
            cx, cy = max(ax, bx0), max(ay, by0)
            cw, ch = min(ax + aw, bx1) - cx, min(ay + ah, by1) - cy
            if cw > 2 and ch > 2:
                shots.append(box.copy(int((cx - bx0) * dpr), int((cy - by0) * dpr),
                                      int(cw * dpr), int(ch * dpr)))
        avg = T.average_color(shots)
        if avg is None:
            return
        target = T.behind_tint(avg)
        cur = self._behind_bg
        if cur is None:
            self._set_behind_bg(target)
            return
        end = self.bg_anim.endValue() if self.bg_anim.state() == QVariantAnimation.State.Running else cur
        if max(abs(end.red() - target.red()), abs(end.green() - target.green()),
               abs(end.blue() - target.blue())) < 5:
            return
        self.bg_anim.stop()
        self.bg_anim.setStartValue(QColor(cur))
        self.bg_anim.setEndValue(target)
        self.bg_anim.start()

    def _on_tick(self):
        self._ticks = getattr(self, "_ticks", 0) + 1
        if self._bg_mode() == "behind" and self.isVisible() and self._ticks % 2 == 0:
            try:
                self._sample_behind()
            except Exception:
                pass
        if self._t < 0.5:
            if int(time.time()) % 30 == 0:
                self._update_width()        # a deadline may have come within 48 h
                self._update_worry()
            self.update()
        elif self._expanded:
            self.window_requests_stats()

    # ---- hover logic ---- #
    def pin_open(self, seconds: float):
        """Keep the expanded island open for a while (e.g. opened by the shortcut)."""
        self._pinned_until = time.monotonic() + seconds

    def _busy(self) -> bool:
        if time.monotonic() < getattr(self, "_pinned_until", 0.0):
            return True
        if QApplication.activePopupWidget() is not None:
            return True
        if QApplication.mouseButtons() != Qt.MouseButton.NoButton and self.isActiveWindow():
            return True
        focus = QApplication.focusWidget()
        return (self.isActiveWindow() and focus is not None and self.isAncestorOf(focus)
                and isinstance(focus, (QLineEdit, QAbstractSpinBox)))

    def _hover_zone(self) -> QRectF:
        r = self.pill_rect()
        if self._m > 0.3:
            # the thin bar is small: accept the whole strip around it at the top
            w = max(r.width() + 60, 200)
            return QRectF((self.width() - w) / 2, 0, w, r.bottom() + 12)
        return r.adjusted(-6, -self.gap(), 6, 6)

    def _check_hover(self):
        if not self.isVisible():
            return
        pos = QPointF(self.mapFromGlobal(QCursor.pos()))
        now = time.monotonic()
        if self._expanded:
            inside = self._expanded_rect().adjusted(-10, -self.gap(), 10, 10).contains(pos)
            if inside or self._busy():
                self._out_since = None
            else:
                self._out_since = self._out_since or now
                if now - self._out_since > 0.35:
                    self._out_since = None
                    self.collapse()
            return

        inside = self._hover_zone().contains(pos)
        # hand cursor on the pill = "click me" (only in click mode)
        want_hand = self.cfg.get("island_open", "click") == "click"
        if want_hand != (self.cursor().shape() == Qt.CursorShape.PointingHandCursor):
            if want_hand:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.unsetCursor()
        click_mode = self.cfg.get("island_open", "click") == "click"
        if inside:
            self._out_since = None
            if not self._hovering:
                self._hovering = True
                self._update_minimized()
            waiting_click = self._note is not None and self._note["kind"] == "water"
            if not click_mode and not waiting_click:
                self._in_since = self._in_since or now
                delay = int(self.cfg.get("island_hover_ms", 200)) / 1000
                if now - self._in_since >= delay:
                    self._in_since = None
                    self.expand()
        else:
            self._in_since = None
            if self._hovering:
                self._out_since = self._out_since or now
                if now - self._out_since > 0.4:
                    self._out_since = None
                    self._hovering = False
            self._update_minimized()

    def mousePressEvent(self, e):
        if (not self._expanded and self._note is not None and self._note["kind"] == "water"
                and self._note.get("face") is None and self.pill_rect().contains(e.position())):
            self.note_clicked.emit("water")          # "I drank it": logged, not opened
            return
        if not self._expanded and self._hover_zone().contains(e.position()):
            self.expand()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.collapse()

    # ---- painting ---- #
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = self.pill_rect()
        rad = self._radius(r)
        path = self._shape(r, rad)
        self._update_region(r, rad)
        p.setPen(Qt.PenStyle.NoPen)
        bg = self._island_bg()                  # matches what's behind, the wallpaper, or black
        opacity = max(0.3, min(1.0, float(self.cfg.get("island_opacity", 70)) / 100))
        frost = glass.frosted(self.cfg) and self.blur
        t = max(0.0, min(1.0, self._t))
        tint = min(opacity, glass.TINT + (glass.OPEN_TINT - glass.TINT) * t)
        moving = frost and self._opening_or_closing()
        if moving:
            tint = max(tint, MOVING_TINT)      # the blur waits for the end (see _update_region)
        bg.setAlphaF(tint if frost else opacity)
        p.setBrush(bg)
        p.drawPath(path)
        if frost:
            if not moving:
                # gaps of the exact shape (not the trimmed blur of a moving frame: that
                # would paint a dark band around the edge while it animates)
                glass.fill_gaps(p, path, self._blur_rects(r, rad), self.devicePixelRatioF(), bg, tint)
            glass.sheen(p, path, r)
        # hairline edge (skip the top when it's glued to the screen edge)
        p.save()
        if self.attached:
            p.setClipRect(QRectF(0, r.top() + 1.5, self.width(), self.height()))
        # the pill gets the top bar chips' brighter edge while it's small
        edge = 20 + round(13 * max(0.0, 1.0 - self._t * 3)) if self.pill else 20
        if frost:
            p.setPen(glass.rim_pen(r, 92 if self._t < 0.5 else 70))
        else:
            p.setPen(QPen(QColor(255, 255, 255, edge), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        p.restore()

        # minimized bar: tiny album-coloured glow while music plays
        if self._m > 0.3 and self._t < 0.1 and self.state.media.get("playing"):
            p.setOpacity(min(1.0, (self._m - 0.3) / 0.5))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self.state.colors[0])
            bar = QRectF(r.center().x() - 20, r.bottom() - 3.5, 40, 2.2)
            p.drawRoundedRect(bar, 1.1, 1.1)
            p.setOpacity(1.0)

        alpha = (1.0 - self._m) * (1.0 - min(1.0, self._t / 0.25))
        if alpha > 0.02 and r.height() > 20:
            p.setOpacity(alpha)
            p.setClipPath(path)
            self._paint_compact(p, r)

        # idle eyes: in the small notch when minimized, in the middle of the pill otherwise
        if self._face > 0.01 and self._t < 0.25:
            p.setOpacity(1.0)
            p.setClipPath(path)
            # only in the idle notch: they fade out as it opens into the pill on hover
            ea = min(1.0, self._face) * (1.0 - self._t / 0.25) * max(0.0, (self._m - 0.4) / 0.6)
            if r.height() < 14:
                ea *= max(0.0, (r.height() - 8) / 6)
            scale = 0.9 + 0.1 * (1.0 - self._m)
            cy = r.center().y() + (1.0 if self.attached and self._m > 0.5 else 0.0)
            if self._focus_on():
                p.setOpacity(ea)
                self._paint_focus_badge(p, QPointF(r.center().x(), cy), 8.5)
                p.setOpacity(1.0)
            else:
                self.eyes.paint(p, QPointF(r.center().x(), cy), scale, ea)

        # focus running while music plays: thin progress line along the pill's bottom
        if (self._focus_on() and self.state.media.get("active") and self._note is None
                and alpha > 0.02 and r.height() > 20):
            p.setOpacity(alpha)
            p.setClipPath(path)
            p.setPen(Qt.PenStyle.NoPen)
            track = QRectF(r.left() + 16, r.bottom() - 3.2, r.width() - 32, 2)
            dim = QColor(self._focus_color())
            dim.setAlphaF(0.25)
            p.setBrush(dim)
            p.drawRoundedRect(track, 1, 1)
            p.setBrush(self._focus_color())
            p.drawRoundedRect(QRectF(track.left(), track.top(),
                                     max(2.0, track.width() * self.focus.progress()), 2), 1, 1)

    # ---- compact pill content (shared by layout + painting) ---- #
    def _media_fonts(self):
        return T.ui_font(9, QFont.Weight.DemiBold), T.ui_font(8.8)

    REQUESTER_SECS = 8.0

    def _media_sub(self) -> str:
        """The artist, or "queued by …" for the first seconds of a Discord song."""
        m = self.state.media
        req = m.get("requester")
        if req and time.monotonic() - getattr(self, "_track_since", 0.0) < self.REQUESTER_SECS:
            return f"queued by {req}"
        return m.get("artist") or ""

    def _media_text(self, avail: float) -> tuple[str, str]:
        """Title and artist, elided to fit `avail` px (artist gives way first)."""
        m = self.state.media
        f1, f2 = self._media_fonts()
        fm1, fm2 = QFontMetricsF(f1), QFontMetricsF(f2)
        title = m.get("title") or "Unknown"
        artist = self._media_sub()
        if artist.startswith("queued by "):       # make room for it: the title gives way
            sw = fm2.horizontalAdvance(artist)
            if fm1.horizontalAdvance(title) + PILL_SEP + sw > avail and avail - sw - PILL_SEP > 60:
                return (fm1.elidedText(title, Qt.TextElideMode.ElideRight, avail - sw - PILL_SEP),
                        artist)
        tw = fm1.horizontalAdvance(title)
        if tw >= avail or not artist:
            return fm1.elidedText(title, Qt.TextElideMode.ElideRight, avail), ""
        rest = avail - tw - PILL_SEP
        if rest < 40:
            return title, ""
        return title, fm2.elidedText(artist, Qt.TextElideMode.ElideRight, rest)

    def _compact_target_w(self) -> float:
        """Pill width that fits what it shows (animated to by _update_width)."""
        if self._note is not None:
            return self._note_width()
        m = self.state.media
        if m.get("active"):
            f1, f2 = self._media_fonts()
            title = m.get("title") or "Unknown"
            artist = self._media_sub()
            text_w = QFontMetricsF(f1).horizontalAdvance(title)
            if artist:
                text_w += PILL_SEP + QFontMetricsF(f2).horizontalAdvance(artist)
            text_w = min(text_w, PILL_TEXT_MAX)
            return max(PILL_MIN_W, PILL_PAD_L + PILL_ART + 9 + text_w + 12 + EQ_W + PILL_PAD_R + 4)
        # idle (hovered): clock (or focus timer) · due badge · weather
        w = 16 + QFontMetricsF(T.ui_font(9.5, QFont.Weight.DemiBold)).horizontalAdvance("88:88")
        if self._focus_on():
            w += 18
        wthr = self.state.weather
        if wthr.get("ok"):
            w += 22 + 20 + QFontMetricsF(T.ui_font(9.2, QFont.Weight.DemiBold)).horizontalAdvance(
                f"{round(wthr['temp'])}°")
        soon = self._soon_tasks()
        if soon:
            w += 18 + 12 + QFontMetricsF(T.ui_font(8.5, QFont.Weight.DemiBold)).horizontalAdvance(
                f"{len(soon)} due")
        if self._pill_eyes():
            w += 52
        return max(PILL_MIN_W_IDLE, w + 16)

    def _pill_eyes(self) -> bool:
        """Eyes stay in the hovered idle pill (happy to see you) instead of vanishing."""
        return self._eyes_wanted() and not self._focus_on()

    def _paint_compact(self, p: QPainter, r: QRectF):
        if self._note is not None:
            self._paint_note(p, r)
            return
        m = self.state.media
        cy = r.center().y()
        if m.get("active"):
            art = QRectF(r.left() + PILL_PAD_L, cy - PILL_ART / 2, PILL_ART, PILL_ART)
            if self.state.art is not None:
                if getattr(self, "_mini_src", None) is not self.state.art:
                    self._mini_src = self.state.art
                    self._mini_px = T.rounded_pixmap(self.state.art, PILL_ART, 6,
                                                     self.devicePixelRatioF())
                p.drawPixmap(art.topLeft(), self._mini_px)
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(self.state.colors[0])
                p.drawRoundedRect(art, 6, 6)
                p.setPen(QColor(10, 10, 12))
                p.setFont(T.icon_font(8))
                p.drawText(art, Qt.AlignmentFlag.AlignCenter, T.ICON_MUSIC)

            tx = art.right() + 9
            avail = r.right() - PILL_PAD_R - EQ_W - 12 - tx
            title, artist = self._media_text(avail)
            f1, f2 = self._media_fonts()
            p.setPen(T.TEXT)
            p.setFont(f1)
            p.drawText(QRectF(tx, r.top(), avail, r.height()), Qt.AlignmentFlag.AlignVCenter, title)
            if artist:
                ax = tx + QFontMetricsF(f1).horizontalAdvance(title) + PILL_SEP
                p.setPen(T.TEXT_DIM)
                p.setFont(f2)
                p.drawText(QRectF(ax, r.top(), r.right() - ax, r.height()),
                           Qt.AlignmentFlag.AlignVCenter, artist)
            self._paint_eq(p, QRectF(r.right() - PILL_PAD_R - EQ_W, cy - 7, EQ_W, 14),
                           bool(m.get("playing")))
            return

        # idle (hovered): clock (or focus timer) left, weather right, due badge before it
        now = datetime.now()
        if self._focus_on():
            f = T.ui_font(9.5, QFont.Weight.DemiBold)
            bw = 18 + QFontMetricsF(f).horizontalAdvance(self.focus.label())
            self._paint_focus_badge(p, QPointF(r.left() + 16 + bw / 2, cy), 9.5)
        else:
            fmt = "%H:%M" if self.state.config.get("clock_24h", True) else "%I:%M"
            p.setPen(T.TEXT)
            f_clock = T.ui_font(9.5, QFont.Weight.DemiBold)
            p.setFont(f_clock)
            p.drawText(QRectF(r.left() + 16, r.top(), 80, r.height()), Qt.AlignmentFlag.AlignVCenter,
                       now.strftime(fmt))
        left_end = r.left() + 16 + QFontMetricsF(T.ui_font(9.5, QFont.Weight.DemiBold)).horizontalAdvance(
            now.strftime("%H:%M"))

        right = r.right() - 16
        wthr = self.state.weather
        if wthr.get("ok"):
            f = T.ui_font(9.2, QFont.Weight.DemiBold)
            p.setFont(f)
            temp = f"{round(wthr['temp'])}°"
            tw = QFontMetricsF(f).horizontalAdvance(temp)
            p.drawText(QRectF(right - tw, r.top(), tw, r.height()), Qt.AlignmentFlag.AlignVCenter, temp)
            p.setFont(T.emoji_font(9.5))
            p.drawText(QRectF(right - tw - 22, r.top(), 20, r.height()),
                       Qt.AlignmentFlag.AlignCenter, wthr["icon"])
            right -= tw + 22 + 14

        soon = self._soon_tasks()
        if soon:
            overdue = any(parse_due(it["due"]) < now for it in soon)
            col = QColor("#FF5A5F") if overdue else QColor("#FFB340")
            label = f"{len(soon)} due"
            f = T.ui_font(8.5, QFont.Weight.DemiBold)
            lw = QFontMetricsF(f).horizontalAdvance(label)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            p.drawEllipse(QPointF(right - lw - 9, cy), 2.6, 2.6)
            p.setPen(col)
            p.setFont(f)
            p.drawText(QRectF(right - lw - 2, r.top(), lw + 4, r.height()),
                       Qt.AlignmentFlag.AlignVCenter, label)
            right -= lw + 14
        if self._pill_eyes() and self._t < 0.5:
            # the idle eyes, still here while you hover (they squint happily)
            cx = (left_end + right + 4) / 2
            self._pill_eye_x = cx - r.center().x()
            self.eyes.paint(p, QPointF(cx, cy + 0.5), 0.9, 1.0)

    # ---- eye reactions ---- #
    def eyes_react(self, kind: str):
        """Play a reaction now if the eyes are showing, else when they next appear."""
        self._eye_pending = (kind, time.monotonic() + 15.0)
        self._eye_tick()

    def _update_worry(self):
        now = datetime.now()
        self.eyes.worried = any((d := parse_due(it.get("due", ""))) and d < now
                                for it in self.state.tasks.pending())

    # ---- focus timer ---- #
    def set_focus(self, timer):
        self.focus = timer
        timer.changed.connect(self._on_focus)
        self.panel.focus_requested.connect(timer.toggle)
        self._on_focus()

    def _focus_on(self) -> bool:
        f = getattr(self, "focus", None)
        return f is not None and f.running

    def _focus_color(self) -> QColor:
        return BREAK_COL if getattr(self, "focus", None) and self.focus.mode == "break" else FOCUS_COL

    def _on_focus(self):
        on = self._focus_on()
        pn = self.panel
        pn.focus_btn.glyph = ICON_STOP if on else ICON_TIMER
        pn.focus_btn.setToolTip("Stop the timer" if on else "Start a focus session")
        pn.focus_btn.update()
        if on:
            word = "Break" if self.focus.mode == "break" else "Focus"
            pn.focus_lbl.setText(f"{word} {self.focus.label()}")
            pn.focus_lbl.setStyleSheet(f"color: {self._focus_color().name()};")
        pn.focus_lbl.setVisible(on)
        if getattr(self, "_focus_was", None) != on:
            self._focus_was = on
            self._update_width()
        self.update()

    def _paint_ring(self, p: QPainter, c: QPointF, radius: float, col: QColor):
        p.save()
        p.setBrush(Qt.BrushStyle.NoBrush)
        track = QColor(col)
        track.setAlphaF(0.25)
        p.setPen(QPen(track, 2.2))
        p.drawEllipse(c, radius, radius)
        pen = QPen(col, 2.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        left = 1.0 - self.focus.progress()          # the ring empties as time runs out
        rect = QRectF(c.x() - radius, c.y() - radius, 2 * radius, 2 * radius)
        p.drawArc(rect, 90 * 16, int(left * 360 * 16))
        p.restore()

    def _paint_focus_badge(self, p: QPainter, c: QPointF, font_pt: float = 9.0) -> float:
        """Ring + countdown centred on `c`; returns the drawn width."""
        f = T.ui_font(font_pt, QFont.Weight.DemiBold)
        text = self.focus.label()
        tw = QFontMetricsF(f).horizontalAdvance(text)
        w = 12 + 6 + tw
        x0 = c.x() - w / 2
        col = self._focus_color()
        self._paint_ring(p, QPointF(x0 + 6, c.y()), 5.5, col)
        p.setPen(T.TEXT)
        p.setFont(f)
        p.drawText(QRectF(x0 + 18, c.y() - 10, tw + 2, 20), Qt.AlignmentFlag.AlignVCenter, text)
        return w

    # ---- notifications ---- #
    def notify(self, kind: str, text: str, icon: str = "", sub: str = "",
               color: QColor | None = None, seconds: float = 4.0,
               progress: float | None = None, emoji: bool = False, queue: bool = True,
               face: str | None = None, progress_text: str | None = None):
        """Show a short message in the pill, e.g. volume, a reminder or a rain alert.

        A newer message of the same kind updates the one on screen in place.
        """
        if not self.isVisible() or self._expanded:
            if queue:       # show it once the island is closed again
                self._queued[kind] = dict(kind=kind, text=text, icon=icon, sub=sub, color=color,
                                          seconds=seconds, progress=progress, emoji=emoji,
                                          face=face, progress_text=progress_text)
            return
        self._note = {"kind": kind, "text": text, "icon": icon, "sub": sub, "emoji": emoji,
                      "color": QColor(color) if color is not None else QColor(self.state.colors[0]),
                      "progress": progress, "face": face, "progress_text": progress_text}
        self._note_timer.start(int(seconds * 1000))
        if face:                       # the eyes in the pill keep moving (sparkle, hop)
            self._note_anim.start(33)
        self._update_minimized()
        self._update_width()
        self.update()

    def _flush_queued(self):
        if self._expanded or not self._queued:
            return
        kind, args = next(iter(self._queued.items()))
        del self._queued[kind]
        self.notify(**args)

    def _end_note(self):
        self._note = None
        self._note_anim.stop()
        if self._queued:
            QTimer.singleShot(400, self._flush_queued)
        self._update_minimized()
        self._update_width()
        self.update()

    def _note_fonts(self):
        return T.ui_font(9, QFont.Weight.DemiBold), T.ui_font(8.6)

    def _note_width(self) -> float:
        n = self._note
        f1, f2 = self._note_fonts()
        w = 8 + 22 + 9 + QFontMetricsF(f1).horizontalAdvance(n["text"])
        if n["sub"]:
            w += 8 + QFontMetricsF(f2).horizontalAdvance(n["sub"])
        if n["progress"] is not None:
            w += 12 + NOTE_BAR_W + 8 + QFontMetricsF(f2).horizontalAdvance(n.get("progress_text") or "100")
        cap = 470.0 if n["kind"] in ("note", "greeting", "memory", "game", "water") else 360.0    # your notes may be longer
        return max(PILL_MIN_W_IDLE, min(cap, w + 14 + 6))

    def _paint_note(self, p: QPainter, r: QRectF):
        n = self._note
        cy = r.center().y()
        col = n["color"]
        # icon in a soft coloured circle
        circ = QRectF(r.left() + 8, cy - 11, 22, 22)
        bgc = QColor(col)
        bgc.setAlphaF(0.22)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bgc)
        p.drawEllipse(circ)
        if n.get("face"):
            # the island's own eyes instead of an icon (greeting, favorite song)
            self.eyes.paint(p, QPointF(circ.center().x(), circ.center().y() + 0.5), 0.62, 1.0,
                            color=col.lighter(140), mood=n["face"])
        elif n["icon"]:
            p.setPen(col.lighter(125))
            p.setFont(T.emoji_font(9) if n["emoji"] else T.icon_font(9))
            p.drawText(circ, Qt.AlignmentFlag.AlignCenter, n["icon"])
        f1, f2 = self._note_fonts()
        x = circ.right() + 9
        right = r.right() - 14
        if n["progress"] is not None:
            # level bar + number at the right (volume)
            val = max(0.0, min(1.0, float(n["progress"])))
            num = n.get("progress_text") or f"{round(val * 100)}"
            p.setFont(f2)
            nw = QFontMetricsF(f2).horizontalAdvance(n.get("progress_text") or "100")
            p.setPen(T.TEXT_DIM)
            p.drawText(QRectF(right - nw, r.top(), nw, r.height()),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, num)
            bar = QRectF(right - nw - 8 - NOTE_BAR_W, cy - 2, NOTE_BAR_W, 4)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 40))
            p.drawRoundedRect(bar, 2, 2)
            p.setBrush(col)
            p.drawRoundedRect(QRectF(bar.left(), bar.top(), max(4.0, bar.width() * val), 4), 2, 2)
            right = bar.left() - 12
        avail = right - x
        p.setPen(T.TEXT)
        p.setFont(f1)
        text = QFontMetricsF(f1).elidedText(n["text"], Qt.TextElideMode.ElideRight, avail)
        p.drawText(QRectF(x, r.top(), avail, r.height()), Qt.AlignmentFlag.AlignVCenter, text)
        if n["sub"]:
            sx = x + QFontMetricsF(f1).horizontalAdvance(text) + 8
            if right - sx > 12:
                p.setPen(T.TEXT_DIM)
                p.setFont(f2)
                p.drawText(QRectF(sx, r.top(), right - sx, r.height()), Qt.AlignmentFlag.AlignVCenter,
                           QFontMetricsF(f2).elidedText(n["sub"], Qt.TextElideMode.ElideRight,
                                                        right - sx))

    # ---- mini equalizer in the music pill ---- #
    def _eq_levels(self) -> list[float]:
        audio = getattr(self, "audio", None)
        vals = None
        if audio is not None:
            try:
                spec = audio.spectrum(EQ_BARS)
                peak = max(0.2, float(spec.max()))
                self._eq_peak = max(peak, getattr(self, "_eq_peak", 0.2) * 0.99)
                vals = [min(1.0, float(v) / self._eq_peak) for v in spec]
            except Exception:
                vals = None
        if vals is None or max(vals) < 0.03:       # no audio info: gentle synthetic motion
            t = time.monotonic()
            vals = [0.35 + 0.3 * math.sin(t * (5.1 + i * 1.7) + i * 1.3) for i in range(EQ_BARS)]
        prev = getattr(self, "_eq", [0.0] * EQ_BARS)
        self._eq = [pv + (v - pv) * (0.55 if v > pv else 0.18) for pv, v in zip(prev, vals)]
        return self._eq

    def _paint_eq(self, p: QPainter, box: QRectF, playing: bool):
        col = self.state.colors[0]
        if not playing:
            p.setPen(col)
            p.setFont(T.icon_font(8.5))
            p.drawText(box, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, T.ICON_PAUSE)
            return
        levels = getattr(self, "_eq", None) or [0.3] * EQ_BARS
        bw = 2.6
        gap = (box.width() - EQ_BARS * bw) / (EQ_BARS - 1)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        for i, v in enumerate(levels):
            h = 3.0 + (box.height() - 3.0) * max(0.0, min(1.0, v))
            x = box.left() + i * (bw + gap)
            p.drawRoundedRect(QRectF(x, box.center().y() - h / 2, bw, h), bw / 2, bw / 2)

    def _eq_tick(self):
        m = self.state.media
        if (not m.get("active") or not m.get("playing") or self._m > 0.6 or self._t > 0.3
                or not self.isVisible()):
            return
        self._eq_levels()
        r = self.pill_rect()
        self.update(int(r.right() - PILL_PAD_R - EQ_W - 4), int(r.top()), EQ_W + 10,
                    int(r.height()) + 2)

    def sizeHint(self):
        return QSize(self.width(), self.height())
