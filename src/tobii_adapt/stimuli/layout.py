"""Where the stimulus image sits on the screen.

The image is scaled to fit the screen (aspect ratio kept) and centered.
Three coordinate systems are involved:

* screen-normalized: 0..1 across the screen (what the eye tracker reports)
* screen pixels:     physical pixels (what Pro Lab gets for media and AOIs)
* image-normalized:  0..1 across the stimulus image (what stimulus.yaml uses)
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Layout:
    screen_w: int
    screen_h: int
    image_w: int
    image_h: int

    @property
    def scale(self) -> float:
        return min(self.screen_w / self.image_w, self.screen_h / self.image_h)

    @property
    def image_rect(self) -> tuple[float, float, float, float]:
        """(x, y, w, h) of the image on screen, in pixels."""
        w = self.image_w * self.scale
        h = self.image_h * self.scale
        return ((self.screen_w - w) / 2, (self.screen_h - h) / 2, w, h)

    def image_to_screen_px(self, u: float, v: float) -> tuple[float, float]:
        x, y, w, h = self.image_rect
        return (x + u * w, y + v * h)

    def screen_norm_to_image(self, sx: float, sy: float) -> tuple[float, float]:
        x, y, w, h = self.image_rect
        return ((sx * self.screen_w - x) / w, (sy * self.screen_h - y) / h)

    def image_box_to_screen_px(self, box: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
        bx, by, bw, bh = box
        x0, y0 = self.image_to_screen_px(bx, by)
        x1, y1 = self.image_to_screen_px(bx + bw, by + bh)
        return (x0, y0, x1 - x0, y1 - y0)
