"""Real-time gaze logic for one stimulus: AOI dwell tracking, gaze metrics and hint triggers.

Pure Python, no Qt, driven only by sample timestamps, so it can be unit-tested
and replayed deterministically.

Dwell rules
-----------
* Gaze in an AOI accumulates dwell time (sample-to-sample time, capped at
  ``max_step_us`` so dropped samples do not count as long dwell).
* With ``tolerance_px`` (inaccurate gaze, e.g. webcam) an AOI counts as this
  much wider on every side. Metrics always use the exact AOI.
* With a ``smoother`` (jittery gaze, see smoothing.py) dwell uses the smoothed
  gaze. Metrics always use the raw gaze.
* Gaze may leave the AOI for up to ``grace_ms`` (noise, small saccades)
  without resetting the dwell. Time spent outside does not count. An AOI
  may set its own ``grace_ms``; otherwise the stimulus-wide value applies.
* Invalid samples (blinks, lost tracking) pause the dwell clock: they
  neither add dwell time nor count toward leaving.
* A hint fires when the dwell on its AOI reaches ``dwell_ms``. With
  ``once: false`` it is re-armed after gaze has properly left the AOI.
* Only one hint is visible at a time; a new one replaces the current one.
* A ``final`` hint (e.g. game over) disarms all hints once it is shown.

Metrics (see saccades.py) get the same samples and report events.

Gaze-triggered hints
--------------------
A hint with a ``metric`` is checked once, ``after_s`` after the stimulus
appeared (``onset_us``): it is needed if there were fewer than ``fewer_than``
saccades along the metric's axis. If less than ``min_valid`` of that time has
valid gaze there is no decision (and no hint), because lost tracking would look
like missing saccades. ``hint_mode`` says what happens then:

* "adaptive": the hint is shown if needed.
* "yoked":    hints follow ``schedule``, whatever the gaze does.
* "none":     no hints.

The check itself always runs and is logged (``hint_decision``), so all groups
can be compared on who would have needed the hint. AOI hints ignore the mode.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from ..gaze.base import GazeSample
from .layout import Layout
from .model import Aoi, Hint, Metric, Stimulus
from .saccades import DEFAULT_VELOCITY_DEG_S, AxisSaccades, Fixation, SaccadeAlignment
from .smoothing import GazeSmoother

MAX_STEP_US = 50_000


@dataclass(frozen=True)
class Event:
    t_us: int
    kind: str  # aoi_enter | aoi_exit | hint_decision | hint_show | hint_hide | fixation | saccade | metric_result
    target: str  # AOI, hint or metric id
    detail: dict = field(default_factory=dict)


@dataclass(frozen=True)
class ScheduledHint:
    """A hint shown to someone else, in ms after the stimulus appeared on their screen."""

    hint: str
    start_ms: float
    end_ms: float


class AoiTracker:
    OUTSIDE, INSIDE, LEAVING = "outside", "inside", "leaving"

    def __init__(self, aoi: Aoi, grace_us: int, max_step_us: int = MAX_STEP_US) -> None:
        self.aoi = aoi
        self.max_step_us = max_step_us
        self.grace_us = grace_us
        self.state = self.OUTSIDE
        self.dwell_us = 0
        self.enter_t = 0
        self.leave_t = 0
        self._last_t: int | None = None

    def update(self, t: int, hit: bool | None) -> list[Event]:
        """hit=None means the sample was invalid."""
        dt = 0 if self._last_t is None else max(0, min(t - self._last_t, self.max_step_us))
        self._last_t = t
        if hit is None:
            return []
        ev: list[Event] = []
        if self.state == self.OUTSIDE:
            if hit:
                self.state, self.dwell_us, self.enter_t = self.INSIDE, 0, t
                ev.append(Event(t, "aoi_enter", self.aoi.id))
        elif self.state == self.INSIDE:
            if hit:
                self.dwell_us += dt
            else:
                self.state, self.leave_t = self.LEAVING, t
        else:  # LEAVING
            if hit:
                self.state = self.INSIDE  # back inside within the grace period; time outside is not counted
            elif t - self.leave_t >= self.grace_us:
                ev.append(self._exit())
        return ev

    def finish(self, t: int) -> list[Event]:
        """Close an open visit when the stimulus ends."""
        if self.state == self.OUTSIDE:
            return []
        if self.state == self.INSIDE:
            self.leave_t = t
        return [self._exit()]

    def _exit(self) -> Event:
        e = Event(self.leave_t, "aoi_exit", self.aoi.id, {"dwell_ms": round(self.dwell_us / 1000, 1),
                                                         "visit_ms": round((self.leave_t - self.enter_t) / 1000, 1)})
        self.state, self.dwell_us = self.OUTSIDE, 0
        return e


class GazeEngine:
    def __init__(self, stimulus: Stimulus, layout: Layout, px_per_deg: float = 40.0,
                 velocity_deg_s: float = DEFAULT_VELOCITY_DEG_S, tolerance_px: float = 0.0,
                 max_step_us: int = MAX_STEP_US, smoother: GazeSmoother | None = None,
                 hint_mode: str = "adaptive", schedule: tuple[ScheduledHint, ...] = ()) -> None:
        if hint_mode not in ("adaptive", "yoked", "none"):
            raise ValueError(f"unknown hint mode {hint_mode!r}")
        self.stimulus = stimulus
        self.layout = layout
        self.tolerance_px = tolerance_px
        self.smoother = smoother
        self.trackers = {
            a.id: AoiTracker(a, int((stimulus.grace_ms if a.grace_ms is None else a.grace_ms) * 1000), max_step_us)
            for a in stimulus.aois
        }
        self.metrics = {m.id: self._make_metric(m, px_per_deg, velocity_deg_s) for m in stimulus.metrics}
        self.hint_mode = hint_mode
        self.schedule = list(schedule) if hint_mode == "yoked" else []
        self.onset_us: int | None = None  # set when the stimulus is on screen; earlier gaze is not evaluated
        self.max_step_us = max_step_us
        self.valid_us = 0  # time with valid gaze since onset
        self.decisions: dict[str, dict] = {}  # hint id -> result of the check
        self._last_t: int | None = None
        self._hide_t: int | None = None
        self.armed = {h.id: True for h in stimulus.hints}
        self.ended = False  # set once a final hint has been shown
        self.current_hint: Hint | None = None
        self.hint_shown_t = 0
        self.last_sample: GazeSample | None = None

    def process(self, s: GazeSample) -> list[Event]:
        g = self.last_sample = self.smoother(s) if self.smoother else s
        events: list[Event] = []
        if self.onset_us is not None and s.t_us < self.onset_us:
            return events
        if s.valid and self._last_t is not None:
            self.valid_us += max(0, min(s.t_us - self._last_t, self.max_step_us))
        self._last_t = s.t_us
        for tracker in self.trackers.values():
            hit = self._hit(tracker.aoi, g) if g.valid else None
            events += tracker.update(s.t_us, hit)
        for mid, metric in self.metrics.items():
            found = metric.update(s.t_us, s.x * self.layout.screen_w, s.y * self.layout.screen_h, s.valid)
            events += self._metric_events(mid, found)

        # Re-arm repeatable hints once gaze has left their AOI.
        for h in self.stimulus.hints:
            if not h.metric and not self.ended and not h.once and not self.armed[h.id] and self.trackers[h.aoi].state == AoiTracker.OUTSIDE:
                self.armed[h.id] = True

        for h in self.stimulus.hints:
            if h.metric:
                continue
            tr = self.trackers[h.aoi]
            if self.armed[h.id] and tr.state != AoiTracker.OUTSIDE and tr.dwell_us >= h.dwell_ms * 1000:
                self.armed[h.id] = False
                events += self._show(h, s.t_us, {"aoi": h.aoi, "dwell_ms": round(tr.dwell_us / 1000, 1)})
                if h.final:
                    self.ended = True
                    self.armed = dict.fromkeys(self.armed, False)
                    break
        events += self.tick(s.t_us)
        return events

    def tick(self, t: int) -> list[Event]:
        """Time-based changes (gaze checks, schedule, hint timeouts). Call regularly even without samples."""
        events: list[Event] = []
        if self.current_hint and self._hide_t is not None and t >= self._hide_t:
            events.append(Event(t, "hint_hide", self.current_hint.id, {"reason": "timeout"}))
            self.current_hint = None
        if self.onset_us is None:
            return events
        for h in self.stimulus.hints:
            if h.metric and h.id not in self.decisions and t - self.onset_us >= h.after_s * 1e6:
                events += self._decide(h, t)
        while self.schedule and t - self.onset_us >= self.schedule[0].start_ms * 1000:
            item = self.schedule.pop(0)
            h = next(h for h in self.stimulus.hints if h.id == item.hint)
            events += self._show(h, t, {"trigger": "schedule"}, self.onset_us + round(item.end_ms * 1000))
        return events

    def _decide(self, h: Hint, t: int) -> list[Event]:
        valid = min(1.0, self.valid_us / max(1, t - self.onset_us))
        count = self.metrics[h.metric].matching_now()
        needed = None if valid < h.min_valid else count < h.fewer_than
        d = {"needed": needed, "matching": count, "fewer_than": h.fewer_than, "valid_share": round(valid, 3),
             "mode": self.hint_mode}
        self.decisions[h.id] = d
        events = [Event(t, "hint_decision", h.id, d)]
        if needed and self.hint_mode == "adaptive":
            events += self._show(h, t, {"trigger": "gaze"})
        return events

    def finish(self, t: int) -> list[Event]:
        events: list[Event] = []
        for tracker in self.trackers.values():
            events += tracker.finish(t)
        for mid, metric in self.metrics.items():
            events += self._metric_events(mid, metric.finish())
            events.append(Event(t, "metric_result", mid, metric.result()))
        if self.current_hint:
            events.append(Event(t, "hint_hide", self.current_hint.id, {"reason": "stimulus_end"}))
            self.current_hint = None
        return events

    def _make_metric(self, m: Metric, px_per_deg: float, velocity_deg_s: float) -> SaccadeAlignment:
        if m.type == "axis_saccades":
            center = self.layout.image_to_screen_px(*m.center) if m.center else None
            return AxisSaccades(self._inside(m.aoi), px_per_deg, m.axis, center, velocity_deg_s,
                                m.min_saccade_deg, m.window)
        return SaccadeAlignment(self._inside(m.aoi), px_per_deg, velocity_deg_s, m.min_saccade_deg, m.window)

    def _hit(self, aoi: Aoi, s: GazeSample) -> bool:
        if aoi.contains(*self.layout.screen_norm_to_image(s.x, s.y)):
            return True
        if self.tolerance_px <= 0:
            return False
        pts = [self.layout.image_to_screen_px(u, v) for u, v in aoi.polygon]
        p = (s.x * self.layout.screen_w, s.y * self.layout.screen_h)
        return any(_distance(p, a, b) <= self.tolerance_px for a, b in zip(pts, pts[1:] + pts[:1]))

    def _inside(self, aoi_id: str):
        aoi, layout = self.stimulus.aoi(aoi_id), self.layout
        return lambda x, y: aoi.contains(*layout.screen_norm_to_image(x / layout.screen_w, y / layout.screen_h))

    def _metric_events(self, mid: str, found: list) -> list[Event]:
        """Positions are in screen pixels, angles in degrees (0 = right, 90 = up)."""
        out = []
        for f in found:
            if isinstance(f, Fixation):
                out.append(Event(f.start_us, "fixation", mid, {
                    "duration_ms": round((f.end_us - f.start_us) / 1000, 1), "x_px": round(f.x, 1), "y_px": round(f.y, 1)}))
            else:
                out.append(Event(f.start.end_us, "saccade", mid, {
                    "angle_deg": round(f.angle_deg, 1), "length_deg": round(f.length_deg, 2),
                    "counted": f.counted, "rejected": f.rejected}))
        return out

    def _show(self, h: Hint, t: int, detail: dict, hide_t: int | None = None) -> list[Event]:
        """hide_t: end time; by default the hint's hide_after_s counts."""
        events = []
        if self.current_hint is not None:
            events.append(Event(t, "hint_hide", self.current_hint.id, {"reason": "replaced"}))
        self.current_hint = h
        self.hint_shown_t = t
        if hide_t is None and h.hide_after_s is not None:
            hide_t = t + round(h.hide_after_s * 1e6)
        self._hide_t = hide_t
        events.append(Event(t, "hint_show", h.id, detail))
        return events


def _distance(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    """From point p to the line segment a-b."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    k = 0.0 if length2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length2))
    return math.hypot(p[0] - a[0] - k * dx, p[1] - a[1] - k * dy)
