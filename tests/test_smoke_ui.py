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


def test_divergence_score_freezes_until_space(qapp, tmp_path, monkeypatch):
    """SPACE ends a field -> frozen score box; SPACE again -> next field."""
    monkeypatch.setenv("TOBII_ADAPT_DATA", str(tmp_path))
    source = ScriptedSource()
    monkeypatch.setattr(app_mod, "make_source", lambda kind, **kw: source)
    monkeypatch.setattr(app_mod.QMessageBox, "critical", lambda *a: pytest.fail(f"error dialog: {a}"))
    # The virtual test screen is tiny; use a width that makes arrows ~2.5 deg apart, as on a real one.
    monkeypatch.setattr(app_mod, "_screen_width_mm", lambda source, screen: (527.0, "test"))
    cfg = RunConfig(participant="T03", session_path=str(ROOT / "stimuli" / "divergence.yaml"),
                    source="mouse", prolab=False, calibrate=False, debug=True)
    win = app_mod.prepare_run(cfg)
    win.show()
    sent = []
    win.recorder.event = lambda t, kind, value="": sent.append((kind, value))
    QTest.keyClick(win, Qt.Key.Key_Space)  # start -> field A

    layout = win.engine.layout

    def look(points, t):
        for x, y in points:
            sx, sy = layout.image_to_screen_px(x / 1920, y / 1080)
            for _ in range(20):
                source.push(GazeSample(t, sx / layout.screen_w, sy / layout.screen_h, True))
                t += 10_000
        return t

    # Five columns to the right, then three arrows up: 4 horizontal and 3 vertical saccades.
    t = look([(480 + 160 * i, 860) for i in range(5)] + [(1120, 860 - 160 * i) for i in range(1, 4)], source.now_us())
    QTest.qWait(50)
    QTest.keyClick(win, Qt.Key.Key_Space)  # freeze
    assert win.mode == "stimulus" and win.index == 0 and win.frozen_t is not None
    result = win.engine.metrics["axis_alignment"].result()
    assert result["n"] == 7 and result["score"] > 0.99
    assert result["horizontal"] == pytest.approx(4 / 7, abs=0.001)
    assert "__feedback__" in win.current.media.name and win.live_image is not None

    look([(480, 260), (1120, 860), (480, 260)], t)  # diagonal looks while frozen must not change anything
    QTest.qWait(50)
    assert win.engine.metrics["axis_alignment"].result() == result

    QTest.keyClick(win, Qt.Key.Key_Space)  # -> field B, fresh score
    assert win.index == 1 and win.frozen_t is None
    assert win.engine.metrics["axis_alignment"].result()["n"] == 0
    for _ in range(4):  # freeze B, field C, freeze C, end
        QTest.keyClick(win, Qt.Key.Key_Space)
    assert win.mode == "end"
    session_dir = win.log.dir
    win.close()

    events = list(csv.DictReader(open(session_dir / "events.csv", encoding="utf-8")))
    results = [json.loads(e["detail"]) for e in events if e["kind"] == "metric_result"]
    assert len(results) == 3 and results[0] == result and results[1]["score"] is None
    texts = [json.loads(e["detail"]).get("live_text", "") for e in events if e["kind"] == "display"]
    assert any("Score: 1.00" in x and "Blicksprünge: 7" in x for x in texts)
    assert any("Score: --" in x and "Blicksprünge: 0" in x for x in texts)
    assert len([k for k, _ in sent if k == "MetricResult"]) == 3
    gaze = list(csv.DictReader(open(session_dir / "gaze.csv")))
    assert sum(r["hint"] == "feedback" for r in gaze) == 60
    meta = json.loads((session_dir / "meta.json").read_text(encoding="utf-8"))
    assert meta["visual_angle"]["px_per_deg"] > 0


def test_launcher_lists_bundled_sessions(qapp, tmp_path):
    from tobii_adapt.ui.launcher import Launcher

    dlg = Launcher(RunConfig(participant="T04"), auto_check_updates=False)
    names = [dlg.session.itemText(i) for i in range(dlg.session.count())]
    assert names == ["Medusa", "Divergenz von Vektorfeldern",
                     "Partielle Ableitungen 1: Lernphase", "Partielle Ableitungen 2: Transfer"]
    assert dlg.session.currentText() == "Medusa"
    dlg.session.setCurrentIndex(1)
    dlg._accept()
    assert Path(dlg.cfg.session_path).name == "divergence.yaml"

    own = tmp_path / "own.yaml"
    own.write_text("title: Mine\nstimuli: [x]\n")
    dlg = Launcher(RunConfig(session_path=str(own)), auto_check_updates=False)
    assert dlg.session.currentText().startswith("Mine") and dlg.session.currentData() == str(own)
