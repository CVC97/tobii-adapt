"""End-to-end run of the experiment window, headless, with a scripted gaze source."""

import csv
import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from tobii_adapt import app as app_mod  # noqa: E402
from tobii_adapt.gaze.base import GazeSample, GazeSource  # noqa: E402
from tobii_adapt.stimuli import load_session  # noqa: E402
from tobii_adapt.ui.launcher import RunConfig  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class ScriptedSource(GazeSource):
    name = "scripted"

    def start(self):
        pass

    def stop(self):
        pass

    def dwell(self, x, y, ms, step_ms=10):
        t = self.now_us()
        for i in range(int(ms / step_ms)):
            self.push(GazeSample(t + i * step_ms * 1000, x, y, True))


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def test_full_run(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("TOBII_ADAPT_DATA", str(tmp_path))
    source = ScriptedSource()
    monkeypatch.setattr(app_mod, "make_source", lambda kind, **kw: source)
    monkeypatch.setattr(app_mod.QMessageBox, "critical", lambda *a: pytest.fail(f"error dialog: {a}"))

    # Own session file, so the test does not depend on what the bundled session files list.
    session_file = tmp_path / "session.yaml"
    session_file.write_text(f"title: Smoke test\nstimuli:\n  - {(ROOT / 'stimuli' / 'example_xt_graph').as_posix()}\n")
    cfg = RunConfig(participant="T01", session_path=str(session_file),
                    source="mouse", prolab=False, calibrate=False)
    win = app_mod.prepare_run(cfg)
    assert win is not None
    win.show()
    QTest.keyClick(win, Qt.Key.Key_Space)  # start
    assert win.mode == "stimulus"

    # Dwell on the y-axis AOI long enough for the "value_vs_slope" hint (800 ms).
    st = load_session(cfg.session_path).stimuli[0]
    x0, y0 = st.aoi("y_axis").polygon[0]
    x2, y2 = st.aoi("y_axis").polygon[2]
    layout = win.engine.layout
    px, py = layout.image_to_screen_px((x0 + x2) / 2, (y0 + y2) / 2)
    source.dwell(px / layout.screen_w, py / layout.screen_h, ms=1000)
    QTest.qWait(100)
    assert win.engine.current_hint is not None and win.engine.current_hint.id == "value_vs_slope"
    assert "value_vs_slope" in win.current.media.name

    QTest.keyClick(win, Qt.Key.Key_Space)  # next -> end of session
    assert win.mode == "end"
    session_dir = win.log.dir
    win.close()

    meta = json.loads((session_dir / "meta.json").read_text())
    assert meta["participant"] == "T01" and "ended" in meta
    events = list(csv.DictReader(open(session_dir / "events.csv")))
    kinds = [e["kind"] for e in events]
    for k in ("session_start", "stimulus_start", "aoi_enter", "hint_show", "display", "stimulus_end", "session_end"):
        assert k in kinds, k
    gaze = list(csv.DictReader(open(session_dir / "gaze.csv")))
    assert len(gaze) == 100
    assert any(r["hint"] == "value_vs_slope" for r in gaze)
    assert len(list((session_dir / "media").glob("*.png"))) == 3
    assert (session_dir / "config" / "example_xt_graph.stimulus.yaml").is_file()


def test_medusa_game_shows_time(qapp, tmp_path, monkeypatch):
    """Instructions -> Medusa; finding the shield shows the live hint with the elapsed time."""
    monkeypatch.setenv("TOBII_ADAPT_DATA", str(tmp_path))
    source = ScriptedSource()
    monkeypatch.setattr(app_mod, "make_source", lambda kind, **kw: source)
    monkeypatch.setattr(app_mod.QMessageBox, "critical", lambda *a: pytest.fail(f"error dialog: {a}"))

    session_file = tmp_path / "session.yaml"
    session_file.write_text("title: Medusa test\nstimuli:\n"
                            + "".join(f"  - {(ROOT / 'stimuli' / n).as_posix()}\n" for n in ("instructions", "medusa")))
    cfg = RunConfig(participant="T02", session_path=str(session_file), source="mouse", prolab=False, calibrate=False)
    win = app_mod.prepare_run(cfg)
    win.show()
    QTest.keyClick(win, Qt.Key.Key_Space)  # start -> instructions
    assert win.session.stimuli[win.index].id == "instructions"
    QTest.keyClick(win, Qt.Key.Key_Space)  # -> medusa
    assert win.session.stimuli[win.index].id == "medusa"
    assert win.live_image is None

    # Look at the shield centre long enough. The dwell time comes from the stimulus file,
    # so tuning the game's difficulty does not break this test.
    dwell_ms = next(h.dwell_ms for h in win.session.stimuli[win.index].hints if h.id == "won")
    layout = win.engine.layout
    px, py = layout.image_to_screen_px(1324 / 1672, 548 / 941)
    source.dwell(px / layout.screen_w, py / layout.screen_h, ms=dwell_ms + 200)
    QTest.qWait(100)
    assert win.engine.current_hint is not None and win.engine.current_hint.id == "won"
    assert win.live_image is not None

    QTest.keyClick(win, Qt.Key.Key_Space)  # -> end
    session_dir = win.log.dir
    win.close()

    events = list(csv.DictReader(open(session_dir / "events.csv")))
    shown = next(e for e in events if e["kind"] == "hint_show")
    time_s = json.loads(shown["detail"])["time_s"]
    assert dwell_ms / 1000 - 0.1 < time_s < dwell_ms / 1000 + 1.0
    live = [json.loads(e["detail"]).get("live_text") for e in events if e["kind"] == "display"]
    assert any(t and "--" not in t and "It took you" in t for t in live)
    assert not any(e["kind"] == "hint_show" and e["target"] == "lost" for e in events)
