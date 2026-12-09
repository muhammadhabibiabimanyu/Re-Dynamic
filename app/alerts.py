"""Assignment reminders and rain alerts, shown as island notifications.

Reminders fire once per stage: 24 h, 3 h and 1 h before the deadline, and once
when it becomes overdue. Each assignment remembers which stages it has had
("reminded"), so nothing repeats after a restart. Adding an assignment or
moving its deadline marks the stages it has already passed, so you never get an
instant pop-up for something you just typed in.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from PySide6.QtCore import QObject, QTimer, Signal

from .store import STAGES, parse_due, reached_stages

RAIN_REPEAT = timedelta(hours=3)


class Alerts(QObject):
    """Emits `note` dicts for the island: kind, text, sub, icon, color, seconds."""

    note = Signal(dict)

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.cfg = state.config
        self._last_rain = None          # (forecast hour, when we said it)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.check_tasks)
        self.timer.start(30_000)
        QTimer.singleShot(8_000, self.check_tasks)       # shortly after start-up
        state.weather_changed.connect(self.check_rain)

    # ---- assignments ---- #
    def check_tasks(self):
        if not self.cfg.get("reminders", True):
            return
        now = datetime.now()
        tasks = self.state.tasks
        for it in list(tasks.pending()):
            due = parse_due(it.get("due", ""))
            if due is None:
                continue
            done = set(it.get("reminded") or [])
            passed = reached_stages(due, now)
            if not passed:
                continue
            stage = min(passed)                               # the most urgent one reached
            if stage in done:
                continue
            tasks.update(it["id"], reminded=sorted(done | set(passed)))
            if stage == 0 and now - due > timedelta(hours=24):
                continue                                      # long overdue: don't nag
            label = dict(STAGES)[stage]
            if stage == 24 * 60:
                label = f"due {self._when(due, now)}"
            self.note.emit({
                "kind": "reminder", "text": it.get("title") or "Assignment", "sub": label,
                "icon": "" if stage == 0 else "",      # warning / calendar
                "color": "#FF5A5F" if stage == 0 else "#FFB340",
                "seconds": 7.0,
            })

    @staticmethod
    def _when(due: datetime, now: datetime) -> str:
        if due.date() == now.date():
            return f"today, {due:%H:%M}"
        if due.date() == (now + timedelta(days=1)).date():
            return f"tomorrow, {due:%H:%M}"
        return f"{due:%a %H:%M}"

    # ---- weather ---- #
    def check_rain(self):
        if not self.cfg.get("rain_alerts", True):
            return
        w = self.state.weather
        soon = w.get("rain_soon") if w.get("ok") else None
        if not soon:
            return
        now = datetime.now()
        if self._last_rain is not None:
            hour, said = self._last_rain
            if hour == soon["at"] or now - said < RAIN_REPEAT:
                return
        self._last_rain = (soon["at"], now)
        self.note.emit({
            "kind": "weather", "text": f"Rain likely around {soon['time']}",
            "sub": f"{soon['prob']}%", "icon": "🌧", "emoji": True,
            "color": "#5AB0FF", "seconds": 7.0,
        })
