import math
from pathlib import Path

from tobii_adapt.gaze.base import GazeSample
from tobii_adapt.stimuli import Aoi, GazeEngine, Hint, Layout, Stimulus

# Image == screen, so screen-normalized == image-normalized.
LAYOUT = Layout(1000, 1000, 1000, 1000)
BOX = Aoi("box", ((0.4, 0.4), (0.6, 0.4), (0.6, 0.6), (0.4, 0.6)))
OTHER = Aoi("other", ((0.0, 0.0), (0.2, 0.0), (0.2, 0.2), (0.0, 0.2)))
IN, OUT = (0.5, 0.5), (0.9, 0.9)
STEP = 10_000  # 100 Hz


def stim(*hints, grace_ms=100):
    return Stimulus("s", Path("."), Path("img.png"), (BOX, OTHER), tuple(hints), grace_ms=grace_ms)


def hint(id="h", aoi="box", dwell_ms=300, once=True, hide_after_s=None, final=False):
    return Hint(id, "text", (0.7, 0.1, 0.2, 0.1), aoi, dwell_ms, once, hide_after_s, final)


def feed(engine, pattern, t0=0):
    """pattern: list of (point or None for invalid, n_samples). Returns (events, end time)."""
    events, t = [], t0
    for pt, n in pattern:
        for _ in range(n):
            s = GazeSample(t, *pt, True) if pt else GazeSample(t, math.nan, math.nan, False)
            events += engine.process(s)
            t += STEP
    return events, t


def kinds(events):
    return [(e.kind, e.target) for e in events]


def test_hint_fires_after_dwell():
    e = GazeEngine(stim(hint(dwell_ms=300)), LAYOUT)
    ev, _ = feed(e, [(IN, 31)])  # 30 steps * 10 ms = 300 ms dwell
    assert ("hint_show", "h") in kinds(ev)
    assert e.current_hint.id == "h"


def test_no_hint_before_dwell():
    e = GazeEngine(stim(hint(dwell_ms=300)), LAYOUT)
    ev, _ = feed(e, [(IN, 30)])  # 290 ms
    assert ("hint_show", "h") not in kinds(ev)


def test_short_excursion_within_grace_keeps_dwell():
    e = GazeEngine(stim(hint(dwell_ms=300), grace_ms=100), LAYOUT)
    ev, _ = feed(e, [(IN, 20), (OUT, 5), (IN, 12)])
    assert ("hint_show", "h") in kinds(ev)
    assert kinds(ev).count(("aoi_enter", "box")) == 1


def test_leaving_longer_than_grace_resets_dwell():
    e = GazeEngine(stim(hint(dwell_ms=300), grace_ms=100), LAYOUT)
    ev, _ = feed(e, [(IN, 20), (OUT, 15), (IN, 20)])
    assert ("hint_show", "h") not in kinds(ev)
    assert ("aoi_exit", "box") in kinds(ev)


def test_invalid_samples_pause_dwell():
    e = GazeEngine(stim(hint(dwell_ms=300), grace_ms=100), LAYOUT)
    # a 300 ms blink in the middle neither resets nor counts
    ev, _ = feed(e, [(IN, 16), (None, 30), (IN, 15)])
    assert ("hint_show", "h") in kinds(ev)
    assert ("aoi_exit", "box") not in kinds(ev)


def test_dropped_samples_do_not_count_as_long_dwell():
    e = GazeEngine(stim(hint(dwell_ms=300)), LAYOUT)
    e.process(GazeSample(0, *IN, True))
    ev = e.process(GazeSample(1_000_000, *IN, True))  # 1 s gap
    assert ("hint_show", "h") not in kinds(ev)


def test_once_hint_does_not_refire():
    e = GazeEngine(stim(hint(dwell_ms=100, once=True), grace_ms=50), LAYOUT)
    ev, _ = feed(e, [(IN, 20), (OUT, 10), (IN, 20)])
    assert kinds(ev).count(("hint_show", "h")) == 1


