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


@dataclass(frozen=True)
class Metric:
    """A gaze score computed while the stimulus is shown. See saccades.py."""

    id: str
    aoi: str  # only saccades within this AOI count
    type: str = "saccade_alignment"
    min_saccade_deg: float = 1.5  # shorter ones are ignored: noise dominates their direction
    window: int | None = None  # score over the last N saccades; None: all of this stimulus


FEEDBACK_ID = "feedback"  # state name of the feedback box, next to the hint ids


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


@dataclass(frozen=True)
class Session:
    title: str
    path: Path
    stimuli: tuple[Stimulus, ...]
    background: str = "#FFFFFF"
    hint_style: HintStyle = field(default_factory=HintStyle)
    viewing_distance_cm: float = 65.0  # converts pixels to degrees of visual angle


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
    return Session(
        title=str(data.get("title", path.stem)),
        path=path,
        stimuli=stimuli,
        background=str(data.get("background", "#FFFFFF")),
        hint_style=style,
        viewing_distance_cm=float(data.get("viewing_distance_cm", 65.0)),
    )


def session_title(path: str | Path) -> str:
    """Title for the start dialog. Does not check the stimuli; falls back to the file name."""
    path = Path(path)
    try:
        return str(_read_yaml(path).get("title", path.stem))
    except (ConfigError, OSError, yaml.YAMLError):
        return path.stem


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

    hints = []
    for i, h in enumerate(data.get("hints") or []):
        w = f"{where}: hints[{i}]"
        trig = _req(h, "trigger", w)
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

    metrics = []
    for i, m in enumerate(data.get("metrics") or []):
        w = f"{where}: metrics[{i}]"
        aoi_id = _req(m, "aoi", w)
        if aoi_id not in aoi_ids:
            raise ConfigError(f"{w}: AOI {aoi_id!r} is not defined (have {aoi_ids})")
        mtype = m.get("type", "saccade_alignment")
        if mtype != "saccade_alignment":
            raise ConfigError(f"{w}: unknown type {mtype!r} (have 'saccade_alignment')")
        window = m.get("window")
        if window is not None and int(window) < 1:
            raise ConfigError(f"{w}: window must be at least 1, or null for all saccades")
        metrics.append(Metric(str(_req(m, "id", w)), aoi_id, mtype, float(m.get("min_saccade_deg", 1.5)),
                              None if window is None else int(window)))
    if len(metrics) > 1:
        raise ConfigError(f"{where}: only one metric per stimulus is supported so far")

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
