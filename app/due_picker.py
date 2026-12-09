"""Deadline chip + calendar popup used by the Assignments tab."""
from __future__ import annotations

from PySide6.QtCore import QDate, QDateTime, QPoint, QRectF, QSize, Qt, QTime, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPalette, QPen, QTextCharFormat
from shiboken6 import isValid
from PySide6.QtWidgets import (QAbstractButton, QAbstractSpinBox, QCalendarWidget, QFrame,
                               QHBoxLayout, QLabel, QPushButton, QTimeEdit, QVBoxLayout,
                               QWidget)

from . import theme as T

POPUP_QSS = """
QLabel { color: #F5F5F7; }
QLabel#dim { color: rgba(255,255,255,120); }
QPushButton { background: rgba(255,255,255,14); color: #F5F5F7; border: none; border-radius: 8px;
              padding: 5px 10px; }
QPushButton:hover { background: rgba(255,255,255,28); }
QPushButton:checked { background: #F5F5F7; color: #111; }
QPushButton#primary { background: #F5F5F7; color: #111; font-weight: 600; padding: 6px 16px; }
QPushButton#primary:hover { background: #FFFFFF; }
QPushButton#ghost { background: transparent; color: rgba(255,255,255,140); }
QPushButton#ghost:hover { color: #FF6B6B; background: rgba(255,90,95,25); }
QTimeEdit { background: rgba(255,255,255,14); color: #F5F5F7; border: 1px solid rgba(255,255,255,22);
            border-radius: 8px; padding: 4px 8px; selection-background-color: rgba(255,255,255,70); }
QTimeEdit:focus { border-color: rgba(255,255,255,70); }
QCalendarWidget QAbstractItemView { border: none; outline: 0; }
"""
POPUP_BG = QColor(22, 22, 24)


def fmt_due(dt: QDateTime | None) -> str:
    if dt is None or not dt.isValid():
        return "No deadline"
    today = QDate.currentDate()
    d = dt.date()
    time = dt.time().toString("HH:mm")
    if d == today:
        return f"Today, {time}"
    if d == today.addDays(1):
        return f"Tomorrow, {time}"
    if d == today.addDays(-1):
        return f"Yesterday, {time}"
    fmt = "ddd d MMM" if d.year() == today.year() else "d MMM yyyy"
    return f"{d.toString(fmt)}, {time}"


class DueChip(QAbstractButton):
    """Shows the deadline; click to open the calendar."""

    changed = Signal(object)   # QDateTime or None

    def __init__(self, value: QDateTime | None, state, parent=None, allow_none=True):
        super().__init__(parent)
        self.state = state
        self.allow_none = allow_none
        self._value = value
        self._hover = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Pick a deadline")
        self.setFixedHeight(28)
        self.setFixedWidth(150)
        self.clicked.connect(self._open)

    def value(self) -> QDateTime | None:
        return self._value

    def setValue(self, value: QDateTime | None, emit: bool = False):
        self._value = value
        self.update()
        if emit:
            self.changed.emit(value)

    def _open(self):
        popup = DuePopup(self._value, self.state, allow_none=self.allow_none)
        # keep a reference: a parentless popup would otherwise be garbage-collected
        self._popup = popup
        popup.destroyed.connect(lambda *_: setattr(self, "_popup", None) if isValid(self) else None)
        popup.picked.connect(lambda v: isValid(self) and self.setValue(v, emit=True))
        below = self.mapToGlobal(QPoint(self.width() - popup.sizeHint().width(), self.height() + 6))
        screen = self.screen().availableGeometry()
        x = max(screen.left() + 8, min(below.x(), screen.right() - popup.sizeHint().width() - 8))
        y = below.y()
        if y + popup.sizeHint().height() > screen.bottom() - 8:     # no room below: open above
            y = self.mapToGlobal(QPoint(0, 0)).y() - popup.sizeHint().height() - 6
        popup.move(x, y)
        popup.show()

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 26 if self._hover else 12))
        p.drawRoundedRect(r, 8, 8)
        has = self._value is not None and self._value.isValid()
        color = QColor(255, 255, 255, 200 if has else 110)
        p.setPen(color)
        p.setFont(T.icon_font(9))
        p.drawText(QRectF(9, 0, 16, r.height()), Qt.AlignmentFlag.AlignVCenter, T.ICON_CAL)
        f = T.ui_font(8.8)
        p.setFont(f)
        text = QFontMetricsF(f).elidedText(fmt_due(self._value), Qt.TextElideMode.ElideRight,
                                           r.width() - 36)
        p.drawText(QRectF(29, 0, r.width() - 34, r.height()), Qt.AlignmentFlag.AlignVCenter, text)


