"""Fixations, saccades and the axis-alignment score, computed online.

Pure Python, driven only by sample timestamps (like engine.py).

Fixation detection (I-VT, as in Klein et al. 2018)
--------------------------------------------------
* Gaze velocity is measured over VELOCITY_WINDOW_US on lightly smoothed
  positions (mean over SMOOTH_US), not between neighbouring samples, because
  tracker noise at 120-250 Hz would look like fast movement.
* Samples slower than the threshold (30 deg/s for eyes) belong to a fixation.
* Fixations shorter than MIN_FIXATION_US are dropped. Two fixations that are
  close in time and space are one fixation split by noise, and are merged.
* Gaps in the data longer than MAX_GAP_US end a fixation.

A fixation is only reported once the next one is complete (it might still be
merged), so the score lags the eyes by about one fixation (~0.3 s).

Axis-alignment score
--------------------
A saccade is the step between two consecutive fixations. It counts if both lie
in the metric's AOI and it is at least ``min_saccade_deg`` long. With its
direction theta, it scores (cos(4 theta) + 1) / 2:

    1.0  exactly horizontal or vertical
    0.5  average for random directions (NOT 0)
    0.0  exactly diagonal

The score is the mean over the counted saccades. Horizontal scanning alone
already gives 1.0, and horizontal saccades dominate in most viewers, so always
read it together with the horizontal / vertical / oblique shares.

Saccades along one axis
-----------------------
``AxisSaccades`` additionally counts the counted saccades that run along one
given direction (within AXIS_TOLERANCE_DEG). For polar coordinates the
direction (radial, azimuthal) is taken at the middle of the saccade, where a
step between two points of the same circle is exactly azimuthal.
"""

from __future__ import annotations

import copy
import math
from collections import deque
from dataclasses import dataclass

VELOCITY_WINDOW_US = 20_000
SMOOTH_US = 10_000
MIN_FIXATION_US = 60_000
MAX_GAP_US = 75_000
MERGE_DEG = 0.5
MAX_SACCADE_US = 500_000  # longer between two fixations: we don't know what happened in between
DEFAULT_VELOCITY_DEG_S = 30.0
AXIS_TOLERANCE_DEG = 22.5  # as in sector(): random directions match in 25 % of cases


@dataclass(frozen=True)
class Fixation:
    start_us: int
    end_us: int
    x: float  # mean position, screen pixels
    y: float
    n: int  # number of samples


@dataclass(frozen=True)
class Saccade:
    start: Fixation
    end: Fixation
    length_deg: float
    angle_deg: float  # 0 = right, 90 = up, 180 = left, 270 = down
    rejected: str  # why it does not count: "", "outside_aoi", "short" or "gap"

    @property
    def counted(self) -> bool:
        return not self.rejected


def alignment(angle_deg: float) -> float:
    """1 for horizontal/vertical, 0 for diagonal directions."""
    return (math.cos(4 * math.radians(angle_deg)) + 1) / 2


def sector(angle_deg: float) -> str:
    """Nearest of horizontal, vertical, oblique. Random directions: 25 % / 25 % / 50 %."""
    a = angle_deg % 180
    if a < 22.5 or a >= 157.5:
        return "horizontal"
    return "vertical" if 67.5 <= a < 112.5 else "oblique"


class FixationDetector:
    def __init__(self, px_per_deg: float, velocity_deg_s: float = DEFAULT_VELOCITY_DEG_S) -> None:
        self.px_per_deg = px_per_deg
        self.velocity_deg_s = velocity_deg_s
        self._raw: deque[tuple[int, float, float]] = deque()  # latest samples, for smoothing
        self._window: deque[tuple[int, float, float]] = deque()  # smoothed positions
        self._points: list[tuple[int, float, float]] = []  # the fixation being built
        self._pending: Fixation | None = None  # complete, but may still be merged with the next one

    def update(self, t: int, x: float, y: float, valid: bool) -> list[Fixation]:
        """Feed one sample (screen pixels). Returns fixations that are now final."""
        out: list[Fixation] = []
        if self._window and t - self._window[-1][0] > MAX_GAP_US:
            out += self._close()
            self._reset()
        if not valid:
            return out
        raw = self._raw
        raw.append((t, x, y))
        while t - raw[0][0] > SMOOTH_US:
            raw.popleft()
        sx, sy = sum(r[1] for r in raw) / len(raw), sum(r[2] for r in raw) / len(raw)
        w = self._window
        w.append((t, sx, sy))
        while len(w) > 2 and t - w[1][0] >= VELOCITY_WINDOW_US:
            w.popleft()
        t0, x0, y0 = w[0]
        if t - t0 < VELOCITY_WINDOW_US:
            return out  # not enough data yet to measure a velocity
        velocity = math.hypot(sx - x0, sy - y0) / self.px_per_deg / ((t - t0) / 1e6)
        if velocity <= self.velocity_deg_s:
            self._points.append((t, x, y))
        else:
            out += self._close()
        return out

    def finish(self) -> list[Fixation]:
        out = self._close()
        if self._pending:
            out.append(self._pending)
            self._pending = None
        self._reset()
        return out

    def _reset(self) -> None:
        self._raw.clear()
        self._window.clear()

    def _close(self) -> list[Fixation]:
        pts, self._points = self._points, []
        if not pts or pts[-1][0] - pts[0][0] < MIN_FIXATION_US:
            return []
        n = len(pts)
        new = Fixation(pts[0][0], pts[-1][0], sum(p[1] for p in pts) / n, sum(p[2] for p in pts) / n, n)
        old, self._pending = self._pending, new
        if old is None:
            return []
        near = math.hypot(new.x - old.x, new.y - old.y) < MERGE_DEG * self.px_per_deg
        if near and new.start_us - old.end_us <= MAX_GAP_US:
            total = old.n + new.n
            self._pending = Fixation(old.start_us, new.end_us, (old.x * old.n + new.x * new.n) / total,
                                     (old.y * old.n + new.y * new.n) / total, total)
            return []
        return [old]


