"""Audio visualizers (separate windows, same app).

Two kinds, which can run together:
- "taskbar": thin bars rise from the top edge of the Windows taskbar, across
  the screen, mirrored around the centre (bass in the middle) and fading out
  at both ends. Follows an auto-hide taskbar. Always click-through.
- "widget": a Windows 11-style glass card matching the island (same frosted
  blur, tint, hairline border), with the song on top and bars below.
  Draggable while unlocked.
"""
from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes

import numpy as np
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QCursor, QFont, QFontMetricsF, QLinearGradient, QPainter,
                           QPainterPath, QPen)
from PySide6.QtWidgets import QApplication, QWidget

from . import glass
from . import theme as T

# widget card
W, H = 360, 168
MARGIN = 10                # room around the card (inside the window)
RADIUS = 16
INNER = 16                 # card padding
ART = 40
BARS_TOP = 74              # bars area inside the card

# taskbar strip
TB_H = 56
TB_MAX = 44
TB_SLOT = 11.0
TB_EDGE_FADE = 0.22

_user32 = ctypes.windll.user32 if sys.platform == "win32" else None


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    return QColor.fromRgbF(a.redF() + (b.redF() - a.redF()) * t,
                           a.greenF() + (b.greenF() - a.greenF()) * t,
                           a.blueF() + (b.blueF() - a.blueF()) * t, 1.0)


def _smoothstep(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3 - 2 * x)


