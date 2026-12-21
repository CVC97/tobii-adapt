"""Stimulus definitions, loaded from YAML.

A *session* file lists stimuli in order; each stimulus is a folder with an
image and a ``stimulus.yaml`` describing AOIs and hints. All coordinates in
the YAML are normalized to the stimulus image (0..1, origin top-left), so
they do not depend on screen resolution.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml


class ConfigError(ValueError):
    pass


Point = tuple[float, float]


@dataclass(frozen=True)
class Aoi:
    id: str
    polygon: tuple[Point, ...]  # image-normalized vertices; rects are stored as 4 vertices
    color: str = "#E69F00"
    grace_ms: float | None = None  # overrides the stimulus-wide grace_ms for this AOI

    def contains(self, u: float, v: float) -> bool:
        """Point-in-polygon (ray casting). (u, v) in image-normalized coordinates."""
        inside = False
        pts = self.polygon
        j = len(pts) - 1
        for i in range(len(pts)):
            xi, yi = pts[i]
            xj, yj = pts[j]
            if (yi > v) != (yj > v):
                x_cross = xi + (v - yi) * (xj - xi) / (yj - yi)
                if u < x_cross:
                    inside = not inside
            j = i
        return inside


@dataclass(frozen=True)
class Hint:
    id: str
    text: str
    box: tuple[float, float, float, float]  # x, y, w, h, image-normalized
    aoi: str = ""  # AOI whose dwell triggers this hint (unused for a stimulus' feedback box)
    dwell_ms: float = 500.0
    once: bool = True  # if False, the hint can fire again after gaze has left the AOI
    hide_after_s: float | None = None  # None: stays until the stimulus ends or another hint replaces it
    final: bool = False  # once shown, no other hint can fire for the rest of the stimulus (e.g. game over)
    highlight: bool = False  # box is a coloured band behind the (transparent) image instead of a text box
    # Gaze trigger instead of an AOI: one check, after_s after onset. The hint is needed if the metric
    # counted fewer than fewer_than matching saccades; no decision if less than min_valid of the gaze is valid.
    metric: str = ""
    after_s: float = 0.0
    fewer_than: int = 0
    min_valid: float = 0.0


@dataclass(frozen=True)
class Metric:
    """A gaze score computed while the stimulus is shown. See saccades.py."""

    # type "saccade_alignment": how strictly saccades follow the horizontal and vertical directions
    # type "axis_saccades": also counts the saccades along one direction (axis)

    id: str
    aoi: str  # only saccades within this AOI count
    type: str = "saccade_alignment"
    min_saccade_deg: float = 1.5  # shorter ones are ignored: noise dominates their direction
    window: int | None = None  # score over the last N saccades; None: all of this stimulus
    axis: str = ""  # axis_saccades: one of AXES, as seen on screen
    center: Point | None = None  # origin for radial/azimuthal, image-normalized


AXES = ("horizontal", "vertical", "radial", "azimuthal")
FEEDBACK_ID = "feedback"  # state name of the feedback box, next to the hint ids
ANSWERS = ("negative", "zero", "positive")  # chosen with the keys 1, 2, 3


@dataclass(frozen=True)
class Task:
    """What is asked about a stimulus. It is followed by the answer screen."""

    quantity: str  # e.g. "dFx_dy"
    correct: str  # one of ANSWERS


@dataclass(frozen=True)
class AnswerScreen:
    prompt: str
    labels: tuple[str, str, str]  # in the order of ANSWERS
    footer: str = ""


@dataclass(frozen=True)
class Stimulus:
    id: str
    folder: Path
    image: Path
    aois: tuple[Aoi, ...]
    hints: tuple[Hint, ...]
    advance: str = "key"  # "key": participant presses space; or a duration via advance_after_s
    advance_after_s: float | None = None
    grace_ms: float = 150.0  # gaze may leave an AOI this long without breaking the dwell
    metrics: tuple[Metric, ...] = ()
    feedback: Hint | None = None  # box shown when the stimulus ends; SPACE then continues
    task: Task | None = None

    def aoi(self, aoi_id: str) -> Aoi:
        for a in self.aois:
            if a.id == aoi_id:
                return a
        raise KeyError(aoi_id)


@dataclass(frozen=True)
class HintStyle:
    background: str = "#FFF4CC"
    border: str = "#B8860B"
    text_color: str = "#1A1A1A"
    font_size: float = 0.026  # fraction of screen height
    highlight: str = "#FFE08A"  # band behind a row or column


@dataclass(frozen=True)
class Session:
    title: str
    path: Path
    stimuli: tuple[Stimulus, ...]
    background: str = "#FFFFFF"
    hint_style: HintStyle = field(default_factory=HintStyle)
    viewing_distance_cm: float = 65.0  # converts pixels to degrees of visual angle
    fixation_cross_s: float = 0.0  # shown before every task
    shuffle_tasks: bool = False  # random order within each run of consecutive tasks (see study.py)
    answer: AnswerScreen | None = None

    @property
    def adaptive(self) -> bool:
        """Has gaze-triggered hints, so it needs a study group (see study.py)."""
        return any(h.metric for s in self.stimuli for h in s.hints)


# -- loading -------------------------------------------------------------------


def load_session(path: str | Path) -> Session:
    path = Path(path)
    data = _read_yaml(path)
    base = path.parent
    defaults = data.get("defaults", {}) or {}
    names = data.get("stimuli")
    if not names:
        raise ConfigError(f"{path}: 'stimuli' must list at least one stimulus folder")
    stimuli = tuple(load_stimulus(base / name, defaults) for name in names)
    ids = [s.id for s in stimuli]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ConfigError(f"{path}: duplicate stimulus ids {sorted(dupes)}")
    style = HintStyle(**(data.get("hint_style") or {}))
    answer = None
    if any(s.task for s in stimuli):
        a = _req(data, "answer", str(path))
        labels = _req(a, "labels", f"{path}: answer")
        answer = AnswerScreen(str(_req(a, "prompt", f"{path}: answer")),
                              tuple(str(_req(labels, k, f"{path}: answer.labels")) for k in ANSWERS),
                              str(a.get("footer", "")))
    return Session(
        title=str(data.get("title", path.stem)),
        path=path,
        stimuli=stimuli,
        background=str(data.get("background", "#FFFFFF")),
        hint_style=style,
        viewing_distance_cm=float(data.get("viewing_distance_cm", 65.0)),
        fixation_cross_s=float(data.get("fixation_cross_s", 0.0)),
        shuffle_tasks=bool(data.get("shuffle_tasks", False)),
        answer=answer,
    )


def session_title(path: str | Path) -> str:
    """Title for the start dialog. Does not check the stimuli; falls back to the file name."""
    path = Path(path)
    try:
        return str(_read_yaml(path).get("title", path.stem))
    except (ConfigError, OSError, yaml.YAMLError):
        return path.stem


def is_adaptive(path: str | Path) -> bool:
    """Whether the session needs a study group. False if it cannot be loaded; starting it reports why."""
    try:
        return load_session(path).adaptive
    except (ConfigError, OSError, yaml.YAMLError):
        return False


def load_stimulus(folder: Path, defaults: dict | None = None) -> Stimulus:
    defaults = defaults or {}
    yml = folder / "stimulus.yaml"
    data = _read_yaml(yml)
    where = str(yml)

    sid = _req(data, "id", where)
    image = folder / _req(data, "image", where)
    if not image.is_file():
        raise ConfigError(f"{where}: image not found: {image}")

    aois = []
    for i, a in enumerate(data.get("aois") or []):
        w = f"{where}: aois[{i}]"
        aid = _req(a, "id", w)
        if "rect" in a:
            x, y, rw, rh = _floats(a["rect"], 4, w + ".rect")
            poly = ((x, y), (x + rw, y), (x + rw, y + rh), (x, y + rh))
        elif "polygon" in a:
            poly = tuple(tuple(_floats(p, 2, w + ".polygon")) for p in a["polygon"])
            if len(poly) < 3:
                raise ConfigError(f"{w}: polygon needs at least 3 points")
        else:
            raise ConfigError(f"{w}: needs 'rect: [x, y, w, h]' or 'polygon: [[x, y], ...]'")
        grace = a.get("grace_ms")
        aois.append(Aoi(aid, poly, str(a.get("color", "#E69F00")), None if grace is None else float(grace)))
    aoi_ids = [a.id for a in aois]
    if len(set(aoi_ids)) != len(aoi_ids):
        raise ConfigError(f"{where}: duplicate AOI ids")

    metrics = _load_metrics(data, aoi_ids, defaults, where)

    hints = []
    for i, h in enumerate(data.get("hints") or []):
        w = f"{where}: hints[{i}]"
        trig = _req(h, "trigger", w)
        if "metric" in trig:
            hints.append(_load_gaze_hint(h, metrics, defaults, w))
            continue
        aoi_id = _req(trig, "aoi", w + ".trigger")
        if aoi_id not in aoi_ids:
            raise ConfigError(f"{w}: trigger AOI {aoi_id!r} is not defined (have {aoi_ids})")
        hide = h.get("hide_after_s")
        hints.append(
            Hint(
                id=_req(h, "id", w),
                text=str(_req(h, "text", w)).strip(),
                box=tuple(_floats(_req(h, "box", w), 4, w + ".box")),
                aoi=aoi_id,
                dwell_ms=float(trig.get("dwell_ms", defaults.get("dwell_ms", 500))),
                once=bool(h.get("once", True)),
                hide_after_s=None if hide is None else float(hide),
                final=bool(h.get("final", False)),
            )
        )
    hint_ids = [h.id for h in hints]
    if len(set(hint_ids)) != len(hint_ids):
        raise ConfigError(f"{where}: duplicate hint ids")
    if FEEDBACK_ID in hint_ids:
        raise ConfigError(f"{where}: hint id {FEEDBACK_ID!r} is reserved")

    feedback = None
    if data.get("feedback"):
        w = f"{where}: feedback"
        fb = data["feedback"]
        feedback = Hint(FEEDBACK_ID, str(_req(fb, "text", w)).strip(), tuple(_floats(_req(fb, "box", w), 4, w + ".box")))

    advance = data.get("advance", defaults.get("advance", "key"))
    advance_after_s = None
    if isinstance(advance, dict):
        advance_after_s = float(_req(advance, "after_s", where + ".advance"))
        advance = "time"
    elif advance != "key":
        raise ConfigError(f"{where}: advance must be 'key' or {{after_s: N}}")

    task = None
    if data.get("task"):
        w = f"{where}: task"
        task = Task(str(_req(data["task"], "quantity", w)), str(_req(data["task"], "correct", w)))
        if task.correct not in ANSWERS:
            raise ConfigError(f"{w}: correct must be one of {', '.join(ANSWERS)}")
        if feedback:
            raise ConfigError(f"{where}: a stimulus with a task cannot have a feedback box")

    for h in hints:
        if not h.metric:
            continue
        # The same time for everyone, or a yoked partner could finish before the hint is due.
        if advance_after_s is None:
            raise ConfigError(f"{where}: hint {h.id!r} has a gaze trigger, so advance must be {{after_s: N}}")
        if h.after_s + h.hide_after_s > advance_after_s:
            raise ConfigError(f"{where}: hint {h.id!r} would still be visible when the stimulus ends")

    return Stimulus(
        id=str(sid),
        folder=folder,
        image=image,
        aois=tuple(aois),
        hints=tuple(hints),
        advance=advance,
        advance_after_s=advance_after_s,
        grace_ms=float(data.get("grace_ms", defaults.get("grace_ms", 150))),
        metrics=tuple(metrics),
        feedback=feedback,
        task=task,
    )


def _load_metrics(data: dict, aoi_ids: list[str], defaults: dict, where: str) -> list[Metric]:
    metrics = []
    for i, m in enumerate(data.get("metrics") or []):
        w = f"{where}: metrics[{i}]"
        aoi_id = _req(m, "aoi", w)
        if aoi_id not in aoi_ids:
            raise ConfigError(f"{w}: AOI {aoi_id!r} is not defined (have {aoi_ids})")
        mtype = m.get("type", "saccade_alignment")
        if mtype not in ("saccade_alignment", "axis_saccades"):
            raise ConfigError(f"{w}: unknown type {mtype!r} (have 'saccade_alignment', 'axis_saccades')")
        window = m.get("window")
        if window is not None and int(window) < 1:
            raise ConfigError(f"{w}: window must be at least 1, or null for all saccades")
        axis, center = "", None
        if mtype == "axis_saccades":
            axis = str(_req(m, "axis", w))
            if axis not in AXES:
                raise ConfigError(f"{w}: axis must be one of {', '.join(AXES)}")
            if axis in ("radial", "azimuthal"):
                center = tuple(_floats(_req(m, "center", w), 2, w + ".center"))
        metrics.append(Metric(str(_req(m, "id", w)), aoi_id, mtype,
                              float(m.get("min_saccade_deg", defaults.get("min_saccade_deg", 1.5))),
                              None if window is None else int(window), axis, center))
    if len(metrics) > 1:
        raise ConfigError(f"{where}: only one metric per stimulus is supported so far")
    return metrics


def _load_gaze_hint(h: dict, metrics: list[Metric], defaults: dict, w: str) -> Hint:
    """A hint triggered by too few saccades. Settings missing in the stimulus come from the session's
    defaults.gaze_trigger, so that a study has one place for its thresholds."""
    trig = {**(defaults.get("gaze_trigger") or {}), **h["trigger"]}
    metric = next((m for m in metrics if m.id == trig["metric"]), None)
    if metric is None or metric.type != "axis_saccades":
        raise ConfigError(f"{w}: trigger needs a metric of type 'axis_saccades', got {trig['metric']!r}")
    fewer = _req(trig, "fewer_than", w + ".trigger")
    if isinstance(fewer, dict):
        fewer = _req(fewer, metric.axis, w + ".trigger.fewer_than")
    hide = h.get("hide_after_s", trig.get("hide_after_s"))
    if hide is None or float(hide) <= 0:
        raise ConfigError(f"{w}: a hint with a gaze trigger needs hide_after_s")
    highlight = "highlight" in h
    box = _req(h, "highlight" if highlight else "box", w)
    return Hint(
        id=str(_req(h, "id", w)),
        text="" if highlight else str(_req(h, "text", w)).strip(),
        box=tuple(_floats(box, 4, w + (".highlight" if highlight else ".box"))),
        hide_after_s=float(hide),
        highlight=highlight,
        metric=metric.id,
        after_s=float(_req(trig, "after_s", w + ".trigger")),
        fewer_than=int(fewer),
        min_valid=float(trig.get("min_valid", 0.0)),
    )


def _read_yaml(path: Path) -> dict:
    if not path.is_file():
        raise ConfigError(f"File not found: {path}")
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: expected a mapping at top level")
    return data


def _req(d: dict, key: str, where: str):
    if key not in d:
        raise ConfigError(f"{where}: missing '{key}'")
    return d[key]


def _floats(seq, n: int, where: str) -> list[float]:
    try:
        vals = [float(v) for v in seq]
    except (TypeError, ValueError):
        raise ConfigError(f"{where}: expected {n} numbers, got {seq!r}") from None
    if len(vals) != n:
        raise ConfigError(f"{where}: expected {n} numbers, got {len(vals)}")
    return vals
