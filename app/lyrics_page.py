"""Lyrics tab of the island: Spotify-style synced lyrics.

The card takes the album's colour. Upcoming lines are dark, the line being sung
fills from dark to white as it goes (a soft sweep), sung lines stay white, and
instrumental breaks show three dots that light up one by one. The view scrolls
smoothly to keep the current line near the top. Click a line to jump there
(players that allow seeking); for songs from Discord a click re-syncs instead.
Scroll with the wheel to read ahead; it follows the song again after a moment.
"""
from __future__ import annotations

import bisect
import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QLinearGradient, QPainter,
                           QPainterPath, QPen, QTextLayout, QTextOption)
from PySide6.QtWidgets import QWidget

from . import theme as T

FOLLOW_AFTER = 3.0      # s after scrolling by hand before following the song again
EDGE_FADE = 40          # px: lines fade out at the top and bottom edges
SOFT = 18               # px: soft edge of the highlight sweep
DOTS_H = 34             # height of an instrumental-break row
INTRO_GAP = 3.0         # show dots before the first line if it starts later than this

UPCOMING = QColor(0, 0, 0, 150)
SUNG = QColor(255, 255, 255, 205)
LIT = QColor(255, 255, 255, 255)


def _smooth(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor(round(a.red() + (b.red() - a.red()) * t),
                  round(a.green() + (b.green() - a.green()) * t),
                  round(a.blue() + (b.blue() - a.blue()) * t),
                  round(a.alpha() + (b.alpha() - a.alpha()) * t))


def card_color(c: QColor) -> QColor:
    """A mid-tone, slightly muted version of the album colour (like Spotify)."""
    h, s, _, _ = c.getHsvF()
    if h < 0 or s < 0.08:                    # grey artwork: stay grey
        return QColor.fromHsvF(0, 0, 0.36)
    return QColor.fromHsvF(h, max(0.3, min(s, 0.62)), 0.46)


class _Entry:
    __slots__ = ("t", "text", "y", "h", "rows", "first_h", "subs")

    def __init__(self, t: float, text: str):
        self.t, self.text = t, text
        self.y = self.h = self.first_h = 0.0
        self.rows: list[tuple[int, int, float, float, float]] = []   # start, len, y, w, ascent
        self.subs: list[tuple[str, float, float]] = []    # romaji/English rows: text, y, ascent


class ExtraChip(QWidget):
    """Small switch for Japanese songs: romaji → English → both → off."""

    MODES = ("romaji", "english", "both", "off")
    LABELS = {"romaji": "Romaji", "english": "English", "both": "Romaji + EN", "off": "Off"}

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self._hover = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh()

    def _mode(self) -> str:
        m = self.state.config.get("lyrics_extra", "romaji")
        return m if m in self.MODES else "romaji"

    def _text(self) -> str:
        return f"あ  {self.LABELS[self._mode()]}"

    def refresh(self):
        w = QFontMetricsF(T.ui_font(8.5, QFont.Weight.DemiBold)).horizontalAdvance(self._text())
        self.setFixedSize(int(w + 22), 24)
        mode = self._mode()
        self.setToolTip("Lines under Japanese lyrics: click to switch "
                        f"(now {self.LABELS[mode].lower()})")
        self.update()

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def mousePressEvent(self, e):
        modes = self.MODES
        new = modes[(modes.index(self._mode()) + 1) % len(modes)]
        win = self.window()
        setter = getattr(win, "option_callback", None)
        if setter:
            setter("lyrics_extra", new)
        else:
            self.state.config.set("lyrics_extra", new)
        self.refresh()
        self.parent().resizeEvent(None)
        self.parent().update()

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        on = self._mode() != "off"
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, (60 if on else 26) + (24 if self._hover else 0)))
        p.drawRoundedRect(QRectF(self.rect()), 12, 12)
        p.setPen(QColor(255, 255, 255, 240 if on else 150))
        p.setFont(T.ui_font(8.5, QFont.Weight.DemiBold))
        p.drawText(QRectF(self.rect()), Qt.AlignmentFlag.AlignCenter, self._text())


