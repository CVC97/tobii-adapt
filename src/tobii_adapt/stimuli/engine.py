"""Real-time gaze logic for one stimulus: AOI dwell tracking and hint triggers.

Pure Python, no Qt, driven only by sample timestamps, so it can be unit-tested
and replayed deterministically.

Dwell rules
-----------
* Gaze in an AOI accumulates dwell time (sample-to-sample time, capped at
  MAX_STEP_US so dropped samples do not count as long dwell).
* Gaze may leave the AOI for up to ``grace_ms`` (noise, small saccades)
  without resetting the dwell. Time spent outside does not count. An AOI
  may set its own ``grace_ms``; otherwise the stimulus-wide value applies.
* Invalid samples (blinks, lost tracking) pause the dwell clock: they
  neither add dwell time nor count toward leaving.
* A hint fires when the dwell on its AOI reaches ``dwell_ms``. With
  ``once: false`` it is re-armed after gaze has properly left the AOI.
* Only one hint is visible at a time; a new one replaces the current one.
* A ``final`` hint (e.g. game over) disarms all hints once it is shown.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..gaze.base import GazeSample
from .layout import Layout
from .model import Aoi, Hint, Stimulus

MAX_STEP_US = 50_000


@dataclass(frozen=True)
class Event:
    t_us: int
    kind: str  # aoi_enter | aoi_exit | hint_show | hint_hide
    target: str  # AOI or hint id
    detail: dict = field(default_factory=dict)


class AoiTracker:
    OUTSIDE, INSIDE, LEAVING = "outside", "inside", "leaving"

    def __init__(self, aoi: Aoi, grace_us: int) -> None:
        self.aoi = aoi
        self.grace_us = grace_us
        self.state = self.OUTSIDE
        self.dwell_us = 0
        self.enter_t = 0
        self.leave_t = 0
        self._last_t: int | None = None

    def update(self, t: int, hit: bool | None) -> list[Event]:
        """hit=None means the sample was invalid."""
        dt = 0 if self._last_t is None else max(0, min(t - self._last_t, MAX_STEP_US))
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
    def __init__(self, stimulus: Stimulus, layout: Layout) -> None:
        self.stimulus = stimulus
        self.layout = layout
        self.trackers = {
            a.id: AoiTracker(a, int((stimulus.grace_ms if a.grace_ms is None else a.grace_ms) * 1000))
            for a in stimulus.aois
        }
        self.armed = {h.id: True for h in stimulus.hints}
        self.ended = False  # set once a final hint has been shown
        self.current_hint: Hint | None = None
        self.hint_shown_t = 0
        self.last_sample: GazeSample | None = None

    def process(self, s: GazeSample) -> list[Event]:
        self.last_sample = s
        events: list[Event] = []
        u, v = self.layout.screen_norm_to_image(s.x, s.y) if s.valid else (0.0, 0.0)
        for tracker in self.trackers.values():
            hit = tracker.aoi.contains(u, v) if s.valid else None
            events += tracker.update(s.t_us, hit)

        # Re-arm repeatable hints once gaze has left their AOI.
        for h in self.stimulus.hints:
            if not self.ended and not h.once and not self.armed[h.id] and self.trackers[h.aoi].state == AoiTracker.OUTSIDE:
                self.armed[h.id] = True

        for h in self.stimulus.hints:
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
        """Time-based changes (hint timeouts). Call regularly even without samples."""
        h = self.current_hint
        if h and h.hide_after_s is not None and t - self.hint_shown_t >= h.hide_after_s * 1e6:
            self.current_hint = None
            return [Event(t, "hint_hide", h.id, {"reason": "timeout"})]
        return []

    def finish(self, t: int) -> list[Event]:
        events: list[Event] = []
        for tracker in self.trackers.values():
            events += tracker.finish(t)
        if self.current_hint:
            events.append(Event(t, "hint_hide", self.current_hint.id, {"reason": "stimulus_end"}))
            self.current_hint = None
        return events

    def _show(self, h: Hint, t: int, detail: dict) -> list[Event]:
        events = []
        if self.current_hint is not None:
            events.append(Event(t, "hint_hide", self.current_hint.id, {"reason": "replaced"}))
        self.current_hint = h
        self.hint_shown_t = t
        events.append(Event(t, "hint_show", h.id, detail))
        return events
