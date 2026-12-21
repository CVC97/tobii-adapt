"""Smooths jittery gaze without blurring eye movements.

Eyes rest, then jump. A plain rolling average would report places in between
that were never looked at, and would hide short looks. This one averages only
while gaze stays in one place and starts afresh when it jumps.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import replace

from ..gaze.base import GazeSample


class GazeSmoother:
    def __init__(self, window_us: int, jump_px: float, screen_w: int, screen_h: int) -> None:
        self.window_us, self.jump_px = window_us, jump_px
        self.screen_w, self.screen_h = screen_w, screen_h
        self._recent: deque[GazeSample] = deque()

    def __call__(self, s: GazeSample) -> GazeSample:
        """Invalid samples (blinks) are passed on and do not interrupt the average."""
        if not s.valid:
            return s
        recent = self._recent
        while recent and s.t_us - recent[0].t_us >= self.window_us:
            recent.popleft()
        if recent:
            x, y = self._mean()
            if math.hypot((s.x - x) * self.screen_w, (s.y - y) * self.screen_h) > self.jump_px:
                recent.clear()
        recent.append(s)
        x, y = self._mean()
        return replace(s, x=x, y=y)

    def _mean(self) -> tuple[float, float]:
        n = len(self._recent)
        return sum(r.x for r in self._recent) / n, sum(r.y for r in self._recent) / n
