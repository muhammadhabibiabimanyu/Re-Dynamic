"""Water tab of the island: today's water as a filling ring, a Drink button,
your cup size, the reminder timer, the daily goal and the last 7 days."""
from __future__ import annotations

import re
from datetime import date

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QAbstractSpinBox, QButtonGroup, QGridLayout, QHBoxLayout, QLabel,
                               QPushButton, QSpinBox, QVBoxLayout, QWidget)

from . import theme as T
from .personal import litres
from .sounds import SOUNDS, play

WATER = QColor("#5CE1E6")
DIM = QColor(255, 255, 255, 120)
CARD = QColor(255, 255, 255, 14)

CUPS = (200, 250, 330, 500)               # ml

QSS = """
QLabel { color: rgba(255,255,255,140); }
QLabel#row { color: rgba(255,255,255,190); }
QLabel#hint { color: rgba(255,255,255,110); }
QPushButton#chip {
    background: rgba(255,255,255,14); color: rgba(255,255,255,175);
    border: none; border-radius: 11px; padding: 0 7px; min-height: 22px;
}
QPushButton#chip:hover { background: rgba(255,255,255,28); }
QPushButton#chip:checked { background: #5CE1E6; color: #0B0B10; }
QPushButton#step {
    background: rgba(255,255,255,14); color: #F5F5F7; border: none;
    border-radius: 11px; min-width: 24px; max-width: 24px; min-height: 22px;
}
QPushButton#step:hover { background: rgba(255,255,255,30); }
QPushButton#step:disabled, QSpinBox:disabled { color: rgba(255,255,255,60); }
QPushButton#drink {
    background: #5CE1E6; color: #0B0B10; border: none; border-radius: 17px;
    padding: 0 18px; min-height: 34px;
}
QPushButton#drink:hover { background: #7FEAEE; }
QPushButton#drink:pressed { background: #45C8CD; }
QPushButton#undo {
    background: transparent; color: rgba(255,255,255,130); border: none;
    border-radius: 12px; padding: 0 10px; min-height: 24px;
}
QPushButton#undo:hover { background: rgba(255,255,255,18); color: #F5F5F7; }
QPushButton#undo:disabled { color: rgba(255,255,255,50); }
QSpinBox {
    background: rgba(255,255,255,14); color: #F5F5F7; border: none;
    border-radius: 11px; padding: 0 8px; min-height: 22px;
    selection-background-color: rgba(92,225,230,90);
}
QSpinBox:hover { background: rgba(255,255,255,24); }
QSpinBox:focus { background: rgba(255,255,255,30); }
"""


def _minutes(secs: int) -> str:
    m = max(1, round(secs / 60))
    return f"{m // 60}h {m % 60}m" if m >= 60 else f"{m} min"


class Chips(QWidget):
    """A row of preset chips plus a spin box for any other value."""
    picked = Signal(int)

    def __init__(self, values, fmt, lo, hi, step, suffix, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        self.group = QButtonGroup(self)
        self.group.setExclusive(False)          # so no chip is lit for a custom value
        self.chips = {}
        for v in values:
            b = QPushButton(fmt(v), self)
            b.setObjectName("chip")
            b.setCheckable(True)
            b.setFont(T.ui_font(8.5, QFont.Weight.DemiBold))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, v=v: self._pick(v))
            lay.addWidget(b)
            self.chips[v] = b
        self.spin = QSpinBox(self)
        self.spin.setRange(lo, hi)
        self.spin.setSingleStep(step)
        self.spin.setSuffix(suffix)
        self.spin.setFont(T.ui_font(8.5))
        self.spin.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.spin.setFixedWidth(64)
        self.spin.setKeyboardTracking(False)
        self.spin.setToolTip("Any other value: type it or scroll")
        self.spin.valueChanged.connect(self._pick)
        lay.addWidget(self.spin)
        lay.addStretch(1)

    def set_value(self, v: int):
        for k, b in self.chips.items():
            b.setChecked(k == v)
        self.spin.blockSignals(True)
        self.spin.setValue(v)
        self.spin.blockSignals(False)

    def _pick(self, v: int):
        self.set_value(v)
        self.picked.emit(v)


def fmt_interval(m: int) -> str:
    """45 -> '45 min', 90 -> '1h 30m', 120 -> '2h'."""
    if m < 60:
        return f"{m} min"
    return f"{m // 60}h {m % 60}m" if m % 60 else f"{m // 60}h"


