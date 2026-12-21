"""Mouse pointer as fake gaze, for developing without an eye tracker."""

from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtGui import QCursor

from .base import GazeSample, GazeSource


class MouseSource(GazeSource):
    name = "mouse"
    # A mouse is noise-free but much slower than a saccade: with the eye threshold,
    # moving from one arrow to the next would look like one long fixation.
    fixation_velocity_deg_s = 5.0

    def __init__(self, rate_hz: float = 120.0) -> None:
        super().__init__()
        self.rate_hz = rate_hz
        self._timer: QTimer | None = None
        self._screen_geometry = None  # QRect in global logical coordinates

    def set_screen_geometry(self, rect) -> None:
        """The window tells the source which screen area gaze is normalized to."""
        self._screen_geometry = rect

    def info(self) -> dict:
        return {"source": self.name, "rate_hz": self.rate_hz}

    def start(self) -> None:
        if self._timer is None:
            self._timer = QTimer()
            self._timer.setInterval(max(1, round(1000 / self.rate_hz)))
            self._timer.timeout.connect(self._poll)
        self._timer.start()

    def stop(self) -> None:
        if self._timer is not None:
            self._timer.stop()

    def _poll(self) -> None:
        g = self._screen_geometry
        if g is None or g.width() == 0:
            return
        p = QCursor.pos()
        x = (p.x() - g.x()) / g.width()
        y = (p.y() - g.y()) / g.height()
        t = self.now_us()
        if 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0:
            self.push(GazeSample(t, x, y, True))
        else:
            self.push(GazeSample.invalid(t))
