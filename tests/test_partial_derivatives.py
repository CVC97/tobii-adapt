"""The partial derivative items, and complete runs of IG, KG1 and KG2 in the real window."""

import csv
import importlib.util
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from tobii_adapt import app as app_mod  # noqa: E402
from tobii_adapt.gaze.base import GazeSample, GazeSource  # noqa: E402
from tobii_adapt.stimuli import ANSWERS, load_session  # noqa: E402
from tobii_adapt.ui import launcher as launcher_mod  # noqa: E402
from tobii_adapt.ui.launcher import Launcher, RunConfig  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
LEARNING = ROOT / "stimuli" / "partial_derivatives_1_learning.yaml"
TRANSFER = ROOT / "stimuli" / "partial_derivatives_2_transfer.yaml"


@pytest.fixture(scope="module")
def generator():
    spec = importlib.util.spec_from_file_location("make_pd", ROOT / "tools" / "make_partial_derivative_stimuli.py")
    mod = sys.modules["make_pd"] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def test_items_are_unambiguous(generator):
    generator.check_sets()


def test_check_finds_items_that_ignore_the_axes(generator):
    # Inverting x flips the direction and the component: dFx/dx keeps its sign.
    with pytest.raises(AssertionError, match="ignoring the axes"):
        generator.check(generator.Item("dFx_dx", 1, {}, (0, 0), "x_inverted"))


def test_files_match_the_tables(generator):
    learning = [s for s in load_session(LEARNING).stimuli if s.task]
    transfer = [s for s in load_session(TRANSFER).stimuli if s.task]
    tables = (generator.LEARNING, generator.TRANSFER_AXES + generator.TRANSFER_POLAR)
    for stimuli, items in zip((learning, transfer), tables):
        assert [(s.task.quantity, s.task.correct) for s in stimuli] == [
            (i.asked, generator.SIGNS[i.sign]) for i in items]
        assert [s.metrics[0].axis for s in stimuli] == [generator.saccade_axis(i) for i in items]
    assert all(s.hints for s in learning) and not any(s.hints for s in transfer)


def test_highlight_position_says_nothing_about_the_sign(generator):
    for sign in (-1, 0, 1):
        assert sorted(generator.cue_line(i) for i in generator.LEARNING if i.sign == sign) == [2, 3, 4, 5]


class Source(GazeSource):
    name = "scripted"

    def start(self):
        pass

    def stop(self):
        pass


