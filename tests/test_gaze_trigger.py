"""Hints triggered by too few saccades along one axis, and the yoked/no-hint modes."""

import math
from pathlib import Path

import pytest

from tobii_adapt.gaze.base import GazeSample
from tobii_adapt.stimuli import Aoi, ConfigError, GazeEngine, Hint, Layout, Metric, ScheduledHint, Stimulus, load_session
from tobii_adapt.stimuli.saccades import AxisSaccades, Fixation, Saccade

LAYOUT = Layout(1000, 1000, 1000, 1000)
FIELD = Aoi("field", ((0, 0), (1, 0), (1, 1), (0, 1)))
STEP = 10_000


def stim(axis="vertical", fewer_than=3, min_valid=0.5):
    hint = Hint("cue", "", (0.4, 0, 0.1, 1), hide_after_s=1.0, highlight=True, metric="m", after_s=2.0,
                fewer_than=fewer_than, min_valid=min_valid)
    return Stimulus("s", Path("."), Path("i.png"), (FIELD,), (hint,), advance="time", advance_after_s=5,
                    metrics=(Metric("m", "field", "axis_saccades", axis=axis),))


def run(engine, points, end_s=4.0, fix=25, t0=0, lost=()):
    """Look at each point for fix samples, the last one until end_s. lost: (start, end) in s without valid gaze."""
    events, t, engine.onset_us = [], t0, t0
    while t - t0 < end_s * 1e6:
        k = min(len(points) - 1, (t - t0) // (fix * STEP))
        s = (t - t0) / 1e6
        ok = not any(a <= s < b for a, b in lost)
        events += engine.process(GazeSample(t, *points[k], True) if ok else GazeSample.invalid(t))
        t += STEP
    return events


def shown(events):
    return [((e.t_us) / 1e6, e.kind) for e in events if e.kind in ("hint_show", "hint_hide")]


def decision(events):
    found = [e.detail for e in events if e.kind == "hint_decision"]
    assert len(found) == 1
    return found[0]


COLUMN = [(0.5, 0.1 + 0.1 * i) for i in range(6)]  # 5 vertical saccades
ROW = [(0.1 + 0.1 * i, 0.5) for i in range(6)]


def test_hint_only_without_saccades_along_the_axis():
    ev = run(GazeEngine(stim(), LAYOUT, 40), ROW)
    assert decision(ev)["needed"] is True and decision(ev)["matching"] == 0
    assert shown(ev) == [(pytest.approx(2.0, abs=0.02), "hint_show"), (pytest.approx(3.0, abs=0.02), "hint_hide")]
    ev = run(GazeEngine(stim(), LAYOUT, 40), COLUMN)
    assert decision(ev)["needed"] is False and shown(ev) == []


def test_latest_saccade_counts_although_its_fixation_is_not_over():
    ev = run(GazeEngine(stim(fewer_than=5), LAYOUT, 40), COLUMN)  # the last fixation lasts until the end
    assert decision(ev)["matching"] == 5 and decision(ev)["needed"] is False


def test_lost_tracking_is_no_reason_for_a_hint():
    ev = run(GazeEngine(stim(), LAYOUT, 40), ROW, lost=[(0.2, 1.6)])
    assert decision(ev)["needed"] is None and shown(ev) == []


def test_check_runs_even_without_any_samples():
    e = GazeEngine(stim(), LAYOUT, 40)
    e.onset_us = 0
    assert e.tick(1_900_000) == []
    assert [x.kind for x in e.tick(2_000_000)] == ["hint_decision"] and e.decisions["cue"]["needed"] is None


def test_yoked_follows_the_schedule_not_the_gaze():
    e = GazeEngine(stim(), LAYOUT, 40, hint_mode="yoked", schedule=(ScheduledHint("cue", 2500, 3200),))
    ev = run(e, COLUMN, t0=7_000_000)
    assert shown(ev) == [(pytest.approx(9.5, abs=0.02), "hint_show"), (pytest.approx(10.2, abs=0.02), "hint_hide")]
    assert decision(ev)["needed"] is False
    ev = run(GazeEngine(stim(), LAYOUT, 40, hint_mode="yoked"), ROW)  # the partner needed no hint
    assert shown(ev) == [] and decision(ev)["needed"] is True


def test_no_hint_mode_still_logs_the_decision():
    ev = run(GazeEngine(stim(), LAYOUT, 40, hint_mode="none"), ROW)
    assert shown(ev) == [] and decision(ev)["needed"] is True


def test_gaze_before_onset_is_ignored():
    e = GazeEngine(stim(), LAYOUT, 40)
    e.onset_us = 1_000_000
    for i, (x, y) in enumerate(COLUMN):
        for k in range(15):
            e.process(GazeSample((i * 15 + k) * STEP, x, y, True))
    assert e.valid_us == 0 and e.metrics["m"].matching_now() == 0


@pytest.mark.parametrize("axis, deg_on_circle, expected", [
    ("azimuthal", (30, 60), True), ("radial", (30, 60), False), ("azimuthal", (100, 130), True)])
def test_polar_axes(axis, deg_on_circle, expected):
    m = AxisSaccades(lambda x, y: True, 40, axis, center=(500, 500))
    a, b = (Fixation(0, 1, 500 + 300 * math.cos(math.radians(d)), 500 - 300 * math.sin(math.radians(d)), 1)
            for d in deg_on_circle)
    s = Saccade(a, b, 4.0, math.degrees(math.atan2(a.y - b.y, b.x - a.x)) % 360, "")
    assert m.matches(s) is expected
    out = Fixation(0, 1, 500 + 1.4 * (a.x - 500), 500 + 1.4 * (a.y - 500), 1)
    radial = Saccade(a, out, 4.0, deg_on_circle[0], "")
    assert m.matches(radial) is not expected


CONFIG = """
id: s1
image: img.png
aois: [{id: a, rect: [0, 0, 1, 1]}]
metrics: [{id: m, aoi: a, type: axis_saccades, axis: vertical}]
hints: [{id: h, highlight: [0, 0, 0.1, 1], trigger: {metric: m}}]
"""
DEFAULTS = ("defaults: {advance: {after_s: %s}, gaze_trigger: "
            "{after_s: 8, fewer_than: {horizontal: 7, vertical: 4}, hide_after_s: 5}}\n")


def write(tmp_path, stimulus, session):
    (tmp_path / "s1").mkdir()
    (tmp_path / "s1" / "img.png").write_bytes(b"x")
    (tmp_path / "s1" / "stimulus.yaml").write_text(stimulus)
    (tmp_path / "session.yaml").write_text("stimuli: [s1]\n" + session)
    return tmp_path / "session.yaml"


def test_thresholds_come_from_the_session(tmp_path):
    s = load_session(write(tmp_path, CONFIG, DEFAULTS % 20))
    h = s.stimuli[0].hints[0]
    assert s.adaptive and h.highlight and (h.fewer_than, h.after_s, h.hide_after_s) == (4, 8, 5)


@pytest.mark.parametrize("stimulus, session, message", [
    (CONFIG, DEFAULTS % 12, "still be visible"),
    (CONFIG + "advance: key\n", DEFAULTS % 20, "advance must be"),
    (CONFIG.replace("axis: vertical", "axis: up"), DEFAULTS % 20, "axis must be"),
    (CONFIG.replace("axis: vertical", "axis: radial"), DEFAULTS % 20, "center"),
    (CONFIG + "task: {quantity: q, correct: maybe}\n", DEFAULTS % 20, "correct must be"),
    (CONFIG + "task: {quantity: q, correct: zero}\n", DEFAULTS % 20, "missing 'answer'"),
])
def test_config_errors(tmp_path, stimulus, session, message):
    with pytest.raises(ConfigError, match=message):
        load_session(write(tmp_path, stimulus, session))