def parse_interval(text: str) -> int | None:
    """'45', '45m', '1h30', '1h 30m', '1:30', '1.5h', '2 jam' -> minutes."""
    t = text.strip().lower().replace("min", "m").replace("jam", "h").replace("menit", "m")
    if not t:
        return None
    if m := re.fullmatch(r"(\d+):(\d{1,2})", t):
        return int(m[1]) * 60 + int(m[2])
    if m := re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*h(?:\s*(\d+)\s*m?)?", t):
        return round(float(m[1].replace(",", ".")) * 60) + int(m[2] or 0)
    if m := re.fullmatch(r"(\d+)\s*m?", t):
        return int(m[1])
    return None


class IntervalSpin(QSpinBox):
    """Minutes shown as '45 min' / '1h 30m'; type it any way you like."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setRange(1, 600)
        self.setSingleStep(5)
        self.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setKeyboardTracking(False)
        self.setFixedWidth(84)
        self.setToolTip("Type it yourself: 20, 45m, 1h30, 1:15 … or scroll")

    def textFromValue(self, v: int) -> str:
        return fmt_interval(v)

    def valueFromText(self, text: str) -> int:
        v = parse_interval(text)
        return self.value() if v is None else max(self.minimum(), min(self.maximum(), v))

    def validate(self, text, pos):
        from PySide6.QtGui import QValidator
        if parse_interval(text) is not None:
            return QValidator.State.Acceptable, text, pos
        if re.fullmatch(r"[\d\s:.,hmjaenit]*", text.lower()):
            return QValidator.State.Intermediate, text, pos
        return QValidator.State.Invalid, text, pos


class Interval(QWidget):
    """On/off, then − [1h 30m] + : how long between water reminders."""
    changed = Signal(bool, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        self.on = QPushButton("On", self)
        self.on.setObjectName("chip")
        self.on.setCheckable(True)
        self.on.setFont(T.ui_font(8.5, QFont.Weight.DemiBold))
        self.on.setCursor(Qt.CursorShape.PointingHandCursor)
        self.on.setFixedWidth(40)
        self.on.toggled.connect(self._emit)
        self.minus = QPushButton("−", self)
        self.plus = QPushButton("+", self)
        self.spin = IntervalSpin(self)
        self.spin.setFont(T.ui_font(8.5, QFont.Weight.DemiBold))
        self.spin.valueChanged.connect(self._emit)
        for b, d in ((self.minus, -1), (self.plus, 1)):
            b.setObjectName("step")
            b.setFont(T.ui_font(10, QFont.Weight.DemiBold))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setAutoRepeat(True)
            b.clicked.connect(lambda _=False, d=d: self._step(d))
        lay.addWidget(self.on)
        lay.addSpacing(6)
        lay.addWidget(self.minus)
        lay.addWidget(self.spin)
        lay.addWidget(self.plus)
        lay.addStretch(1)

    def _step(self, d: int):
        v = self.spin.value()
        step = 5 if v < 60 or (v == 60 and d < 0) else 15      # finer steps under an hour
        self.spin.setValue(max(1, (v // step + (1 if d > 0 else (-1 if v % step == 0 else 0))) * step))

    def set_value(self, on: bool, minutes: int):
        for w in (self.on, self.spin):
            w.blockSignals(True)
        self.on.setChecked(on)
        self.on.setText("On" if on else "Off")
        self.spin.setValue(minutes)
        for w in (self.on, self.spin):
            w.blockSignals(False)
        for w in (self.minus, self.spin, self.plus):
            w.setEnabled(on)

    def _emit(self, *_):
        on = self.on.isChecked()
        self.set_value(on, self.spin.value())
        self.changed.emit(on, self.spin.value())


class SoundChips(QWidget):
    """Off / Drop / Chime / Bubbles: picking one plays it."""
    picked = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        self.chips = {}
        for key, label in (("off", "Off"), *SOUNDS.items()):
            b = QPushButton(label, self)
            b.setObjectName("chip")
            b.setCheckable(True)
            b.setFont(T.ui_font(8.5, QFont.Weight.DemiBold))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip("No sound" if key == "off" else "Click to hear it")
            b.clicked.connect(lambda _=False, k=key: self._pick(k))
            lay.addWidget(b)
            self.chips[key] = b
        lay.addStretch(1)

    def set_value(self, key: str):
        key = key if key in self.chips else "drop"
        for k, b in self.chips.items():
            b.setChecked(k == key)

    def _pick(self, key: str):
        self.set_value(key)
        play(key)                                    # a preview
        self.picked.emit(key)


class Ring(QWidget):
    """Today's water as a ring that fills toward the goal."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ml, self.goal = 0, 2000
        self.setMinimumSize(150, 150)

    def set(self, ml: int, goal: int):
        self.ml, self.goal = ml, goal
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        side = min(self.width(), self.height()) - 12
        r = QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side)
        p.setPen(QPen(QColor(255, 255, 255, 26), 10, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawEllipse(r)
        frac = self.ml / self.goal if self.goal else 0
        if frac > 0:
            p.setPen(QPen(WATER, 10, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(r, 90 * 16, -int(min(1.0, frac) * 360 * 16))
        if frac > 1:                              # past the goal: a second, brighter lap
            p.setPen(QPen(QColor("#B8F6F8"), 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(r.adjusted(11, 11, -11, -11), 90 * 16, -int(min(1.0, frac - 1) * 360 * 16))
        c = r.center()
        p.setPen(T.TEXT)
        p.setFont(T.ui_font(20, QFont.Weight.DemiBold, display=True))
        p.drawText(QRectF(r.left(), c.y() - 30, r.width(), 34), Qt.AlignmentFlag.AlignCenter,
                   f"{litres(self.ml)} L")
        p.setPen(DIM)
        p.setFont(T.ui_font(8.5))
        p.drawText(QRectF(r.left(), c.y() + 4, r.width(), 16), Qt.AlignmentFlag.AlignCenter,
                   f"of {litres(self.goal)} L · {round(frac * 100)}%")
        p.setFont(T.emoji_font(10))
        p.drawText(QRectF(r.left(), c.y() + 22, r.width(), 18), Qt.AlignmentFlag.AlignCenter,
                   "💧" if frac < 1 else "🎉")


class Week(QWidget):
    """The last 7 days as bars, with the goal as a dashed line."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.days, self.goal = [], 2000

    def set(self, days, goal: int):
        self.days, self.goal = days, goal
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.days:
            return
        inner = QRectF(4, 16, self.width() - 8, self.height() - 16 - 20)
        peak = max(self.goal * 1.15, max(ml for _d, ml in self.days))
        slot = inner.width() / len(self.days)
        bw = min(16.0, slot * 0.5)
        gy = inner.bottom() - inner.height() * self.goal / peak
        p.setPen(QPen(QColor(255, 255, 255, 60), 1, Qt.PenStyle.DashLine))
        p.drawLine(int(inner.left()), int(gy), int(inner.right()), int(gy))
        f_day, f_val = T.ui_font(7.5), T.ui_font(7.5, QFont.Weight.DemiBold)
        last = len(self.days) - 1
        for i, (d, ml) in enumerate(self.days):
            cx = inner.left() + slot * (i + 0.5)
            hh = max(3.0, inner.height() * ml / peak) if ml else 3.0
            col = QColor(WATER)
            col.setAlphaF(1.0 if ml >= self.goal else 0.45 if ml else 0.2)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            p.drawRoundedRect(QRectF(cx - bw / 2, inner.bottom() - hh, bw, hh), 4, 4)
            if ml and i == last:
                p.setFont(f_val)
                p.setPen(T.TEXT)
                p.drawText(QRectF(cx - slot, inner.bottom() - hh - 15, slot * 2, 13),
                           Qt.AlignmentFlag.AlignCenter, f"{litres(ml)} L")
            p.setFont(f_day)
            p.setPen(T.TEXT if i == last else DIM)
            p.drawText(QRectF(cx - slot / 2 - 6, inner.bottom() + 5, slot + 12, 14),
                       Qt.AlignmentFlag.AlignCenter,
                       "Today" if i == last else date.fromisoformat(d).strftime("%a"))


class _Card(QWidget):
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(CARD)
        p.drawRoundedRect(QRectF(self.rect()), 16, 16)


class WaterPage(QWidget):
    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.cfg = state.config
        self.stats = None
        self.personal = None
        self.setStyleSheet(QSS)
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        # left: ring, Drink, Undo, next reminder
        left = _Card(self)
        left.setFixedWidth(204)
        lv = QVBoxLayout(left)
        lv.setContentsMargins(14, 10, 14, 12)
        lv.setSpacing(6)
        self.ring = Ring(left)
        lv.addWidget(self.ring, 1)
        self.drink = QPushButton(left)
        self.drink.setObjectName("drink")
        self.drink.setFont(T.ui_font(9.5, QFont.Weight.DemiBold))
        self.drink.setCursor(Qt.CursorShape.PointingHandCursor)
        self.drink.clicked.connect(self._drink)
        lv.addWidget(self.drink)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.last = QLabel(left)
        self.last.setObjectName("hint")
        self.last.setFont(T.ui_font(8))
        self.undo = QPushButton("Undo", left)
        self.undo.setObjectName("undo")
        self.undo.setFont(T.ui_font(8.5, QFont.Weight.DemiBold))
        self.undo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.undo.setToolTip("Take back the last drink")
        self.undo.clicked.connect(self._undo)
        row.addWidget(self.last, 1)
        row.addWidget(self.undo)
        lv.addLayout(row)
        root.addWidget(left)

        # right: settings, then the week
        right = QVBoxLayout()
        right.setSpacing(12)
        opts = _Card(self)
        grid = QGridLayout(opts)
        grid.setContentsMargins(14, 12, 14, 12)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        self.cup = Chips(CUPS, lambda v: f"{v}", 50, 1500, 10, " ml", opts)
        self.cup.picked.connect(lambda v: self._set("water_cup_ml", v))
        self.interval = Interval(opts)
        self.interval.changed.connect(self._set_timer)
        self.sound = SoundChips(opts)
        self.sound.picked.connect(lambda k: self._set("water_sound", k))
        self.goal = Chips((1500, 2000, 2500, 3000), lambda v: f"{litres(v)} L", 250, 6000, 250, " ml",
                          opts)
        self.goal.picked.connect(lambda v: self._set("water_goal_ml", v))
        for i, (label, w) in enumerate((("Cup size", self.cup), ("Remind every", self.interval),
                                        ("Sound", self.sound), ("Daily goal", self.goal))):
            lab = QLabel(label, opts)
            lab.setObjectName("row")
            lab.setFont(T.ui_font(9, QFont.Weight.DemiBold))
            grid.addWidget(lab, i, 0)
            grid.addWidget(w, i, 1)
        self.next = QLabel(opts)
        self.next.setObjectName("hint")
        self.next.setFont(T.ui_font(8))
        grid.addWidget(self.next, 4, 0, 1, 2)
        right.addWidget(opts)

        week = _Card(self)
        wv = QVBoxLayout(week)
        wv.setContentsMargins(14, 10, 14, 8)
        wv.setSpacing(0)
        self.week_label = QLabel(week)
        self.week_label.setFont(T.ui_font(8.5, QFont.Weight.DemiBold))
        wv.addWidget(self.week_label)
        self.week = Week(week)
        wv.addWidget(self.week, 1)
        right.addWidget(week, 1)
        root.addLayout(right, 1)

        self.tick = QTimer(self)
        self.tick.timeout.connect(self.refresh)
        self.refresh()

    def set_sources(self, stats, personal):
        self.stats, self.personal = stats, personal
        stats.changed.connect(lambda: self.isVisible() and self.refresh())
        self.refresh()

    def showEvent(self, e):
        self.refresh()
        self.tick.start(10_000)          # the "next reminder in …" countdown

    def hideEvent(self, e):
        self.tick.stop()

    # ---- actions ---- #
    def _set(self, key, value):
        cb = getattr(self.window(), "option_callback", None)
        if cb is not None:
            cb(key, value)
        else:
            self.cfg.set(key, value)
        self.refresh()

    def _set_timer(self, on: bool, minutes: int):
        self._set("water_on", on)
        self._set("water_every", minutes)
        if self.personal is not None:
            self.personal.reset_water_timer()
        self.refresh()

    def _drink(self):
        if self.personal is not None:
            self.personal.drank_water()
        self.refresh()

    def _undo(self):
        if self.stats is not None:
            self.stats.undo_water()
        self.refresh()

    # ---- display ---- #
    def refresh(self):
        cup = int(self.cfg.get("water_cup_ml", 250))
        goal = int(self.cfg.get("water_goal_ml", 2000))
        every = max(1, int(self.cfg.get("water_every", 45) or 45))
        self.cup.set_value(cup)
        self.interval.set_value(bool(self.cfg.get("water_on", True)), every)
        self.goal.set_value(goal)
        self.sound.set_value(self.cfg.get("water_sound", "drop"))
        self.drink.setText(f"＋  Drink {cup} ml")
        s = self.stats.water_summary(goal) if self.stats is not None else \
            {"today": 0, "log": [], "per_day": [], "streak": 0, "met": 0}
        self.ring.set(s["today"], goal)
        if s["log"]:
            t, ml = s["log"][-1]
            self.last.setText(f"Last {t} · {ml} ml")
        else:
            self.last.setText("Nothing logged yet today")
        self.undo.setEnabled(bool(s["log"]))
        due = self.personal.water_due_in() if self.personal is not None else None
        if due is None:
            self.next.setText("Reminders are off · you can still log drinks")
        else:
            self.next.setText(f"Next reminder in {_minutes(due)} of time at the PC")
        bits = [f"Last 7 days · goal met {s['met']} of 7"]
        if s["streak"] >= 2:
            bits.append(f"{s['streak']}-day streak")
        self.week_label.setText("  ·  ".join(bits))
        self.week.set(s["per_day"], goal)