class LyricsView(QWidget):
    line_clicked = Signal(float)            # the clicked line's start time (s)

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.setMouseTracking(True)
        self.clickable = False              # set by the page: can a click do something?
        self._entries: list[_Entry] = []
        self._times: list[float] = []
        self._key = None
        self._scroll = 0.0
        self._user_until = 0.0
        self._emph: list[float] = []
        self._hover = -1
        self._jump = True
        self._last = time.monotonic()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        state.lyrics_changed.connect(self._reset)
        state.lyrics_extra_changed.connect(self.relayout)

    def relayout(self):
        """Romaji/English arrived or the setting changed: lay the lines out again."""
        self._key = None
        self.update()

    # ---- data / layout ---- #
    def _synced(self) -> bool:
        return bool(self.state.lyrics)

    def _font(self) -> QFont:
        return T.ui_font(21, QFont.Weight.Bold, display=True)

    def _sub_font(self) -> QFont:
        return T.ui_font(12, QFont.Weight.DemiBold)

    def _gap(self) -> float:
        return 12.0

    def _reset(self):
        self._key = None
        self._hover = -1
        self._user_until = 0.0
        self._jump = True
        self.update()

    def _build(self):
        synced, plain = self.state.lyrics, self.state.lyrics_plain
        extra = self.state.lyrics_extra
        mode = self.state.config.get("lyrics_extra", "romaji")
        key = (id(synced), id(plain), self.width(), id(extra), mode)
        if key == self._key:
            return
        self._key = key
        if synced:
            pairs = list(synced)
            if pairs and pairs[0][0] > INTRO_GAP:
                pairs.insert(0, (0.0, ""))             # dots before the singing starts
        else:
            pairs = [(0.0, ln) for ln in (plain or [])]
        f = self._font()
        fm = QFontMetricsF(f)
        sf = self._sub_font()
        opt = QTextOption()
        opt.setWrapMode(QTextOption.WrapMode.WordWrap)
        width = max(60.0, self.width() - 6.0)
        y, out = 0.0, []
        for t, text in pairs:
            e = _Entry(t, text.strip())
            e.y = y
            if not e.text:
                e.h = DOTS_H if synced else fm.lineSpacing() * 0.45
                e.first_h = e.h
            else:
                lay = QTextLayout(e.text, f)
                lay.setTextOption(opt)
                lay.beginLayout()
                ly = 0.0
                while True:
                    line = lay.createLine()
                    if not line.isValid():
                        break
                    line.setLineWidth(width)
                    line.setPosition(QPointF(0, ly))
                    e.rows.append((line.textStart(), line.textLength(), ly,
                                   line.naturalTextWidth(), line.ascent()))
                    ly += line.height()
                lay.endLayout()
                e.first_h = e.rows[0][2] + fm.lineSpacing() if e.rows else ly
                romaji, english = (extra.get(e.text) or [None, None])
                subs = ([romaji] if mode in ("romaji", "both") else []) + \
                       ([english] if mode in ("english", "both") else [])
                if any(subs):
                    ly += 3
                for sub in subs:
                    if not sub:
                        continue
                    slay = QTextLayout(sub, sf)
                    slay.setTextOption(opt)
                    slay.beginLayout()
                    while True:
                        line = slay.createLine()
                        if not line.isValid():
                            break
                        line.setLineWidth(width)
                        e.subs.append((sub[line.textStart():line.textStart() + line.textLength()],
                                       ly, line.ascent()))
                        ly += line.height()
                    slay.endLayout()
                e.h = ly
            out.append(e)
            y += e.h + self._gap()
        self._entries = out
        self._times = [e.t for e in out]
        self._content_h = y
        self._emph = [0.0] * len(out)
        if time.monotonic() >= self._user_until:      # new layout: snap to the current line
            self._jump = False
            self._scroll = self._target()

    def _anchor(self) -> float:
        return self.height() * 0.3

    def _pos(self) -> float:
        return self.state.lyric_pos()

    def _current(self) -> int:
        if not self._synced() or not self._entries:
            return -1
        return bisect.bisect_right(self._times, self._pos()) - 1

    def _next_time(self, i: int) -> float:
        if i + 1 < len(self._entries):
            return self._entries[i + 1].t
        return self._entries[i].t + 6.0

    def _target(self) -> float:
        if not self._entries:
            return -self._anchor()
        e = self._entries[max(0, self._current())]
        return e.y + e.first_h / 2 - self._anchor()

    def _clamp(self, v: float) -> float:
        lo = -self._anchor()
        return max(lo, min(v, max(lo, self._content_h - self._anchor())))

    def _sweep(self, i: int) -> float:
        """How much of line i has been sung, 0..1 (lines only carry a start time,
        so the sweep runs at a singing-like pace and never past the next line)."""
        e = self._entries[i]
        span = self._next_time(i) - e.t
        dur = min(max(0.6, span - 0.2), max(1.1, 0.075 * len(e.text)))
        return max(0.0, min(1.0, (self._pos() - e.t) / dur))

    def resizeEvent(self, e):
        self._key = None                              # re-wrap the lines for the new width

    # ---- animation ---- #
    def showEvent(self, e):
        self._jump = True
        self._last = time.monotonic()
        self.timer.start(16)

    def hideEvent(self, e):
        self.timer.stop()

    def _tick(self):
        now = time.monotonic()
        dt = min(0.1, now - self._last)
        self._last = now
        if not self.state.media.get("active"):
            return
        if self.state.lyrics_status == "loading":
            self.update()                                  # the waiting dots pulse
            return
        self._build()
        if not self._entries:
            return
        dirty = False
        if self._synced() and now >= self._user_until:
            target = self._target()
            if self._jump:
                self._scroll, self._jump = target, False
                dirty = True
            elif abs(target - self._scroll) > 0.3:
                self._scroll += (target - self._scroll) * (1 - math.exp(-dt * 7.0))
                dirty = True
        cur = self._current()
        k = 1 - math.exp(-dt * 10)
        for i, v in enumerate(self._emph):
            goal = 1.0 if i == cur else 0.0
            if v != goal:
                self._emph[i] = goal if abs(goal - v) < 0.004 else v + (goal - v) * k
                dirty = True
        if cur >= 0 and self.state.media.get("playing"):
            e = self._entries[cur]
            if not e.text or self._sweep(cur) < 1.0:
                dirty = True                  # the sweep / dots are moving
        if dirty:
            self.update()

    # ---- mouse ---- #
    def wheelEvent(self, e):
        if not self._entries:
            return
        self._scroll = self._clamp(self._scroll - e.angleDelta().y() / 120 * 64)
        self._user_until = time.monotonic() + (FOLLOW_AFTER if self._synced() else 1e9)
        self._update_hover(e.position())
        self.update()

    def _line_at(self, pos: QPointF) -> int:
        for i, e in enumerate(self._entries):
            top = e.y - self._scroll - self._gap() / 2
            if e.text and top <= pos.y() < top + e.h + self._gap():
                return i
        return -1

    def _update_hover(self, pos: QPointF):
        i = self._line_at(pos) if (self.clickable and self._synced()) else -1
        if i != self._hover:
            self._hover = i
            self.setCursor(Qt.CursorShape.PointingHandCursor if i >= 0
                           else Qt.CursorShape.ArrowCursor)
            self.update()

    def mouseMoveEvent(self, e):
        self._update_hover(e.position())

    def leaveEvent(self, e):
        if self._hover != -1:
            self._hover = -1
            self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self._hover >= 0:
            self._user_until = 0.0
            self.line_clicked.emit(self._entries[self._hover].t)
            return
        super().mousePressEvent(e)

    # ---- painting ---- #
    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        m = self.state.media
        if not m.get("active"):
            self._message(p, "Nothing playing", "Play a song to see its lyrics here")
            return
        status = self.state.lyrics_status
        if status == "loading":
            self._message(p, "Looking for lyrics", "", dots=True)
            return
        self._build()
        if status == "missing" or not self._entries:
            self._message(p, "No lyrics for this song", "Couldn't find them on LRCLIB")
            return
        synced = self._synced()
        cur = self._current()
        f = self._font()
        p.setFont(f)
        hgt = self.height()
        for i, e in enumerate(self._entries):
            top = e.y - self._scroll
            if top + e.h < -8 or top > hgt + 8:
                continue
            fade = _smooth((top + e.first_h / 2) / EDGE_FADE) * _smooth((hgt - top - e.h / 2) / EDGE_FADE)
            if fade <= 0.01:
                continue
            p.setOpacity(fade)
            if not e.text:
                if synced and self._emph[i] > 0.01:
                    self._dots(p, top, i)
                continue
            if not synced:
                self._draw_rows(p, e, top, SUNG, SUNG, 1.0)
                continue
            if i == cur:
                done = self._sweep(i)
                lit = _mix(SUNG, LIT, self._emph[i])
                self._draw_rows(p, e, top, lit, UPCOMING, done)
            elif i < cur:
                self._draw_rows(p, e, top, _mix(SUNG, LIT, self._emph[i]), SUNG, 1.0)
            else:
                base = UPCOMING
                if i == self._hover:
                    base = QColor(255, 255, 255, 150)
                self._draw_rows(p, e, top, base, base, 0.0 if i != self._hover else 1.0)
        p.setOpacity(1.0)

    def _draw_rows(self, p: QPainter, e: _Entry, top: float, lit: QColor, dim: QColor,
                   done: float):
        total = sum(r[3] for r in e.rows) or 1.0
        filled = done * total
        acc = 0.0
        for start, length, ry, rw, asc in e.rows:
            text = e.text[start:start + length]
            base = QPointF(0, top + ry + asc)
            fill = max(0.0, min(rw, filled - acc))
            acc += rw
            if lit == dim or fill >= rw - 0.01:
                p.setPen(lit)
            elif fill <= 0.0:
                p.setPen(dim)
            else:
                g = QLinearGradient(fill - SOFT / 2, 0, fill + SOFT / 2, 0)
                g.setColorAt(0, lit)
                g.setColorAt(1, dim)
                p.setPen(QPen(QBrush(g), 1))
            p.drawText(base, text)
        if e.subs:
            col = QColor(lit if done > 0.0 else dim)
            col.setAlphaF(col.alphaF() * 0.78)
            p.setPen(col)
            p.setFont(self._sub_font())
            for text, sy, asc in e.subs:
                p.drawText(QPointF(0, top + sy + asc), text)
            p.setFont(self._font())

    def _dots(self, p: QPainter, top: float, i: int):
        """Three dots that light up one by one through an instrumental break."""
        e = self._entries[i]
        span = max(0.5, self._next_time(i) - e.t)
        frac = max(0.0, min(1.0, (self._pos() - e.t) / span))
        breathe = 1.0 + 0.12 * math.sin(time.monotonic() * 2 * math.pi * 0.8)
        out = _smooth((frac - 0.92) / 0.08)              # shrink away just before the line
        cy = top + DOTS_H / 2
        p.setPen(Qt.PenStyle.NoPen)
        for k in range(3):
            lit = _smooth(frac * 3 - k)
            p.setBrush(_mix(UPCOMING, LIT, lit))
            r = 5.0 * breathe * (1 - out) * (0.6 + 0.4 * self._emph[i])
            p.drawEllipse(QPointF(7 + k * 19, cy), r, r)

    def _message(self, p: QPainter, title: str, sub: str, dots: bool = False):
        y = self.height() * 0.36
        p.setPen(QColor(255, 255, 255, 235))
        p.setFont(T.ui_font(18, QFont.Weight.Bold, display=True))
        p.drawText(QRectF(0, y, self.width(), 30), Qt.AlignmentFlag.AlignVCenter, title)
        if dots:
            t = time.monotonic()
            fm = QFontMetricsF(p.font())
            x = fm.horizontalAdvance(title) + 10
            p.setPen(Qt.PenStyle.NoPen)
            for k in range(3):
                a = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(t * 5 - k * 0.8))
                p.setBrush(QColor(255, 255, 255, int(255 * a)))
                p.drawEllipse(QPointF(x + k * 11, y + 20), 3, 3)
        if sub:
            p.setPen(QColor(255, 255, 255, 150))
            p.setFont(T.ui_font(10))
            p.drawText(QRectF(0, y + 32, self.width(), 22), Qt.AlignmentFlag.AlignVCenter, sub)


