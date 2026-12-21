"""Webcam calibration screen. Same interface as calibration.Calibration (Tobii)."""

from __future__ import annotations

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter

from ..gaze.webcam import CALIBRATION_POINTS, CHECK_POINTS, Dot, DotRun, WebcamSource

BACKGROUND = QColor("#808080")


def paint_dot(p: QPainter, run: DotRun, w: int, h: int) -> None:
    c = QPointF(run.dot.x * w, run.dot.y * h)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#FFFFFF"))
    p.drawEllipse(c, h * 0.04 * run.shrink, h * 0.04 * run.shrink)
    p.setBrush(QColor("#000000"))
    p.drawEllipse(c, h * 0.005, h * 0.005)


class WebcamCalibration(QObject):
    """Emits finished(accepted, info)."""

    finished = Signal(bool, dict)
    changed = Signal()

    def __init__(self, source: WebcamSource, screen_w: int, screen_h: int, px_per_deg: float) -> None:
        super().__init__()
        self.source = source
        self.geometry = (screen_w, screen_h, px_per_deg)
        self.state = "intro"  # intro | dots | result | error
        self.run: DotRun | None = None
        self.message = ""
        self.info: dict = {}
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    def start(self) -> None:
        self.source.open()
        self._timer.start()
        self.changed.emit()

    def key(self, key: int) -> None:
        if key == Qt.Key.Key_Escape:
            self._timer.stop()
            self.finished.emit(False, {"status": "aborted"})
        elif key == Qt.Key.Key_Space and self.state == "intro" and self.source.camera.eyes_seen():
            self.run = DotRun(self.source.camera, [Dot("calibration", *p) for p in CALIBRATION_POINTS]
                              + [Dot("check", *p) for p in CHECK_POINTS])
            self.state = "dots"
        elif key == Qt.Key.Key_Space and self.state == "result":
            self._timer.stop()
            self.finished.emit(True, self.info)
        elif key == Qt.Key.Key_R and self.state in ("result", "error") and not self.source.error:
            self.state = "intro"

    def _tick(self) -> None:
        try:
            if self.source.error and self.state != "error":
                raise RuntimeError(self.source.error)
            if self.state == "dots":
                self.run.update()
                if self.run.done:
                    self.info = self.source.calibrate(self.run.dots, self.run.captured, *self.geometry)
                    self.state = "result"
        except Exception as e:  # noqa: BLE001
            self.state, self.message = "error", str(e)
        self.changed.emit()

    def paint(self, p: QPainter, w: int, h: int) -> None:
        p.fillRect(0, 0, w, h, BACKGROUND)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.state == "dots":
            if not self.run.done:
                paint_dot(p, self.run, w, h)
            return
        if self.state == "intro":
            seen = "Eyes found. Press SPACE to start." if self.source.camera.eyes_seen() else "Looking for your eyes…"
            text = ("Webcam calibration\n\nLook at the centre of each dot and keep your head still,\n"
                    f"also during the game. Light on your face helps.\n\n{seen}\n\nEsc: abort")
        elif self.state == "result":
            poor = self.info["status"] == "poor"
            text = (f"Average error: {self.info['error_deg']:.1f}°\n\n"
                    + ("That is a lot. Better recalibrate, with more light and a still head.\n\n" if poor else "")
                    + "A ring will show roughly where you are looking.\n"
                      "Whatever it touches counts as looked at.\n\n"
                      "SPACE: accept    R: recalibrate    Esc: abort")
        else:
            text = self.message + ("\n\nEsc: quit" if self.source.error else "\n\nR: try again    Esc: abort")
        font = QFont()
        font.setPixelSize(max(14, h // 36))
        p.setFont(font)
        p.setPen(Qt.GlobalColor.white)
        p.drawText(QRectF(w * 0.1, 0, w * 0.8, h), int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), text)
