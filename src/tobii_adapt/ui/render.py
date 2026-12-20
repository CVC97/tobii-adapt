"""Render complete screen images for each display state of a stimulus.

Every state (the stimulus alone, or the stimulus with one hint) is rendered
once, before the session, into a full-screen image at the screen's physical
resolution. The same images are

* shown on screen during the session,
* saved into the session folder, and
* uploaded to Pro Lab as media, with AOIs in screen pixels.

So Pro Lab sees exactly what the participant saw, and its AOI analysis lines
up with the AOIs the app uses for triggering.

Exception: a hint text may contain the placeholder ``{time}`` (seconds from
stimulus onset to the hint trigger). That value is only known during the
session, so the pre-rendered image (and the Pro Lab medium) shows
TIME_PLACEHOLDER instead, and the screen gets a live copy of the hint box
with the real value (see ``render_live_hint``). Only the text inside the
hint box differs; the hint box is its own AOI either way.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen

from ..datalog import safe_name
from ..prolab import MediaSpec
from ..stimuli import Hint, HintStyle, Layout, Session, Stimulus


TIME_FIELD = "{time}"
TIME_PLACEHOLDER = "--"


def hint_text(hint: Hint, time_s: float | None = None) -> str:
    """The hint text with {time} filled in (or the placeholder if time_s is None)."""
    return hint.text.replace(TIME_FIELD, TIME_PLACEHOLDER if time_s is None else f"{time_s:.1f}")


def is_live(hint: Hint | None) -> bool:
    return hint is not None and TIME_FIELD in hint.text


@dataclass
class RenderedState:
    stimulus: Stimulus
    hint: Hint | None
    layout: Layout
    image: QImage
    media: MediaSpec


def make_layout(stimulus: Stimulus, screen_w: int, screen_h: int) -> Layout:
    img = QImage(str(stimulus.image))
    if img.isNull():
        raise ValueError(f"Cannot read image {stimulus.image}")
    return Layout(screen_w, screen_h, img.width(), img.height())


def render_state(stimulus: Stimulus, hint: Hint | None, layout: Layout, background: str, style: HintStyle) -> QImage:
    out = QImage(layout.screen_w, layout.screen_h, QImage.Format.Format_RGB32)
    out.fill(QColor(background))
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.drawImage(QRectF(*layout.image_rect), QImage(str(stimulus.image)))
    if hint is not None:
        draw_hint(p, hint, layout, style)
    p.end()
    return out


def render_live_hint(base: QImage, hint: Hint, layout: Layout, style: HintStyle, time_s: float) -> QImage:
    """Stimulus-only image plus the hint box with {time} filled in. Fast: no image scaling."""
    out = base.copy()
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    draw_hint(p, hint, layout, style, hint_text(hint, time_s))
    p.end()
    return out


def draw_hint(p: QPainter, hint: Hint, layout: Layout, style: HintStyle, text: str | None = None) -> None:
    x, y, w, h = layout.image_box_to_screen_px(hint.box)
    rect = QRectF(x, y, w, h)
    radius = 0.05 * min(w, h)
    p.setPen(QPen(QColor(style.border), max(2.0, layout.screen_h * 0.002)))
    p.setBrush(QColor(style.background))
    p.drawRoundedRect(rect, radius, radius)
    font = QFont()
    font.setPixelSize(max(10, round(style.font_size * layout.screen_h)))
    p.setFont(font)
    p.setPen(QColor(style.text_color))
    pad = 0.6 * font.pixelSize()
    p.drawText(rect.adjusted(pad, pad, -pad, -pad),
               int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap),
               hint_text(hint) if text is None else text)


def pro_lab_aois(stimulus: Stimulus, hint: Hint | None, layout: Layout) -> list[dict]:
    aois = [{"name": a.id, "color": a.color, "vertices": [layout.image_to_screen_px(u, v) for u, v in a.polygon]}
            for a in stimulus.aois]
    if hint is not None:
        x, y, w, h = layout.image_box_to_screen_px(hint.box)
        aois.append({"name": f"hint_{hint.id}", "color": "#56B4E9",
                     "vertices": [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]})
    return aois


def render_session(session: Session, screen_w: int, screen_h: int, media_dir: Path) -> dict[tuple[str, str], RenderedState]:
    """Render all states. Keys: (stimulus id, hint id or "")."""
    out: dict[tuple[str, str], RenderedState] = {}
    for stim in session.stimuli:
        layout = make_layout(stim, screen_w, screen_h)
        for hint in (None, *stim.hints):
            img = render_state(stim, hint, layout, session.background, session.hint_style)
            tmp = media_dir / "_tmp.png"
            if not img.save(str(tmp), "PNG"):
                raise OSError(f"Could not write {tmp}")
            digest = hashlib.sha256(tmp.read_bytes()).hexdigest()[:10]
            # The content hash in the name means a changed stimulus becomes new media in
            # Pro Lab instead of silently reusing an outdated upload with the same name.
            name = f"{safe_name(stim.id)}__{safe_name(hint.id) if hint else 'base'}__{digest}.png"
            path = media_dir / name
            tmp.replace(path)
            out[(stim.id, hint.id if hint else "")] = RenderedState(
                stim, hint, layout, img, MediaSpec(name, path, pro_lab_aois(stim, hint, layout)))
    return out