class LyricsPage(QWidget):
    """The island's Lyrics tab: album-coloured card, lyrics, and a slim player bar."""

    def __init__(self, state, media_service, parent=None):
        super().__init__(parent)
        from .island import IconButton           # (island imports this module lazily)
        self.state = state
        self.media = media_service
        self.lyrics = LyricsView(state, self)
        self.lyrics.line_clicked.connect(self._line_clicked)
        self.prev_btn = IconButton(T.ICON_PREV, 30, 10, self)
        self.play_btn = IconButton(T.ICON_PLAY, 34, 11, self)
        self.play_btn.filled = True
        self.next_btn = IconButton(T.ICON_NEXT, 30, 10, self)
        self.prev_btn.clicked.connect(media_service.previous)
        self.play_btn.clicked.connect(media_service.play_pause)
        self.next_btn.clicked.connect(media_service.next)
        # ♥ marks the artist as a favorite (the eyes get excited when they play)
        self.fav_btn = IconButton("", 30, 11, self)
        self.fav_btn.clicked.connect(self._toggle_favorite)
        self.extra_chip = ExtraChip(state, self)
        self.extra_chip.hide()
        state.lyrics_extra_changed.connect(self._sync_chip)
        state.lyrics_changed.connect(self._sync_chip)
        self._art_px = None
        self._art_key = None
        self._bar_hover = False
        self.setMouseTracking(True)
        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.update(self._bottom_rect().toRect()))
        state.media_changed.connect(self._on_media)
        state.palette_changed.connect(self.update)
        self._on_media()

    # ---- state ---- #
    def _source(self) -> str:
        return self.state.media.get("source", "system")

    def _controllable(self) -> bool:
        return bool(self.state.media.get("active")) and self._source() == "system"

    def _seekable(self) -> bool:
        return self._controllable() and bool(self.state.media.get("can_seek"))

    def _syncable(self) -> bool:
        return bool(self.state.media.get("active")) and self._source() in ("discord", "recognized")

    def _on_media(self):
        ctl = self._controllable()
        for b in (self.prev_btn, self.play_btn, self.next_btn):
            b.setVisible(ctl)
        self.play_btn.glyph = T.ICON_PAUSE if self.state.media.get("playing") else T.ICON_PLAY
        self.play_btn.update()
        self._sync_favorite()
        self.resizeEvent(None)
        self.lyrics.clickable = self._seekable() or self._syncable()
        self.update()

    def _sync_chip(self):
        """Show the romaji/English switch only for Japanese songs."""
        self.extra_chip.setVisible(bool(self.state.lyrics_extra) or
                                   (self.state.config.get("lyrics_extra") == "off"
                                    and self._japanese()))
        self.extra_chip.refresh()
        self.resizeEvent(None)
        self.update()

    def _japanese(self) -> bool:
        from .translate import is_japanese_song
        s = self.state
        lines = [t for _, t in s.lyrics] if s.lyrics else list(s.lyrics_plain or [])
        return s.lyrics_status == "ok" and is_japanese_song(lines)

    # ---- favorites ---- #
    def _is_fav(self) -> bool:
        from .personal import is_favorite
        return is_favorite(self.state.media.get("artist", ""),
                           self.state.config.get("favorite_artists"))

    def _sync_favorite(self):
        artist = self.state.media.get("artist") or ""
        self.fav_btn.setVisible(bool(self.state.media.get("active") and artist
                                    and not self.state.media.get("unknown")))
        fav = self._is_fav()
        self.fav_btn.glyph = "" if fav else ""      # filled / outline heart
        self.fav_btn.color = QColor("#FF6FA8") if fav else None
        self.fav_btn.setToolTip(f"Remove {artist} from favorites" if fav
                                else f"Add {artist} to favorite artists")
        self.fav_btn.update()

    def _toggle_favorite(self):
        from .personal import is_favorite
        artist = (self.state.media.get("artist") or "").strip()
        if not artist:
            return
        favs = list(self.state.config.get("favorite_artists") or [])
        if self._is_fav():
            favs = [f for f in favs if not is_favorite(artist, [f])]
        else:
            favs.append(artist)
        win = self.window()
        setter = getattr(win, "option_callback", None)
        if setter:
            setter("favorite_artists", favs)
        else:
            self.state.config.set("favorite_artists", favs)
        self._sync_favorite()
        if not self._is_fav():
            return
        if hasattr(win, "eyes"):
            win.eyes.react("excited")

    def _line_clicked(self, t: float):
        if self._seekable():
            self.media.seek(t)
            self.state.nudge_position(t)
        elif self._syncable():
            # "this line is being sung now": shift the lyrics to match
            self.state.lyrics_offset = t - self.state.media_position() - 0.3 + 0.05

    # ---- layout ---- #
    BAR_H = 58

    def _bottom_rect(self) -> QRectF:
        return QRectF(0, self.height() - self.BAR_H - 8, self.width(), self.BAR_H + 8)

    def _progress_rect(self) -> QRectF:
        return QRectF(18, self.height() - self.BAR_H - 2, self.width() - 36, 3)

    def resizeEvent(self, e):
        w, h = self.width(), self.height()
        self.lyrics.setGeometry(26, 16, w - 52, h - 16 - self.BAR_H - 10)
        cy = h - self.BAR_H / 2 + 2
        self.next_btn.move(int(w - 16 - 30), int(cy - 15))
        self.play_btn.move(int(w - 16 - 30 - 6 - 34), int(cy - 17))
        self.prev_btn.move(int(w - 16 - 30 - 6 - 34 - 6 - 30), int(cy - 15))
        right = self.prev_btn.x() - 12 if not self.prev_btn.isHidden() else w - 16
        self.fav_btn.move(int(right - 30), int(cy - 15))
        right = (self.fav_btn.x() if not self.fav_btn.isHidden() else right + 30) - 8
        self.extra_chip.move(int(right - self.extra_chip.width()), int(cy - self.extra_chip.height() / 2))

    def showEvent(self, e):
        self.timer.start(500)

    def hideEvent(self, e):
        self.timer.stop()

    # ---- mouse: click the progress bar to seek ---- #
    def _bar_hit(self, pos) -> bool:
        return (self._seekable() and float(self.state.media.get("duration") or 0) > 0
                and self._progress_rect().adjusted(0, -8, 0, 8).contains(pos))

    def mouseMoveEvent(self, e):
        hover = self._bar_hit(e.position())
        if hover != self._bar_hover:
            self._bar_hover = hover
            self.setCursor(Qt.CursorShape.PointingHandCursor if hover else Qt.CursorShape.ArrowCursor)
            self.update(self._bottom_rect().toRect())

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self._bar_hit(e.position()):
            bar = self._progress_rect()
            frac = max(0.0, min(1.0, (e.position().x() - bar.left()) / bar.width()))
            t = frac * float(self.state.media.get("duration") or 0)
            self.media.seek(t)
            self.state.nudge_position(t)
            return
        super().mousePressEvent(e)

    # ---- painting ---- #
    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect())
        c1, c2 = self.state.colors
        if not self.state.media.get("active"):
            base, end = QColor(255, 255, 255, 16), QColor(255, 255, 255, 10)
        else:
            base, end = card_color(c1), card_color(c2).darker(118)
        g = QLinearGradient(0, 0, r.width(), r.height())
        g.setColorAt(0, base)
        g.setColorAt(1, end)
        path = QPainterPath()
        path.addRoundedRect(r, 18, 18)
        p.fillPath(path, g)

        m = self.state.media
        if not m.get("active"):
            return
        # progress line
        bar = self._progress_rect()
        dur = float(m.get("duration") or 0)
        if dur > 0:
            pos = self.state.media_position()
            frac = max(0.0, min(1.0, pos / dur))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 60))
            p.drawRoundedRect(bar, 1.5, 1.5)
            p.setBrush(QColor(255, 255, 255, 235))
            p.drawRoundedRect(QRectF(bar.x(), bar.y(), max(3.0, bar.width() * frac), 3), 1.5, 1.5)
            if self._bar_hover:
                p.drawEllipse(QPointF(bar.x() + bar.width() * frac, bar.center().y()), 5, 5)

        # slim player row: cover, title, artist
        size = 36
        ax, ay = 18, self.height() - self.BAR_H / 2 + 2 - size / 2
        if self.state.art is not None:
            key = (id(self.state.art), self.devicePixelRatioF())
            if key != self._art_key:
                self._art_key = key
                self._art_px = T.rounded_pixmap(self.state.art, size, 7, self.devicePixelRatioF())
            p.drawPixmap(QPointF(ax, ay), self._art_px)
        else:
            p.setBrush(QColor(0, 0, 0, 50))
            p.drawRoundedRect(QRectF(ax, ay, size, size), 7, 7)
            p.setPen(QColor(255, 255, 255, 160))
            p.setFont(T.icon_font(13))
            p.drawText(QRectF(ax, ay, size, size), Qt.AlignmentFlag.AlignCenter, T.ICON_MUSIC)
        from .island import elide
        tx = ax + size + 12
        right = (self.extra_chip.x() if not self.extra_chip.isHidden() else
                 self.fav_btn.x() if not self.fav_btn.isHidden() else
                 self.prev_btn.x() if not self.prev_btn.isHidden() else self.width() - 4) - 14
        tw = max(40.0, right - tx)
        f1 = T.ui_font(9.5, QFont.Weight.DemiBold)
        f2 = T.ui_font(8.5)
        p.setPen(QColor(255, 255, 255))
        p.setFont(f1)
        p.drawText(QRectF(tx, ay - 1, tw, 20), Qt.AlignmentFlag.AlignVCenter,
                   elide(m.get("title") or "Unknown title", f1, tw))
        sub = m.get("artist") or ""
        label = self.state.source_label()
        if label:
            sub = f"{sub} · {label}" if sub else label
        p.setPen(QColor(255, 255, 255, 175))
        p.setFont(f2)
        p.drawText(QRectF(tx, ay + 18, tw, 18), Qt.AlignmentFlag.AlignVCenter, elide(sub, f2, tw))