class _NavButton(QAbstractButton):
    def __init__(self, glyph, parent=None):
        super().__init__(parent)
        self.glyph = glyph
        self.setFixedSize(28, 28)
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
        if self._hover:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 24))
            p.drawEllipse(QRectF(self.rect()).adjusted(1, 1, -1, -1))
        p.setPen(T.TEXT)
        p.setFont(T.icon_font(8.5))
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.glyph)


class DuePopup(QFrame):
    """Calendar + time picker. Picks are applied when you press Done or click away."""

    picked = Signal(object)

    def __init__(self, value: QDateTime | None, state, allow_none=True):
        super().__init__(None, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setStyleSheet(POPUP_QSS)
        self.setFont(T.ui_font(9))
        self.state = state
        self._committed = False
        accent = state.colors[0] if state else T.ACCENT_FALLBACK

        start = value if (value is not None and value.isValid()) else None
        if start is None:
            start = QDateTime(QDate.currentDate().addDays(1), QTime(23, 59))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        # quick picks
        quick = QHBoxLayout()
        quick.setSpacing(6)
        for label, days in (("Today", 0), ("Tomorrow", 1), ("Next week", 7)):
            b = QPushButton(label)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, d=days: self._quick_day(d))
            quick.addWidget(b)
        quick.addStretch(1)
        lay.addLayout(quick)

        # month header with our own arrows
        head = QHBoxLayout()
        self.month = QLabel()
        self.month.setFont(T.ui_font(10.5, QFont.Weight.DemiBold))
        prev_b = _NavButton("")   # ChevronLeft
        next_b = _NavButton("")   # ChevronRight
        head.addWidget(self.month, 1)
        head.addWidget(prev_b)
        head.addWidget(next_b)
        lay.addLayout(head)

        self.cal = QCalendarWidget()
        self.cal.setNavigationBarVisible(False)
        self.cal.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        self.cal.setHorizontalHeaderFormat(QCalendarWidget.HorizontalHeaderFormat.ShortDayNames)
        self.cal.setFirstDayOfWeek(Qt.DayOfWeek.Monday)
        self.cal.setGridVisible(False)
        self.cal.setSelectedDate(start.date())
        self.cal.setFixedSize(QSize(336, 206))
        self._accent = accent
        self._marked = None
        self._style_calendar(accent)
        self.cal.selectionChanged.connect(self._mark_selected)
        self._mark_selected()
        prev_b.clicked.connect(self.cal.showPreviousMonth)
        next_b.clicked.connect(self.cal.showNextMonth)
        self.cal.currentPageChanged.connect(lambda *_: self._update_month())
        self.cal.activated.connect(lambda _d: self._commit())      # double-click / Enter
        lay.addWidget(self.cal)
        self._update_month()

        # time
        trow = QHBoxLayout()
        trow.setSpacing(6)
        tl = QLabel("Time")
        tl.setObjectName("dim")
        trow.addWidget(tl)
        self.time = QTimeEdit(start.time())
        self.time.setDisplayFormat("HH:mm")
        self.time.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.time.setFixedWidth(64)
        self.time.setAlignment(Qt.AlignmentFlag.AlignCenter)
        trow.addWidget(self.time)
        trow.addSpacing(4)
        for label, t in (("09:00", QTime(9, 0)), ("12:00", QTime(12, 0)),
                         ("17:00", QTime(17, 0)), ("23:59", QTime(23, 59))):
            b = QPushButton(label)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, tt=t: self.time.setTime(tt))
            trow.addWidget(b)
        trow.addStretch(1)
        lay.addLayout(trow)

        # actions
        actions = QHBoxLayout()
        if allow_none:
            clear = QPushButton("No deadline")
            clear.setObjectName("ghost")
            clear.setCursor(Qt.CursorShape.PointingHandCursor)
            clear.clicked.connect(self._clear)
            actions.addWidget(clear)
        actions.addStretch(1)
        done = QPushButton("Done")
        done.setObjectName("primary")
        done.setCursor(Qt.CursorShape.PointingHandCursor)
        done.clicked.connect(self._commit)
        actions.addWidget(done)
        lay.addLayout(actions)

    # ---- styling ---- #
    def _style_calendar(self, accent: QColor):
        # Colours via the palette (the calendar ignores most stylesheet colours).
        pal = QPalette()
        for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
            pal.setColor(group, QPalette.ColorRole.Base, POPUP_BG)
            pal.setColor(group, QPalette.ColorRole.AlternateBase, POPUP_BG)
            pal.setColor(group, QPalette.ColorRole.Window, POPUP_BG)
            pal.setColor(group, QPalette.ColorRole.Text, QColor(245, 245, 247))
            pal.setColor(group, QPalette.ColorRole.WindowText, QColor(245, 245, 247))
            pal.setColor(group, QPalette.ColorRole.Highlight, QColor(245, 245, 247))
            pal.setColor(group, QPalette.ColorRole.HighlightedText, QColor(17, 17, 19))
        # days of the previous / next month
        pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(255, 255, 255, 60))
        self.cal.setPalette(pal)
        view = self.cal.findChild(QWidget, "qt_calendar_calendarview")
        if view is not None:
            view.setPalette(pal)
        # weekends look like weekdays (default is red); headers are dimmer
        plain = QTextCharFormat()
        for day in (Qt.DayOfWeek.Saturday, Qt.DayOfWeek.Sunday):
            self.cal.setWeekdayTextFormat(day, plain)
        header = QTextCharFormat()
        header.setForeground(QColor(255, 255, 255, 105))
        header.setFontPointSize(8)
        self.cal.setHeaderTextFormat(header)
        today = QTextCharFormat()
        today.setForeground(accent.lighter(125))
        today.setFontWeight(QFont.Weight.Bold)
        self.cal.setDateTextFormat(QDate.currentDate(), today)

    def _mark_selected(self):
        """Solid white circle-ish highlight on the picked day (clearer than Qt's)."""
        if self._marked is not None:
            fmt = QTextCharFormat()
            if self._marked == QDate.currentDate():
                fmt.setForeground(self._accent.lighter(125))
                fmt.setFontWeight(QFont.Weight.Bold)
            self.cal.setDateTextFormat(self._marked, fmt)
        d = self.cal.selectedDate()
        sel = QTextCharFormat()
        sel.setBackground(QColor(245, 245, 247))
        sel.setForeground(QColor(17, 17, 19))
        sel.setFontWeight(QFont.Weight.Bold)
        self.cal.setDateTextFormat(d, sel)
        self._marked = d

    def _update_month(self):
        d = QDate(self.cal.yearShown(), self.cal.monthShown(), 1)
        self.month.setText(d.toString("MMMM yyyy"))

    # ---- actions ---- #
    def _quick_day(self, days: int):
        d = QDate.currentDate().addDays(days)
        self.cal.setSelectedDate(d)
        self.cal.setCurrentPage(d.year(), d.month())

    def _value(self) -> QDateTime:
        return QDateTime(self.cal.selectedDate(), self.time.time())

    def _commit(self):
        if not self._committed:
            self._committed = True
            self.picked.emit(self._value())
        self.close()

    def _clear(self):
        self._committed = True
        self.picked.emit(None)
        self.close()

    def closeEvent(self, e):
        # clicking outside also keeps what you picked
        if not self._committed:
            self._committed = True
            self.picked.emit(self._value())
        super().closeEvent(e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self._committed = True     # Esc = cancel, keep the old deadline
            self.close()
        elif e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._commit()
        else:
            super().keyPressEvent(e)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(255, 255, 255, 26), 1))
        p.setBrush(POPUP_BG)
        p.drawRoundedRect(r, 16, 16)
