"""Little eyes that give the idle island some life.

They follow the cursor, blink at random (sometimes twice), glance around and
make tiny movements when you sit still, squint happily (^ ^) while you hover
the island, get sleepy when you're away and fall asleep with a floating "z".
Moving the mouse wakes them with a blink.
"""
from __future__ import annotations

import math
import random
import time

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen

from . import theme as T

EYE_W, EYE_H, GAP = 6.5, 10.0, 17.0      # at scale 1 (gap = centre to centre)
LOOK_X, LOOK_Y = 3.4, 2.4                # how far the eyes can move
FOLLOW_NEAR = 520.0                      # px: follow the cursor closely within this distance
SLEEPY_AFTER = 60.0                      # s without mouse movement
SLEEP_AFTER = 180.0
NIGHT_SLEEPY, NIGHT_SLEEP = 20.0, 60.0   # 23:00-06:00: they tire much sooner


def _approach(cur: float, target: float, rate: float, dt: float) -> float:
    return target + (cur - target) * math.exp(-rate * dt)


class Eyes:
    def __init__(self):
        now = time.monotonic()
        self.look = QPointF(0, 0)        # current offset, -1..1
        self.open = 1.0                  # 0 closed .. 1 open (lids)
        self.happy = 0.0                 # 0..1, ^ ^ squint
        self.sleep = 0.0                 # 0 awake .. 1 asleep
        self._blink_t = -1.0             # time into the current blink, <0 = none
        self._next_blink = now + random.uniform(1.5, 4.0)
        self._double = False
        self._last_cursor = None
        self._last_move = now
        self._glance = None              # (target QPointF, until)
        self._next_glance = now + random.uniform(6, 12)
        self._jitter = QPointF(0, 0)
        self._next_jitter = now + 1.0
        self._prev = now
        self.worried = False             # something is overdue: worried brows
        self._react = None               # ("wink" | "happy", until)

    # ---- state ---- #
    def step(self, cursor: QPointF, eye_center: QPointF, hovering: bool) -> None:
        now = time.monotonic()
        dt = min(0.1, now - self._prev)
        self._prev = now

        moved = self._last_cursor is None or (cursor - self._last_cursor).manhattanLength() > 1.5
        if moved:
            if now - self._last_move > NIGHT_SLEEPY and self.sleep > 0.3:   # waking: blink hello
                self._start_blink(now, double=True)
            self._last_move = now
            self._glance = None
        self._last_cursor = QPointF(cursor)
        idle_for = now - self._last_move
        hour = time.localtime().tm_hour
        night = hour >= 23 or hour < 6
        sleepy_after, sleep_after = (NIGHT_SLEEPY, NIGHT_SLEEP) if night else (SLEEPY_AFTER, SLEEP_AFTER)
        if self._react is not None and now > self._react[1]:
            self._react = None

        # sleepiness
        if idle_for > sleep_after:
            sleep_target = 1.0
        elif idle_for > sleepy_after:
            sleep_target = 0.45
        else:
            sleep_target = 0.0
        self.sleep = _approach(self.sleep, sleep_target, 1.2 if sleep_target else 8.0, dt)
        glad = (hovering and self.sleep < 0.3) or (self._react is not None and self._react[0] == "happy")
        self.happy = _approach(self.happy, 1.0 if glad else 0.0, 10.0, dt)

        # where to look: the cursor, or a glance around when it's been still
        d = cursor - eye_center
        dist = math.hypot(d.x(), d.y())
        if dist > 0.5:
            # near the top of the screen they track the cursor; further away they
            # mostly look ahead, with just a hint toward it
            near = 1.0 - min(1.0, max(0.0, (dist - FOLLOW_NEAR) / 250.0))
            k = (min(1.0, dist / 220.0) * (0.25 + 0.75 * near)) / dist
            target = QPointF(d.x() * k, d.y() * k)
        else:
            target = QPointF(0, 0)
        if 6.0 < idle_for < sleepy_after:
            if self._glance is None and now > self._next_glance:
                self._glance = (QPointF(random.choice((-1, 1)) * random.uniform(0.6, 1.0),
                                        random.uniform(-0.3, 0.5)), now + random.uniform(0.8, 1.6))
                self._next_glance = now + random.uniform(4, 9)
            if self._glance is not None:
                if now < self._glance[1]:
                    target = self._glance[0]
                else:
                    self._glance = None
        if self.sleep > 0.6:
            target = QPointF(0, 0.35)                          # head down, dozing
        # tiny saccades so they never look frozen
        if now > self._next_jitter:
            self._jitter = QPointF(random.uniform(-0.12, 0.12), random.uniform(-0.1, 0.1))
            self._next_jitter = now + random.uniform(0.6, 2.2)
        target += self._jitter
        rate = 14.0 if self._glance is None else 9.0
        self.look = QPointF(_approach(self.look.x(), target.x(), rate, dt),
                            _approach(self.look.y(), target.y(), rate, dt))

        # blinking
        if self._blink_t < 0 and now > self._next_blink and self.sleep < 0.9:
            self._start_blink(now, double=random.random() < 0.18)
        lids = 1.0
        if self._blink_t >= 0:
            self._blink_t += dt
            dur = 0.2
            t = self._blink_t / dur
            if t >= 1.0:
                if self._double:                               # second blink right away
                    self._double = False
                    self._blink_t = 0.0
                else:
                    self._blink_t = -1.0
                    gap = random.uniform(2.2, 6.0) * (2.2 if self.sleep > 0.3 else 1.0)
                    self._next_blink = now + gap
            elif t < 0.38:
                lids = 1.0 - t / 0.38                          # closing
            elif t < 0.62:
                lids = 0.0                                     # shut for a frame or two
            else:
                lids = (t - 0.62) / 0.38                       # opening
        self.open = lids * (1.0 - 0.5 * min(1.0, self.sleep / 0.45))   # heavy lids when sleepy

    def key(self):
        """What the eyes look like now, rounded below a visible change: same key, no repaint."""
        if self._react is not None:
            return time.monotonic()                 # reactions animate on their own: always draw
        return (round(self.look.x(), 2), round(self.look.y(), 2), round(self.open, 2),
                round(self.sleep, 2), round(self.happy, 2))

    def react(self, kind: str):
        """'wink', 'happy' or 'blink' (e.g. a task done, focus finished, music stopped)."""
        now = time.monotonic()
        self._last_move = now                         # wake up for it
        self.sleep = min(self.sleep, 0.2)
        if kind == "blink":
            self._start_blink(now, double=True)
        else:
            self._react = (kind, now + {"wink": 0.6, "excited": 2.6}.get(kind, 1.6))

    def _start_blink(self, now: float, double: bool = False):
        self._blink_t = 0.0
        self._double = double

    @property
    def asleep(self) -> bool:
        return self.sleep > 0.75

    # ---- drawing ---- #
    def paint(self, p: QPainter, center: QPointF, scale: float, alpha: float,
              color: QColor | None = None, mood: str | None = None) -> None:
        """`mood` forces a look ("happy" or "excited"), e.g. inside a notification."""
        if alpha <= 0.01:
            return
        col = QColor(color or T.TEXT)
        if mood is None and self._react is not None and self._react[0] == "excited":
            mood = "excited"
        if mood == "excited":
            self._paint_excited(p, center, scale, alpha, col)
            return
        p.save()
        p.setOpacity(p.opacity() * alpha)
        s = scale
        off = QPointF(self.look.x() * LOOK_X * s, self.look.y() * LOOK_Y * s)
        if mood == "happy":
            for side in (-1, 1):
                self._arc(p, QPointF(center.x() + side * GAP * s / 2, center.y()), s, col, down=False)
            p.restore()
            return
        for side in (-1, 1):
            c = QPointF(center.x() + side * GAP * s / 2, center.y()) + off
            winking = self._react is not None and self._react[0] == "wink" and side < 0
            if self.asleep:
                self._arc(p, c, s, col, down=True)               # closed: ‿
            elif winking:
                self._arc(p, c, s, col, down=False)              # one eye: ^
            elif self.happy > 0.5:
                self._arc(p, c, s, col, down=False)              # happy: ∩
            else:
                w = EYE_W * s
                h = max(w * 0.35, EYE_H * s * max(0.08, self.open) * (1 - 0.35 * self.happy))
                glow = QColor(col)
                glow.setAlphaF(0.16)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(glow)
                p.drawRoundedRect(QRectF(c.x() - w / 2 - 1.6, c.y() - h / 2 - 1.6, w + 3.2, h + 3.2),
                                  w / 2 + 1.6, w / 2 + 1.6)
                p.setBrush(col)
                p.drawRoundedRect(QRectF(c.x() - w / 2, c.y() - h / 2, w, h), w / 2, w / 2)
        if self.worried and not self.asleep and self.happy < 0.5:
            self._brows(p, center + off, s, col)
        if self.asleep:
            self._zzz(p, center + QPointF(GAP * s * 0.9, -EYE_H * s * 0.2), s, col)
        p.restore()

    def _paint_excited(self, p: QPainter, center: QPointF, s: float, alpha: float, col: QColor):
        """Sparkly star eyes with a little hop: a favorite song is on."""
        t = time.monotonic()
        hop = -abs(math.sin(t * math.pi * 2.2)) * 2.6 * s
        p.save()
        p.setOpacity(p.opacity() * alpha)
        p.setPen(Qt.PenStyle.NoPen)
        for side in (-1, 1):
            c = QPointF(center.x() + side * GAP * s / 2, center.y() + hop)
            pulse = 1.0 + 0.12 * math.sin(t * 9 + side)
            glow = QColor(col)
            glow.setAlphaF(0.18)
            p.setBrush(glow)
            p.drawEllipse(c, 6.2 * s * pulse, 6.2 * s * pulse)
            p.setBrush(col)
            p.drawPath(self._star(c, 5.6 * s * pulse, 1.5 * s * pulse))
        # tiny sparkles that twinkle around the eyes
        for k, (dx, dy) in enumerate(((-1.35, -0.9), (1.4, -1.0), (1.55, 0.7), (-1.5, 0.8))):
            tw = 0.5 + 0.5 * math.sin(t * 6 + k * 1.7)
            if tw < 0.15:
                continue
            sp = QColor(col)
            sp.setAlphaF(0.85 * tw)
            p.setBrush(sp)
            at = QPointF(center.x() + dx * GAP * s * 0.75, center.y() + hop + dy * EYE_H * s * 0.7)
            p.drawPath(self._star(at, 2.4 * s * tw, 0.6 * s))
        p.restore()

    @staticmethod
    def _star(c: QPointF, outer: float, inner: float) -> QPainterPath:
        path = QPainterPath()
        for i in range(8):
            r = outer if i % 2 == 0 else inner
            a = math.pi / 4 * i - math.pi / 2
            pt = QPointF(c.x() + r * math.cos(a), c.y() + r * math.sin(a))
            if i == 0:
                path.moveTo(pt)
            else:
                path.lineTo(pt)
        path.closeSubpath()
        return path

    def _brows(self, p: QPainter, center: QPointF, s: float, col: QColor):
        """Little slanted brows (inner ends raised): looks worried."""
        c = QColor(col)
        c.setAlphaF(0.75)
        pen = QPen(c, max(1.1, 1.5 * s))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        y = center.y() - EYE_H * s * 0.5 - 3.2 * s
        for side in (-1, 1):
            cx = center.x() + side * GAP * s / 2
            outer = QPointF(cx + side * EYE_W * s * 0.75, y + 1.0 * s)
            inner = QPointF(cx - side * EYE_W * s * 0.35, y - 1.6 * s)
            p.drawLine(outer, inner)

    def _arc(self, p: QPainter, c: QPointF, s: float, col: QColor, down: bool):
        w, h = EYE_W * s * 1.25, EYE_H * s * 0.38
        path = QPainterPath()
        if down:      # ‿ closed / sleeping
            path.moveTo(c.x() - w / 2, c.y() - h / 2)
            path.quadTo(c.x(), c.y() + h, c.x() + w / 2, c.y() - h / 2)
        else:         # ∩ happy
            path.moveTo(c.x() - w / 2, c.y() + h / 2)
            path.quadTo(c.x(), c.y() - h * 1.1, c.x() + w / 2, c.y() + h / 2)
        pen = QPen(col, max(1.4, 2.1 * s))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

    def _zzz(self, p: QPainter, at: QPointF, s: float, col: QColor):
        t = (time.monotonic() % 2.4) / 2.4                       # float up and fade
        c = QColor(col)
        c.setAlphaF(0.75 * math.sin(t * math.pi))
        p.setPen(c)
        p.setFont(T.ui_font(8 * max(0.85, s), QFont.Weight.Bold))
        p.drawText(QPointF(at.x() + 2 * t * s, at.y() - 5 * t * s), "z")