def test_repeatable_hint_rearms_after_leaving():
    e = GazeEngine(stim(hint(dwell_ms=100, once=False), grace_ms=50), LAYOUT)
    ev, _ = feed(e, [(IN, 20), (OUT, 10), (IN, 20)])
    assert kinds(ev).count(("hint_show", "h")) == 2


def test_new_hint_replaces_current():
    e = GazeEngine(stim(hint("a", "box", 100), hint("b", "other", 100)), LAYOUT)
    ev, _ = feed(e, [(IN, 15), ((0.1, 0.1), 15)])
    k = kinds(ev)
    assert k.index(("hint_hide", "a")) < k.index(("hint_show", "b"))
    assert e.current_hint.id == "b"


def test_hint_timeout():
    e = GazeEngine(stim(hint(dwell_ms=100, hide_after_s=0.5)), LAYOUT)
    ev, t = feed(e, [(IN, 15)])
    assert e.current_hint is not None
    ev = e.tick(t + 600_000)
    assert kinds(ev) == [("hint_hide", "h")]
    assert e.current_hint is None


def test_finish_closes_visits_and_hint():
    e = GazeEngine(stim(hint(dwell_ms=100)), LAYOUT)
    _, t = feed(e, [(IN, 20)])
    ev = e.finish(t)
    assert ("aoi_exit", "box") in kinds(ev)
    assert ("hint_hide", "h") in kinds(ev)
    exit_ev = next(x for x in ev if x.kind == "aoi_exit")
    assert exit_ev.detail["dwell_ms"] == 190.0


def test_letterboxed_layout_hit_test():
    # 16:9 image on a 16:10 screen -> bars top and bottom
    layout = Layout(1920, 1200, 1920, 1080)
    e = GazeEngine(stim(hint(dwell_ms=50)), layout)
    # image center (0.5, 0.5) is screen center as well
    ev, _ = feed(e, [((0.5, 0.5), 10)])
    assert ("aoi_enter", "box") in kinds(ev)
    # image v=0.41 is inside the box; on screen that's y = (60 + 0.41*1080)/1200
    e2 = GazeEngine(stim(), layout)
    ev2, _ = feed(e2, [((0.5, (60 + 0.41 * 1080) / 1200), 2)])
    assert ("aoi_enter", "box") in kinds(ev2)
    e3 = GazeEngine(stim(), layout)
    ev3, _ = feed(e3, [((0.5, (60 + 0.39 * 1080) / 1200), 2)])
    assert ("aoi_enter", "box") not in kinds(ev3)


def test_per_aoi_grace_overrides_stimulus_grace():
    long_box = Aoi("box", BOX.polygon, grace_ms=500)
    st = Stimulus("s", Path("."), Path("img.png"), (long_box, OTHER), (hint(dwell_ms=300),), grace_ms=100)
    # 200 ms outside would reset with the stimulus grace (100 ms), but not with the AOI's 500 ms
    ev, _ = feed(GazeEngine(st, LAYOUT), [(IN, 16), (OUT, 20), (IN, 16)])
    assert ("hint_show", "h") in kinds(ev)
    ev, _ = feed(GazeEngine(stim(hint(dwell_ms=300), grace_ms=100), LAYOUT), [(IN, 16), (OUT, 20), (IN, 16)])
    assert ("hint_show", "h") not in kinds(ev)


def test_final_hint_blocks_all_later_hints():
    e = GazeEngine(stim(hint("lost", "box", 100, final=True), hint("won", "other", 100, once=False)), LAYOUT)
    ev, _ = feed(e, [(IN, 15), ((0.1, 0.1), 30), (OUT, 10), ((0.1, 0.1), 30)])
    k = kinds(ev)
    assert k.count(("hint_show", "lost")) == 1
    assert ("hint_show", "won") not in k
    assert e.current_hint.id == "lost"


def test_hint_text_time_placeholder():
    import pytest

    render = pytest.importorskip("tobii_adapt.ui.render")
    h = Hint("h", "You lasted {time} s.", (0, 0, 0.1, 0.1), "box")
    assert render.hint_text(h) == "You lasted -- s."
    assert render.hint_text(h, render.live_values(12.345)) == "You lasted 12.3 s."
    assert render.is_live(h) and not render.is_live(hint()) and not render.is_live(None)
