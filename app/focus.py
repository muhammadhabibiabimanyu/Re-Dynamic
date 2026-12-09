"""Focus timer (Pomodoro): focus for N minutes, then an automatic short break."""
from __future__ import annotations

import time

from PySide6.QtCore import QObject, QTimer, Signal


class FocusTimer(QObject):
    changed = Signal()          # started, stopped, or another second went by
    finished = Signal(str)      # "focus" or "break" ran out

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.cfg = config
        self.mode: str | None = None       # None, "focus" or "break"
        self._end = 0.0
        self._total = 1.0
        self._tick = QTimer(self)
        self._tick.timeout.connect(self._on_tick)

    # ---- control ---- #
    @property
    def running(self) -> bool:
        return self.mode is not None

    def toggle(self):
        if self.running:
            self.stop()
        else:
            self.start("focus")

    def start(self, mode: str = "focus"):
        minutes = int(self.cfg.get("focus_minutes" if mode == "focus" else "break_minutes",
                                   25 if mode == "focus" else 5))
        self.mode = mode
        self._total = max(60.0, minutes * 60.0)
        self._end = time.monotonic() + self._total
        self._tick.start(1000)
        self.changed.emit()

    def stop(self):
        self.mode = None
        self._tick.stop()
        self.changed.emit()

    # ---- state ---- #
    def remaining(self) -> float:
        return max(0.0, self._end - time.monotonic()) if self.running else 0.0

    def progress(self) -> float:
        """0 at the start, 1 when time is up."""
        return 1.0 - self.remaining() / self._total if self.running else 0.0

    def label(self) -> str:
        secs = int(round(self.remaining()))
        return f"{secs // 60:02d}:{secs % 60:02d}"

    def _on_tick(self):
        if self.remaining() <= 0:
            done = self.mode
            if done == "focus":
                self.start("break")
            else:
                self.stop()
            self.finished.emit(done)
            return
        self.changed.emit()
