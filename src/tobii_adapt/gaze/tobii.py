"""Gaze from a Tobii Pro eye tracker via the Tobii Pro SDK (``tobii_research``).

Gaze coordinates come as "display area" coordinates, normalized 0..1. The
display area is set up in Tobii Pro Eye Tracker Manager and must match the
monitor the app runs on in full screen.
"""

from __future__ import annotations

import math

from .base import GazeSample, GazeSource


class TobiiSource(GazeSource):
    name = "tobii"

    def __init__(self, serial: str | None = None, frequency: float | None = None) -> None:
        super().__init__()
        import tobii_research as tr  # imported lazily: not needed for mouse/replay

        self._tr = tr
        trackers = tr.find_all_eyetrackers()
        if not trackers:
            raise RuntimeError(
                "No Tobii eye tracker found. Is it connected, and does Tobii Pro Eye Tracker Manager see it?"
            )
        if serial:
            matches = [t for t in trackers if t.serial_number == serial]
            if not matches:
                raise RuntimeError(f"No eye tracker with serial {serial!r}; found {[t.serial_number for t in trackers]}")
            self.tracker = matches[0]
        else:
            self.tracker = trackers[0]
        if frequency:
            self.tracker.set_gaze_output_frequency(frequency)
        self._running = False

    def now_us(self) -> int:
        # Same clock as GazeData.system_time_stamp.
        return self._tr.get_system_time_stamp()

    def display_width_mm(self) -> float | None:
        return self.tracker.get_display_area().width  # from the display setup in Eye Tracker Manager

    @property
    def can_calibrate(self) -> bool:
        return True

    def info(self) -> dict:
        t = self.tracker
        return {
            "source": self.name,
            "model": t.model,
            "serial_number": t.serial_number,
            "address": t.address,
            "firmware_version": t.firmware_version,
            "gaze_output_frequency": t.get_gaze_output_frequency(),
        }

    def start(self) -> None:
        if not self._running:
            self.tracker.subscribe_to(self._tr.EYETRACKER_GAZE_DATA, self._on_gaze, as_dictionary=True)
            self._running = True

    def stop(self) -> None:
        if self._running:
            self.tracker.unsubscribe_from(self._tr.EYETRACKER_GAZE_DATA, self._on_gaze)
            self._running = False

    # Called on the SDK's thread: keep it cheap.
    def _on_gaze(self, g: dict) -> None:
        self.push(convert_gaze_dict(g))


def convert_gaze_dict(g: dict) -> GazeSample:
    """Average the valid eyes into one gaze point."""
    pts = []
    for eye in ("left", "right"):
        if g[f"{eye}_gaze_point_validity"]:
            x, y = g[f"{eye}_gaze_point_on_display_area"]
            if not (math.isnan(x) or math.isnan(y)):
                pts.append((x, y))
    lx, ly = g["left_gaze_point_on_display_area"]
    rx, ry = g["right_gaze_point_on_display_area"]
    raw = {
        "device_time_stamp": g["device_time_stamp"],
        "left_x": lx,
        "left_y": ly,
        "left_valid": int(g["left_gaze_point_validity"]),
        "right_x": rx,
        "right_y": ry,
        "right_valid": int(g["right_gaze_point_validity"]),
        "left_pupil": g["left_pupil_diameter"],
        "right_pupil": g["right_pupil_diameter"],
    }
    t = g["system_time_stamp"]
    if not pts:
        return GazeSample(t, math.nan, math.nan, False, raw)
    x = sum(p[0] for p in pts) / len(pts)
    y = sum(p[1] for p in pts) / len(pts)
    return GazeSample(t, x, y, True, raw)
