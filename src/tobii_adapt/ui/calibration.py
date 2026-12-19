"""Screen-based calibration through the Tobii Pro SDK.

In Pro Lab's External Presenter workflow, calibration is the presenting
application's job, so the app does it itself. The calibration is stored on
the tracker and therefore also applies to the gaze data Pro Lab records.

Calls into the SDK block (collect_data takes up to ~1 s), so they run in a
worker thread while the UI keeps animating.
"""

from __future__ import annotations

import math
from concurrent.futures import Future, ThreadPoolExecutor

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen

POINTS = [(0.5, 0.5), (0.1, 0.1), (0.9, 0.1), (0.1, 0.9), (0.9, 0.9)]
SHOW_MS = 800  # dot shrinks during this time before data collection
LEFT_COLOR, RIGHT_COLOR = QColor("#0072B2"), QColor("#E69F00")


class Calibration(QObject):
    """Drives one calibration on the given window. Emits finished(accepted, info)."""

    finished = Signal(bool, dict)
    changed = Signal()

    def __init__(self, tracker, background: str = "#808080") -> None:
        super().__init__()
        import tobii_research as tr

        self.tr = tr
        self.calib = tr.ScreenBasedCalibration(tracker)
        self.background = QColor(background)
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.state = "intro"  # intro | point | collecting | computing | result | error
        self.index = 0
        self.shrink = 1.0
        self.result = None
        self.message = ""
        self.retried = False
        self._future: Future | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._t = 0

    # -- control -------------------------------------------------------------
    def start(self) -> None:
        self.state = "intro"
        self._timer.start()
        self.changed.emit()

    def key(self, key: int) -> None:
        if key == Qt.Key.Key_Escape:
            self._leave()
            self.finished.emit(False, {"status": "aborted"})
        elif self.state == "intro" and key == Qt.Key.Key_Space:
            self._run_async(self.calib.enter_calibration_mode, self._begin_points)
            self.state = "computing"
            self.message = "Preparing…"
        elif self.state in ("result", "error") and key == Qt.Key.Key_R:
            self._run_async(self.calib.leave_calibration_mode, lambda _: self._restart())
        elif self.state == "result" and key == Qt.Key.Key_Space:
            info = self._summary()
            self._leave()
            self.finished.emit(True, info)

    def _restart(self) -> None:
        self.state = "intro"
        self.changed.emit()

    def _leave(self) -> None:
        self._timer.stop()
        try:
            self.calib.leave_calibration_mode()
        except Exception:  # not in calibration mode
            pass
        self.pool.shutdown(wait=False)

    # -- sequence ------------------------------------------------------------
    def _begin_points(self, _=None) -> None:
        self.index = 0
        self._show_point()

    def _show_point(self) -> None:
        self.state, self._t, self.shrink, self.retried = "point", 0, 1.0, False
        self.changed.emit()

    def _tick(self) -> None:
        if self.state == "point":
            self._t += self._timer.interval()
            self.shrink = max(0.25, 1.0 - self._t / SHOW_MS)
            if self._t >= SHOW_MS:
                self.state = "collecting"
                x, y = POINTS[self.index]
                self._run_async(lambda: self.calib.collect_data(x, y), self._collected)
            self.changed.emit()
        if self._future is not None and self._future.done():
            fut, cb = self._future, self._callback
            self._future = None
            try:
                cb(fut.result())
            except Exception as e:  # noqa: BLE001
                self.state, self.message = "error", f"Calibration error: {e}"
                self.changed.emit()

    def _collected(self, status) -> None:
        if status != self.tr.CALIBRATION_STATUS_SUCCESS and not self.retried:
            self.retried = True
            x, y = POINTS[self.index]
            self._run_async(lambda: self.calib.collect_data(x, y), self._collected)
            return
        self.index += 1
        if self.index < len(POINTS):
            self._show_point()
        else:
            self.state, self.message = "computing", "Computing calibration…"
            self._run_async(self.calib.compute_and_apply, self._computed)
            self.changed.emit()

    def _computed(self, result) -> None:
        self.result = result
        if result.status == self.tr.CALIBRATION_STATUS_FAILURE:
            self.state, self.message = "error", "Calibration failed. Press R to retry, Esc to abort."
        else:
            self.state = "result"
        self.changed.emit()

    def _run_async(self, fn, callback) -> None:
        self._callback = callback
        self._future = self.pool.submit(fn)
        self._timer.start()

    def _summary(self) -> dict:
        """Mean offset of calibration samples from their targets, in normalized screen units."""
        pts = []
        for cp in self.result.calibration_points:
            tx, ty = cp.position_on_display_area
            for eye in ("left_eye", "right_eye"):
                errs = [math.dist((tx, ty), getattr(s, eye).position_on_display_area)
                        for s in cp.calibration_samples
                        if getattr(s, eye).validity == self.tr.VALIDITY_VALID_AND_USED]
                pts.append({"target": [tx, ty], "eye": eye, "n": len(errs),
                            "mean_offset_norm": round(sum(errs) / len(errs), 4) if errs else None})
        return {"status": str(self.result.status), "points": pts}

    # -- drawing -------------------------------------------------------------
    def paint(self, p: QPainter, w: int, h: int) -> None:
        p.fillRect(0, 0, w, h, self.background)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont()
        font.setPixelSize(max(14, h // 40))
        p.setFont(font)
        p.setPen(Qt.GlobalColor.white)
        text_rect = QRectF(0, h * 0.8, w, h * 0.15)
        center = Qt.AlignmentFlag.AlignCenter
        if self.state == "intro":
            p.drawText(text_rect, center, "Calibration: follow the dots with your eyes.\nPress SPACE to start.")
        elif self.state in ("point", "collecting"):
            x, y = POINTS[self.index]
            r = h * 0.02 * self.shrink
            c = QPointF(x * w, y * h)
            p.setBrush(QColor("#FFFFFF"))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(c, r * 2, r * 2)
            p.setBrush(QColor("#000000"))
            p.drawEllipse(c, r * 0.4, r * 0.4)
        elif self.state in ("computing", "error"):
            p.drawText(text_rect, center, self.message)
        elif self.state == "result":
            self._paint_result(p, w, h)
            p.setPen(Qt.GlobalColor.white)
            p.drawText(text_rect, center,
                       "Lines: calibration samples (blue = left eye, orange = right eye).\n"
                       "SPACE: accept    R: recalibrate    Esc: abort")

    def _paint_result(self, p: QPainter, w: int, h: int) -> None:
        for cp in self.result.calibration_points:
            tx, ty = cp.position_on_display_area
            target = QPointF(tx * w, ty * h)
            for s in cp.calibration_samples:
                for eye, color in (("left_eye", LEFT_COLOR), ("right_eye", RIGHT_COLOR)):
                    e = getattr(s, eye)
                    if e.validity == self.tr.VALIDITY_VALID_AND_USED:
                        ex, ey = e.position_on_display_area
                        p.setPen(QPen(color, 1.5))
                        p.drawLine(target, QPointF(ex * w, ey * h))
            p.setPen(QPen(Qt.GlobalColor.white, 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(target, h * 0.015, h * 0.015)