class Visualizer(QWidget):
    moved = Signal(QPoint)

    def __init__(self, state, audio, mode: str = "widget"):
        super().__init__(None)
        self.state = state
        self.cfg = state.config
        self.audio = audio
        self.mode = mode
        self.setWindowTitle("Personal UI Visualizer" + (" (taskbar)" if self.taskbar else ""))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        self.levels = np.zeros(self._bands(), dtype=np.float32)
        self.peak = 0.25
        self.energy = 0.0
        self._colors = list(state.colors)
        self._target = list(state.colors)
        self._hover = False
        self._drag = None
        self._backdrop = None
        self._blur_key = None
        self._blur_refresh = 0

        state.palette_changed.connect(self._on_palette)
        state.media_changed.connect(self.update)
        screen = QApplication.primaryScreen()
        screen.availableGeometryChanged.connect(lambda *_: self._place())
        screen.geometryChanged.connect(lambda *_: self._place())

        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self._tick)
        self._last_tick = None             # the timer starts in showEvent (hidden = no work)

        self.apply_flags()
        self._place(use_saved=True)

    @property
    def taskbar(self) -> bool:
        return self.mode == "taskbar"

    # ---- placement ---- #
    def _taskbar_top(self) -> int | None:
        """Top edge of a bottom taskbar right now (logical px), following an
        auto-hide taskbar as it slides in and out. None if not found."""
        if _user32 is None:
            return None
        try:
            hwnd = _user32.FindWindowW("Shell_TrayWnd", None)
            if not hwnd or not _user32.IsWindowVisible(hwnd):
                return None
            r = wintypes.RECT()
            _user32.GetWindowRect(hwnd, ctypes.byref(r))
        except Exception:
            return None
        screen = QApplication.primaryScreen()
        dpr = screen.devicePixelRatio()
        full = screen.geometry()
        top, left, right = r.top / dpr, r.left / dpr, r.right / dpr
        if right - left < full.width() * 0.5:           # side taskbar: ignore
            return None
        if top <= full.top() + full.height() * 0.5:     # top taskbar: ignore
            return None
        return int(round(top))

    def _taskbar_rect(self) -> QRect:
        screen = QApplication.primaryScreen()
        full, avail = screen.geometry(), screen.availableGeometry()
        top = self._taskbar_top()
        if top is not None:
            bottom = min(full.bottom() + 1, top)
        else:
            bottom = (avail.bottom() if avail.bottom() < full.bottom() else full.bottom()) + 1
        return QRect(full.left(), bottom - TB_H, full.width(), TB_H)

    def _place(self, use_saved: bool = True):
        if self.taskbar:
            r = self._taskbar_rect()
            self.setFixedSize(r.size())
            self.move(r.topLeft())
        else:
            self.setFixedSize(W + 2 * MARGIN, H + 2 * MARGIN)
            self.reset_position(use_saved=use_saved)

    def reset_position(self, use_saved: bool = False):
        if self.taskbar:
            self._place()
            return
        pos = self.cfg.get("visualizer_pos") if use_saved else None
        screen = QApplication.primaryScreen().geometry()
        if pos and screen.adjusted(-W + 40, 0, 0, 0).contains(QPoint(*pos)):
            self.move(*pos)
        else:
            # Default: under the date/time text on your wallpaper (left side).
            self.move(screen.left() + int(screen.width() * 0.038) - MARGIN,
                      screen.top() + int(screen.height() * 0.64))
        self._blur_key = None

    def set_bars(self, n: int):
        self.levels = np.zeros(self._bands(), dtype=np.float32)
        self.update()

    # ---- window behaviour ---- #
    def apply_flags(self):
        flags = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                 | Qt.WindowType.NoDropShadowWindowHint)
        flags |= (Qt.WindowType.WindowStaysOnTopHint if self.cfg.get("visualizer_on_top")
                  else Qt.WindowType.WindowStaysOnBottomHint)
        if self.taskbar or self.cfg.get("visualizer_locked"):
            flags |= Qt.WindowType.WindowTransparentForInput
        visible = self.isVisible()
        self._drop_backdrop()          # topmost-ness of the blur follows ours
        self.setWindowFlags(flags)
        if visible:
            self.show()

    def apply_look(self):
        """Blur / opacity changed in Settings."""
        self._blur_key = None
        if not self._blur_on():
            self._drop_backdrop()
        self.update()

    def _on_palette(self):
        self._target = list(self.state.colors)

    def _interval(self) -> int:
        # the thin taskbar bars look the same at 40 fps and cost far less
        return 25 if self.taskbar else 16

    def showEvent(self, e):
        self.timer.start(self._interval())
        self._blur_key = None

    def hideEvent(self, e):
        self.timer.stop()
        if self._backdrop is not None:
            self._backdrop.hide()

    # ---- glass (widget) ---- #
    def _blur_on(self) -> bool:
        return (not self.taskbar and sys.platform == "win32"
                and bool(self.cfg.get("island_blur", True)))

    def _drop_backdrop(self):
        if self._backdrop is not None:
            try:
                self._backdrop.destroy()
            except Exception:
                pass
            self._backdrop = None
        self._blur_key = None

    def _card(self) -> QRectF:
        return QRectF(MARGIN, MARGIN, W, H)

    def _update_blur(self):
        if not self._blur_on() or not self.isVisible():
            return
        pos = self.pos()
        self._blur_refresh += 1
        key = (pos.x(), pos.y())
        # re-assert the z-order now and then (other windows can shuffle it)
        if key == self._blur_key and self._blur_refresh % 120:
            return
        self._blur_key = key
        try:
            from .winblur import BlurBackdrop, shape_bands
            if self._backdrop is None:
                self._backdrop = BlurBackdrop(topmost=bool(self.cfg.get("visualizer_on_top")))
            c = self._card()
            rects = shape_bands(c.left(), c.top(), c.right(), c.bottom(), RADIUS, RADIUS,
                                self.devicePixelRatioF())
            self._backdrop.update(int(self.winId()), rects)
        except Exception:
            self._backdrop = None

    # ---- animation ---- #
    def _bands(self) -> int:
        if self.taskbar:
            return max(8, int(max(self.width(), 200) / TB_SLOT) // 2)
        return max(16, min(64, int(self.cfg.get("visualizer_bars", 48))))

    # ---- pause while hidden behind other windows ---- #
    def _own_rect_phys(self) -> tuple[int, int, int, int] | None:
        if _user32 is None:
            return None
        r = wintypes.RECT()
        if not _user32.GetWindowRect(wintypes.HWND(int(self.winId())), ctypes.byref(r)):
            return None
        return (r.left, r.top, r.right - r.left, r.bottom - r.top)

    def _check_covered(self) -> bool:
        """Only a desktop-level (not always-on-top) widget can be covered."""
        if self.cfg.get("visualizer_on_top"):
            return False
        now = time.monotonic()
        if now - getattr(self, "_cover_checked", 0.0) < 0.5:
            return getattr(self, "_covered", False)
        self._cover_checked = now
        rect = self._own_rect_phys()
        was = getattr(self, "_covered", False)
        try:
            from .occlusion import covered
            self._covered = bool(rect) and covered(rect, {int(self.winId())})
        except Exception:
            self._covered = False
        if self._covered != was:
            # covered: just check twice a second; visible again: full speed
            self.timer.setInterval(500 if self._covered else self._interval())
            self._last_tick = None
            if not self._covered:
                self.levels[:] = 0.0
        return self._covered

    def _tick(self):
        if self._check_covered():
            return
        n = self._bands()
        if self.levels.size != n:
            self.levels = np.zeros(n, dtype=np.float32)
        raw = self.audio.spectrum(n)
        # Auto-gain: follow the loudest band slowly so quiet songs still move.
        loud = float(raw.max()) if raw.size else 0.0
        self.peak = max(0.25, max(loud, self.peak * 0.995))
        target = np.clip(raw / self.peak, 0, 1) ** 1.4
        # frame-rate independent smoothing (tuned at 60 fps)
        now = time.monotonic()
        frames = 1.0 if self._last_tick is None else min(4.0, (now - self._last_tick) * 60)
        self._last_tick = now
        up, down = 1 - 0.5 ** frames, 1 - 0.89 ** frames
        rising = target > self.levels
        self.levels = np.where(rising, self.levels + (target - self.levels) * up,
                               self.levels + (target - self.levels) * down)
        e = float(self.levels.mean()) if self.levels.size else 0.0
        self.energy += (e - self.energy) * 0.15
        for i in range(2):
            self._colors[i] = _mix(self._colors[i], self._target[i], 0.06)

        if self.taskbar:
            # ride along with an auto-hide taskbar as it slides in/out
            r = self._taskbar_rect()
            if r.topLeft() != self.pos() or r.size() != self.size():
                self.setFixedSize(r.size())
                self.move(r.topLeft())
            # silent and already blank: skip the (full-width) repaint
            quiet = float(self.levels.max()) < 0.01 and self.energy < 0.02
            if quiet and getattr(self, "_blank", False):
                return
            self._blank = quiet
        else:
            self._hover = (not self.cfg.get("visualizer_locked")
                           and self.geometry().contains(QCursor.pos()))
            self._update_blur()
        self.update()

    # ---- painting ---- #
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.taskbar:
            self._paint_taskbar(p)
        else:
            self._paint_widget(p)

    def _paint_taskbar(self, p: QPainter):
        w, h = self.width(), self.height()
        if self.levels.size == 0 or float(self.levels.max()) < 0.01:
            return                                    # silent: nothing at all
        levels = np.concatenate([self.levels[::-1], self.levels])   # bass in the middle
        count = levels.size
        slot = w / count
        bw = max(2.0, slot * 0.42)
        x = (np.arange(count) + 0.5) * slot
        fade = _smoothstep(np.minimum(x, w - x) / (w * TB_EDGE_FADE))

        low, high = self._colors[0], self._colors[1]
        base = float(h)
        # one shared gradient (fixed to the strip's height); per-bar alpha via opacity
        g = QLinearGradient(QPointF(0, base - TB_MAX), QPointF(0, base))
        top = QColor(high)
        top.setAlphaF(0.55)
        g.setColorAt(0.0, top)
        g.setColorAt(1.0, low)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(g)
        p.setClipRect(QRectF(0, 0, w, base))
        heights = levels * TB_MAX
        alphas = fade * (0.35 + 0.65 * np.minimum(1.0, levels * 1.6))
        for i in np.nonzero((heights >= 1.0) & (alphas >= 0.02))[0]:
            bh = float(heights[i])
            p.setOpacity(float(alphas[i]))
            p.drawRoundedRect(QRectF(float(x[i]) - bw / 2, base - bh, bw, bh + bw), bw / 2, bw / 2)
        p.setOpacity(1.0)
        p.setClipping(False)

        glow = min(1.0, self.energy * 2.2)
        if glow > 0.02:
            gh = 10.0
            g = QLinearGradient(QPointF(0, base - gh), QPointF(0, base))
            c0 = QColor(low)
            c0.setAlphaF(0.0)
            c1 = QColor(low)
            c1.setAlphaF(0.32 * glow)
            g.setColorAt(0.0, c0)
            g.setColorAt(1.0, c1)
            p.setBrush(g)
            span = w * (0.5 + 0.25 * glow)
            p.drawRect(QRectF((w - span) / 2, base - gh, span, gh))

    def _paint_widget(self, p: QPainter):
        card = self._card()
        # glass: same tint as the island, over the blur
        bg = self.state.island_bg()
        bg.setAlphaF(max(0.3, min(1.0, float(self.cfg.get("island_opacity", 70)) / 100)))
        frost = self._blur_on() and glass.frosted(self.cfg)
        if frost:
            bg.setAlphaF(min(bg.alphaF(), glass.TINT))
        if not self._blur_on():
            bg.setAlphaF(min(1.0, bg.alphaF() + 0.12))   # no blur: a bit more solid
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(card, RADIUS, RADIUS)
        # album-coloured wash from the bottom, very subtle
        wash = QLinearGradient(QPointF(0, card.top()), QPointF(0, card.bottom()))
        c0 = QColor(self._colors[0])
        c0.setAlphaF(0.0)
        c1 = QColor(self._colors[0])
        c1.setAlphaF(0.10 + 0.10 * min(1.0, self.energy * 2))
        wash.setColorAt(0.35, c0)
        wash.setColorAt(1.0, c1)
        p.setBrush(wash)
        p.drawRoundedRect(card, RADIUS, RADIUS)
        if frost:
            shape = QPainterPath()
            shape.addRoundedRect(card, RADIUS, RADIUS)
            from .winblur import shape_bands
            glass.fill_gaps(p, shape, shape_bands(card.left(), card.top(), card.right(), card.bottom(),
                                                  RADIUS, RADIUS, self.devicePixelRatioF()),
                            self.devicePixelRatioF(), bg, bg.alphaF())
            glass.sheen(p, shape, card)
        # hairline border like Windows 11 flyouts (frosted: bright along the top)
        p.setPen(glass.rim_pen(card) if frost else QPen(QColor(255, 255, 255, 24), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(card.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS, RADIUS)

        # drag handle while unlocked + hovered
        if self._hover or self._drag is not None:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 70))
            p.drawRoundedRect(QRectF(card.center().x() - 16, card.top() + 6, 32, 4), 2, 2)

        # ---- header: art + title + artist ---- #
        m = self.state.media
        active = bool(m.get("active"))
        art = QRectF(card.left() + INNER, card.top() + INNER, ART, ART)
        if active and self.state.art is not None:
            if getattr(self, "_art_src", None) is not self.state.art:
                self._art_src = self.state.art
                self._art_px = T.rounded_pixmap(self.state.art, ART, 9, self.devicePixelRatioF())
            p.drawPixmap(art.topLeft(), self._art_px)
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 16))
            p.drawRoundedRect(art, 9, 9)
            p.setPen(T.TEXT_DIM)
            p.setFont(T.icon_font(13))
            p.drawText(art, Qt.AlignmentFlag.AlignCenter, T.ICON_MUSIC)

        tx = art.right() + 12
        tw = card.right() - INNER - tx
        title = m.get("title") if active else "Nothing playing"
        sub = (m.get("artist") or self.state.source_label()) if active else "Play something to see it move"
        f1 = T.ui_font(10.5, QFont.Weight.DemiBold)
        f2 = T.ui_font(8.8)
        p.setPen(T.TEXT)
        p.setFont(f1)
        p.drawText(QRectF(tx, art.top() + 1, tw, 20), Qt.AlignmentFlag.AlignVCenter,
                   QFontMetricsF(f1).elidedText(title or "", Qt.TextElideMode.ElideRight, tw))
        p.setPen(T.TEXT_DIM)
        p.setFont(f2)
        p.drawText(QRectF(tx, art.top() + 21, tw, 18), Qt.AlignmentFlag.AlignVCenter,
                   QFontMetricsF(f2).elidedText(sub or "", Qt.TextElideMode.ElideRight, tw))

        # ---- bars ---- #
        left = card.left() + INNER
        right = card.right() - INNER
        base = card.bottom() - INNER
        max_h = base - (card.top() + BARS_TOP)
        n = max(1, self.levels.size)
        slot = (right - left) / n
        bw = max(2.0, slot * 0.5)
        low, high = self._colors[0], self._colors[1]
        g = QLinearGradient(QPointF(0, base - max_h), QPointF(0, base))
        g.setColorAt(0.0, high)
        g.setColorAt(1.0, low)
        p.setPen(Qt.PenStyle.NoPen)
        for i, v in enumerate(self.levels):
            bh = max(bw, float(v) * max_h)
            x = left + i * slot + (slot - bw) / 2
            if float(v) < 0.02:
                p.setBrush(QColor(255, 255, 255, 34))      # resting dots
            else:
                p.setBrush(g)
            p.drawRoundedRect(QRectF(x, base - bh, bw, bh), bw / 2, bw / 2)

    # ---- dragging (widget, only while unlocked) ---- #
    def mousePressEvent(self, e):
        if not self.taskbar and e.button() == Qt.MouseButton.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            self.move(e.globalPosition().toPoint() - self._drag)
            self._update_blur()

    def mouseReleaseEvent(self, e):
        if self._drag is not None:
            self._drag = None
            self.moved.emit(self.pos())