class SaccadeAlignment:
    """The score for one stimulus. ``inside(x_px, y_px)`` tells whether a point is in the AOI."""

    def __init__(self, inside, px_per_deg: float, velocity_deg_s: float = DEFAULT_VELOCITY_DEG_S,
                 min_saccade_deg: float = 1.5, window: int | None = None) -> None:
        self.inside = inside
        self.px_per_deg = px_per_deg
        self.min_saccade_deg = min_saccade_deg
        self.detector = FixationDetector(px_per_deg, velocity_deg_s)
        self.counted: deque[Saccade] = deque(maxlen=window)
        self.recent: deque[Saccade] = deque(maxlen=15)  # for the debug overlay
        self._last: Fixation | None = None

    def update(self, t: int, x: float, y: float, valid: bool) -> list[Fixation | Saccade]:
        return self._add(self.detector.update(t, x, y, valid))

    def finish(self) -> list[Fixation | Saccade]:
        return self._add(self.detector.finish())

    def result(self) -> dict:
        """Score and direction shares (0..1); None as long as no saccade counted."""
        n = len(self.counted)
        out: dict = {"score": None, "n": n, "horizontal": None, "vertical": None, "oblique": None}
        if n:
            out["score"] = round(sum(alignment(s.angle_deg) for s in self.counted) / n, 3)
            for name in ("horizontal", "vertical", "oblique"):
                out[name] = round(sum(sector(s.angle_deg) == name for s in self.counted) / n, 3)
        return out

    def _add(self, fixations: list[Fixation]) -> list[Fixation | Saccade]:
        out: list[Fixation | Saccade] = []
        for f in fixations:
            if self._last is not None:
                s = self._saccade(self._last, f)
                self.recent.append(s)
                if s.counted:
                    self.counted.append(s)
                out.append(s)
            out.append(f)
            self._last = f
        return out

    def _saccade(self, a: Fixation, b: Fixation) -> Saccade:
        dx, dy = b.x - a.x, b.y - a.y
        length = math.hypot(dx, dy) / self.px_per_deg
        rejected = ""
        if not (self.inside(a.x, a.y) and self.inside(b.x, b.y)):
            rejected = "outside_aoi"
        elif b.start_us - a.end_us > MAX_SACCADE_US:
            rejected = "gap"
        elif length < self.min_saccade_deg:
            rejected = "short"
        return Saccade(a, b, length, math.degrees(math.atan2(-dy, dx)) % 360, rejected)


class AxisSaccades(SaccadeAlignment):
    """Also counts the saccades along ``axis``. ``center``: origin in screen pixels, for radial/azimuthal."""

    def __init__(self, inside, px_per_deg: float, axis: str, center: tuple[float, float] | None = None,
                 velocity_deg_s: float = DEFAULT_VELOCITY_DEG_S, min_saccade_deg: float = 1.5,
                 window: int | None = None) -> None:
        super().__init__(inside, px_per_deg, velocity_deg_s, min_saccade_deg, window)
        self.axis = axis
        self.center = center

    def matches(self, s: Saccade) -> bool:
        if self.axis in ("horizontal", "vertical"):
            axis_deg = 0.0 if self.axis == "horizontal" else 90.0
        else:
            dx = (s.start.x + s.end.x) / 2 - self.center[0]
            dy = (s.start.y + s.end.y) / 2 - self.center[1]
            axis_deg = math.degrees(math.atan2(-dy, dx)) + (90.0 if self.axis == "azimuthal" else 0.0)
        off = abs((s.angle_deg - axis_deg + 90) % 180 - 90)
        return off <= AXIS_TOLERANCE_DEG

    def matching(self) -> int:
        return sum(self.matches(s) for s in self.counted)

    def matching_now(self) -> int:
        """Like matching(), including the latest one or two saccades that are not reported yet."""
        now = copy.deepcopy(self)
        now.finish()
        return now.matching()

    def result(self) -> dict:
        return {**super().result(), "axis": self.axis, "matching": self.matching()}
