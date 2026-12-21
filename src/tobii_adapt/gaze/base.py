from __future__ import annotations

import math
import queue
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class GazeSample:
    """One gaze sample.

    t_us:  timestamp in microseconds, in the clock of the source (see GazeSource.now_us)
    x, y:  gaze point in normalized screen coordinates (0..1, origin top-left);
           NaN if invalid
    valid: whether at least one eye delivered a valid gaze point
    raw:   optional extra fields to log (e.g. per-eye data), flat dict of scalars
    """

    t_us: int
    x: float
    y: float
    valid: bool
    raw: dict | None = None

    @staticmethod
    def invalid(t_us: int) -> "GazeSample":
        return GazeSample(t_us, math.nan, math.nan, False)


class GazeSource:
    """Base class. Sources push samples into a thread-safe queue; the app
    drains it from the GUI thread (see :meth:`drain`).

    Sources may produce samples from another thread (the Tobii SDK calls back
    on its own thread), so nothing here touches Qt.
    """

    name = "base"
    # Gaze slower than this belongs to a fixation. 30 deg/s is the usual value for eyes.
    fixation_velocity_deg_s = 30.0
    # Longest sample-to-sample time counted as dwell, so that dropped samples do not count.
    max_step_us = 50_000
    # AOIs count as this much wider when checking dwell, to make up for inaccurate gaze.
    aoi_tolerance_deg = 0.0
    # Average jittery gaze over this time, restarting when it jumps by more than smoothing_jump_deg. 0: off.
    # Affects dwell and the debug overlay; gaze.csv always holds the raw gaze.
    smoothing_s = 0.0
    smoothing_jump_deg = 2.0
    # Show the participant a ring at the gaze point, with the tolerance as its radius:
    # an AOI counts as looked at when the ring touches it.
    show_gaze = False
    requires_calibration = False
    error = ""  # set if the source fails while running

    def __init__(self) -> None:
        self._queue: "queue.SimpleQueue[GazeSample]" = queue.SimpleQueue()

    # -- clock ------------------------------------------------------------
    def now_us(self) -> int:
        """Current time in the same clock as the samples' ``t_us``."""
        return time.monotonic_ns() // 1000

    # -- lifecycle --------------------------------------------------------
    def start(self) -> None:
        raise NotImplementedError

    def stop(self) -> None:
        raise NotImplementedError

    def info(self) -> dict:
        """Metadata written to the session log."""
        return {"source": self.name}

    def display_width_mm(self) -> float | None:
        """Physical width of the screen, if the source knows it."""
        return None

    # -- capabilities -------------------------------------------------------
    @property
    def can_calibrate(self) -> bool:
        return False

    # -- data -------------------------------------------------------------
    def push(self, sample: GazeSample) -> None:
        self._queue.put(sample)

    def drain(self) -> list[GazeSample]:
        out = []
        try:
            while True:
                out.append(self._queue.get_nowait())
        except queue.Empty:
            pass
        return out
