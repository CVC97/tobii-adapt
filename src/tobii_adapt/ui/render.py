"""Render complete screen images for each display state of a stimulus.

Every state (the stimulus alone, with one hint, or with its feedback box) is
rendered once, before the session, into a full-screen image at the screen's physical
resolution. The same images are

* shown on screen during the session,
* saved into the session folder, and
* uploaded to Pro Lab as media, with AOIs in screen pixels.

So Pro Lab sees exactly what the participant saw, and its AOI analysis lines
up with the AOIs the app uses for triggering.

Exception: a hint or feedback text may contain placeholders (LIVE_FIELDS):
``{time}`` is the seconds from stimulus onset to the hint trigger; the others
come from the stimulus' metric. Those values are only known during the
session, so the pre-rendered image (and the Pro Lab medium) shows
PLACEHOLDER instead, and the screen gets a live copy of the box with the real
values (see ``render_live_hint``). Only the text inside the box differs; the
box is its own AOI either way.

A session with tasks has two more kinds of screen, shared by all its tasks and
stored under the stimulus id "": the fixation cross (CROSS) and the answer
screen (answer_state), once per possible selection.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen

from ..datalog import safe_name
from ..prolab import MediaSpec
from ..stimuli import ANSWERS, AnswerScreen, Hint, HintStyle, Layout, Session, Stimulus

LIVE_FIELDS = ("time", "score", "n", "horizontal", "vertical", "oblique")
PLACEHOLDER = "--"
CROSS = "cross"
ANSWER = "answer"


def answer_state(selected: str = "") -> str:
    """State name of the answer screen with ``selected`` (one of ANSWERS, or "") marked."""
    return f"{ANSWER}_{selected}" if selected else ANSWER


def live_values(time_s: float, metric: dict | None = None) -> dict[str, str]:
    """Format the values for hint_text. ``metric``: see SaccadeAlignment.result."""
    out = {"time": f"{time_s:.1f}"}
    if metric:
        out["n"] = str(metric["n"])
        if metric["score"] is not None:
            out["score"] = f"{metric['score']:.2f}"
            for name in ("horizontal", "vertical", "oblique"):
                out[name] = f"{100 * metric[name]:.0f}"
    return out


def hint_text(hint: Hint, values: dict[str, str] | None = None) -> str:
    """The hint text with the live fields filled in (PLACEHOLDER where there is no value)."""
    text = hint.text
    for name in LIVE_FIELDS:
        text = text.replace(f"{{{name}}}", (values or {}).get(name, PLACEHOLDER))
    return text


def is_live(hint: Hint | None) -> bool:
    return hint is not None and any(f"{{{name}}}" in hint.text for name in LIVE_FIELDS)


@dataclass
class RenderedState:
    stimulus: Stimulus | None  # None: a screen shared by all tasks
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
    image = QImage(str(stimulus.image))
    if hint is not None and hint.highlight:
        if not image.hasAlphaChannel():
            raise ValueError(f"{stimulus.image} needs a transparent background: the highlight is drawn behind it.")
        p.fillRect(QRectF(*layout.image_box_to_screen_px(hint.box)), QColor(style.highlight))
    p.drawImage(QRectF(*layout.image_rect), image)
    if hint is not None and not hint.highlight:
        draw_hint(p, hint, layout, style)
    p.end()
    return out


def render_live_hint(base: QImage, hint: Hint, layout: Layout, style: HintStyle,
                     values: dict[str, str]) -> QImage:
    """Stimulus-only image plus the hint box with the live values filled in. Fast: no image scaling."""
    out = base.copy()
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    draw_hint(p, hint, layout, style, hint_text(hint, values))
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


def render_cross(layout: Layout, center: tuple[float, float], background: str) -> QImage:
    """center: screen pixels."""
    out = QImage(layout.screen_w, layout.screen_h, QImage.Format.Format_RGB32)
    out.fill(QColor(background))
    p = QPainter(out)
    x, y = center
    arm, width = layout.screen_h * 0.015, layout.screen_h * 0.004
    p.fillRect(QRectF(x - arm, y - width / 2, 2 * arm, width), QColor("#1A1A1A"))
    p.fillRect(QRectF(x - width / 2, y - arm, width, 2 * arm), QColor("#1A1A1A"))
    p.end()
    return out


def _option_boxes(layout: Layout) -> list[tuple[float, float, float, float]]:
    """The answer options on screen: x, y, w, h in pixels, in the order of ANSWERS."""
    w, h, gap = layout.screen_w * 0.18, layout.screen_h * 0.16, layout.screen_w * 0.04
    x0 = (layout.screen_w - 3 * w - 2 * gap) / 2
    return [(x0 + i * (w + gap), layout.screen_h * 0.42, w, h) for i in range(3)]


def render_answer(screen: AnswerScreen, layout: Layout, background: str, selected: str) -> QImage:
    w, h = layout.screen_w, layout.screen_h
    out = QImage(w, h, QImage.Format.Format_RGB32)
    out.fill(QColor(background))
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    font = QFont()
    center = int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap)

    def text(rect: QRectF, size: float, color: str, s: str) -> None:
        font.setPixelSize(max(8, round(size * h)))
        p.setFont(font)
        p.setPen(QColor(color))
        p.drawText(rect, center, s)

    text(QRectF(0.1 * w, 0.2 * h, 0.8 * w, 0.14 * h), 0.038, "#1A1A1A", screen.prompt)
    for i, (value, box) in enumerate(zip(ANSWERS, _option_boxes(layout))):
        rect = QRectF(*box)
        chosen = value == selected
        p.setPen(QPen(QColor("#1A1A1A" if chosen else "#8A94A0"), h * (0.005 if chosen else 0.002)))
        p.setBrush(QColor("#D6E4F5" if chosen else "#FFFFFF"))
        p.drawRoundedRect(rect, 0.012 * h, 0.012 * h)
        text(rect.adjusted(0, 0.015 * h, 0, -0.09 * h), 0.026, "#5B6B7F", str(i + 1))
        text(rect.adjusted(0, 0.05 * h, 0, 0), 0.036, "#1A1A1A", screen.labels[i])
    text(QRectF(0.1 * w, 0.68 * h, 0.8 * w, 0.1 * h), 0.024, "#5B6B7F", screen.footer)
    p.end()
    return out


def pro_lab_aois(stimulus: Stimulus, hint: Hint | None, layout: Layout) -> list[dict]:
    aois = [{"name": a.id, "color": a.color, "vertices": [layout.image_to_screen_px(u, v) for u, v in a.polygon]}
            for a in stimulus.aois]
    if hint is not None:
        x, y, w, h = layout.image_box_to_screen_px(hint.box)
        aois.append({"name": f"hint_{hint.id}", "color": "#56B4E9",
                     "vertices": [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]})
    return aois


def render_session(session: Session, screen_w: int, screen_h: int, media_dir: Path) -> dict[tuple[str, str], RenderedState]:
    """Render all states. Keys: (stimulus id, hint id, FEEDBACK_ID or ""), or ("", CROSS / answer_state())."""
    out: dict[tuple[str, str], RenderedState] = {}

    def add(stim: Stimulus | None, state: str, layout: Layout, img: QImage, aois: list[dict]) -> None:
        tmp = media_dir / "_tmp.png"
        if not img.save(str(tmp), "PNG"):
            raise OSError(f"Could not write {tmp}")
        digest = hashlib.sha256(tmp.read_bytes()).hexdigest()[:10]
        # The content hash in the name means a changed stimulus becomes new media in
        # Pro Lab instead of silently reusing an outdated upload with the same name.
        name = f"{safe_name(stim.id if stim else 'screen')}__{safe_name(state) if state else 'base'}__{digest}.png"
        path = media_dir / name
        tmp.replace(path)
        out[(stim.id if stim else "", state)] = RenderedState(
            stim, stim and next((h for h in (*stim.hints, stim.feedback) if h and h.id == state), None),
            layout, img, MediaSpec(name, path, aois))

    for stim in session.stimuli:
        layout = make_layout(stim, screen_w, screen_h)
        for hint in (None, *stim.hints, *([stim.feedback] if stim.feedback else [])):
            img = render_state(stim, hint, layout, session.background, session.hint_style)
            add(stim, hint.id if hint else "", layout, img, pro_lab_aois(stim, hint, layout))
    task = next((s for s in session.stimuli if s.task), None)
    if task:
        layout = make_layout(task, screen_w, screen_h)
        if session.fixation_cross_s > 0:
            add(None, CROSS, layout, render_cross(layout, _task_center(task, layout), session.background), [])
        aois = [{"name": f"answer_{value}", "color": "#56B4E9",
                 "vertices": [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]}
                for value, (x, y, w, h) in zip(ANSWERS, _option_boxes(layout))]
        for selected in ("", *ANSWERS):
            img = render_answer(session.answer, layout, session.background, selected)
            add(None, answer_state(selected), layout, img, aois)
    return out


def _task_center(task: Stimulus, layout: Layout) -> tuple[float, float]:
    """Middle of the first AOI, where the fixation cross goes; the screen centre without AOIs."""
    if not task.aois:
        return (layout.screen_w / 2, layout.screen_h / 2)
    pts = [layout.image_to_screen_px(u, v) for u, v in task.aois[0].polygon]
    return (sum(x for x, _ in pts) / len(pts), sum(y for _, y in pts) / len(pts))