def wait_for(win, phase, timeout_ms=3000):
    for _ in range(timeout_ms // 5):
        if win.phase == phase:
            return
        QTest.qWait(5)
    pytest.fail(f"still in phase {win.phase!r}, expected {phase!r}")


@pytest.fixture
def study(qapp, tmp_path, monkeypatch):
    """Run a short version of the learning phase; returns a function (participant, group) -> session folder."""
    monkeypatch.setenv("TOBII_ADAPT_DATA", str(tmp_path))
    monkeypatch.setattr(app_mod.QMessageBox, "critical", lambda *a: pytest.fail(f"error dialog: {a}"))
    monkeypatch.setattr(app_mod, "_screen_width_mm", lambda source, screen: (527.0, "test"))
    folder = (ROOT / "stimuli" / "partial_derivatives").as_posix()
    path = tmp_path / "short.yaml"
    path.write_text(f"""
title: Short
fixation_cross_s: 0.1
shuffle_tasks: true
defaults:
  advance: {{after_s: 0.8}}
  gaze_trigger: {{after_s: 0.3, fewer_than: 2, min_valid: 0.5, hide_after_s: 0.2}}
answer: {{prompt: "?", labels: {{negative: neg, zero: "null", positive: pos}}}}
stimuli: [{folder}/intro_learning, {folder}/learn_dFx_dx_pos, {folder}/learn_dFy_dy_zero, {folder}/learn_dFx_dy_neg]
""", encoding="utf-8")

    def run(participant, group, good=()):
        """good: tasks in which the viewer looks along the asked axis."""
        source = Source()
        monkeypatch.setattr(app_mod, "make_source", lambda kind, **kw: source)
        win = app_mod.prepare_run(RunConfig(participant=participant, session_path=str(path), source="mouse",
                                            group=group, prolab=False, calibrate=False))
        win.show()
        media = []
        win.recorder.show_media = lambda name, t: media.append(name)
        QTest.keyClick(win, Qt.Key.Key_Space)
        QTest.keyClick(win, Qt.Key.Key_Space)  # instructions -> first task
        for _ in range(3):
            assert win.phase == "cross"
            stim = win.session.stimuli[win.index]
            wait_for(win, "view")
            QTest.keyClick(win, Qt.Key.Key_Space)  # must not skip the field
            QTest.keyClick(win, Qt.Key.Key_D)  # must not show the overlay
            assert win.phase == "view" and not win.debug
            along = stim.metrics[0].axis == "horizontal"
            layout = win.engine.layout
            for k in range(30):  # three fixations of 100 ms, jumps of more than 1.5 deg
                n = k // 10
                u, v = (0.3 + 0.06 * n, 0.5) if along == (stim.id in good) else (0.43, 0.3 + 0.1 * n)
                x, y = layout.image_to_screen_px(u, v)
                source.push(GazeSample(win.onset_t + k * 10_000, x / layout.screen_w, y / layout.screen_h, True))
            wait_for(win, "answer")
            QTest.keyClick(win, Qt.Key.Key_Space)  # nothing selected yet
            assert win.phase == "answer"
            QTest.keyClick(win, Qt.Key.Key_1)
            QTest.keyClick(win, Qt.Key.Key_1 + ANSWERS.index(stim.task.correct))  # changed my mind
            QTest.keyClick(win, Qt.Key.Key_Space)
        assert win.mode == "end"
        folder = win.log.dir
        win.close()
        return folder, media

    return run


def rows(folder):
    with open(folder / "answers.csv", encoding="utf-8") as f:
        return {r["stimulus"]: r for r in csv.DictReader(f)}


def test_yoked_run_repeats_the_hints_of_the_adaptive_run(study):
    good = "pd_learn_dFy_dy_zero"
    ig_dir, ig_media = study("P01", "IG", good={good})
    ig = rows(ig_dir)
    assert len(ig) == 3 and all(r["is_correct"] == "1" and r["group"] == "IG" for r in ig.values())
    assert {sid for sid, r in ig.items() if r["hint_start_ms"]} == set(ig) - {good}
    assert {sid: r["hint_needed"] for sid, r in ig.items()} == {sid: str(int(sid != good)) for sid in ig}

    # P02 looks the right way everywhere, so would not need any hint, but gets those of P01.
    kg1_dir, kg1_media = study("P02", "KG1", good=set(ig))
    kg1 = rows(kg1_dir)
    assert list(kg1) == list(ig) and kg1_media == ig_media
    for sid, r in kg1.items():
        assert r["hint_needed"] == "0"
        assert bool(r["hint_start_ms"]) == bool(ig[sid]["hint_start_ms"])
        if r["hint_start_ms"]:
            for col in ("hint_start_ms", "hint_end_ms"):
                assert float(r[col]) == pytest.approx(float(ig[sid][col]), abs=60)
    meta = json.loads((kg1_dir / "meta.json").read_text(encoding="utf-8"))
    assert meta["completed"] and meta["study"]["group"] == "KG1" and meta["study"]["partner"] == ig_dir.name
    assert not (kg1_dir / "hint_schedule.json").exists()

    kg2 = rows(study("P03", "KG2")[0])
    assert all(r["hint_start_ms"] == "" and r["hint_needed"] == "1" for r in kg2.values())


def test_launcher_asks_for_the_group(qapp, monkeypatch):
    warned = []
    monkeypatch.setattr(launcher_mod.QMessageBox, "warning", lambda *a: warned.append(a[1]))
    dlg = Launcher(RunConfig(participant="P", session_path=str(LEARNING), source="mouse"), auto_check_updates=False)
    assert dlg.group.isEnabled()
    dlg._accept()
    assert warned == ["Missing group"]
    dlg.group.setCurrentIndex(dlg.group.findData("KG2"))
    dlg._accept()
    assert dlg.cfg.group == "KG2"
    dlg._select_session(str(TRANSFER))
    assert not dlg.group.isEnabled()
    dlg._accept()
    assert dlg.cfg.group == ""
