"""Webcam gaze with a simulated camera. Needs neither a camera nor the webcam extra."""

import json
import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from tobii_adapt import app as app_mod  # noqa: E402
from tobii_adapt.gaze import webcam  # noqa: E402
from tobii_adapt.gaze.base import GazeSample  # noqa: E402
from tobii_adapt.gaze.replay import ReplaySource  # noqa: E402
from tobii_adapt.stimuli import Aoi, GazeEngine, Hint, Layout, Stimulus  # noqa: E402
from tobii_adapt.ui.launcher import Launcher, RunConfig  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SPACE = Qt.Key.Key_Space


# -- engine --------------------------------------------------------------------------

BOX = Aoi("box", ((0.4, 0.4), (0.6, 0.4), (0.6, 0.6), (0.4, 0.6)))


def fires(point, step_us=10_000, ms=600, **kw):
    """Does looking at `point` for `ms` trigger a hint with 500 ms dwell? Screen: 2000 x 1000 px."""
    st = Stimulus("s", Path("."), Path("i.png"), (BOX,), (Hint("h", "t", (0, 0, 0.1, 0.1), "box", 500),))
    e = GazeEngine(st, Layout(2000, 1000, 2000, 1000), **kw)
    return any(ev.kind == "hint_show" for t in range(0, ms * 1000 + 1, step_us)
               for ev in e.process(GazeSample(t, *point, True)))


def test_tolerance_widens_aois_equally_on_all_sides():
    assert fires((0.5, 0.5)) and not fires((0.62, 0.5))  # 40 px outside
    assert fires((0.62, 0.5), tolerance_px=50) and fires((0.5, 0.64), tolerance_px=50)  # 40 px, both directions
    assert not fires((0.63, 0.5), tolerance_px=50) and not fires((0.5, 0.66), tolerance_px=50)  # 60 px
    assert not fires((0.62, 0.64), tolerance_px=50)  # corners are round: 57 px


def test_slow_camera_gets_full_dwell():
    step = 1_000_000 // 15
    assert not fires((0.5, 0.5), step)  # capped at 50 ms per sample
    assert fires((0.5, 0.5), step, max_step_us=webcam.WebcamSource.max_step_us)


# -- complete run ----------------------------------------------------------------------


class Player:
    """Stands in for camera and face tracker: the "image" is where the player looks."""

    def __init__(self):
        self.look = (0.5, 0.5)
        self.eyes = True
        self.broken = False

    def read(self):
        time.sleep(0.01)
        return not self.broken, self.look

    def release(self):
        self.broken = True

    def extract_features(self, image):
        return (image if self.eyes else None), False


@pytest.fixture
def player(monkeypatch, tmp_path):
    p = Player()
    monkeypatch.setenv("TOBII_ADAPT_DATA", str(tmp_path))
    monkeypatch.setattr(webcam, "open_camera", lambda which="0": (p, p))
    monkeypatch.setattr(webcam, "train", lambda *a: None)
    monkeypatch.setattr(webcam, "predict", lambda est, f: (f[0] + 0.05, f[1] - 0.03))  # constant shift
    monkeypatch.setattr(webcam, "SETTLE_S", 0.03)
    monkeypatch.setattr(webcam, "CAPTURE_S", 0.12)
    monkeypatch.setattr(webcam, "TIMEOUT_S", 0.4)
    monkeypatch.setattr(app_mod, "_screen_width_mm", lambda source, screen: (380.0, "test"))
    return p


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def wait(condition, timeout_ms=8000):
    end = time.monotonic() + timeout_ms / 1000
    while not condition():
        assert time.monotonic() < end, "timed out"
        QTest.qWait(5)


def calibrate(win, player):
    cal = win.calibration
    wait(cal.source.camera.eyes_seen)
    QTest.keyClick(win, SPACE)
    assert cal.state == "dots"

    def follow():
        if cal.state == "dots" and not cal.run.done:
            player.look = (cal.run.dot.x, cal.run.dot.y)
        return cal.state != "dots"

    wait(follow)
    return cal


def start(player, session="medusa.yaml"):
    cfg = RunConfig(participant="W01", session_path=str(ROOT / "stimuli" / session), source="webcam",
                    prolab=False, calibrate=False)  # calibrates anyway
    win = app_mod.prepare_run(cfg)
    win.show()
    return win


@pytest.mark.parametrize("target, hint", [((1324 / 1672, 548 / 941), "won"), ((819 / 1672, 307 / 941), "lost")])
def test_medusa_with_webcam(qapp, player, target, hint):
    win = start(player)
    cal = calibrate(win, player)
    assert cal.state == "result" and cal.info["status"] == "ok", cal.message
    assert win.source.shift == pytest.approx((0.05, -0.03), abs=1e-6)
    assert cal.info["error_deg"] < 0.01 and win.source.aoi_tolerance_deg == webcam.MIN_TOLERANCE_DEG

    for _ in range(3):  # accept, start -> instructions, -> Medusa
        player.look = (0.1, 0.9)
        QTest.keyClick(win, SPACE)
    assert win.session.stimuli[win.index].id == "medusa"
    assert win.engine.tolerance_px == pytest.approx(2 * win.px_per_deg)
    QTest.qWait(100)
    assert win.engine.current_hint is None

    layout = win.engine.layout
    x, y = layout.image_to_screen_px(*target)
    # 1.5 deg beside the target: only a hit because of the tolerance
    player.look = ((x + 1.5 * win.px_per_deg) / layout.screen_w, y / layout.screen_h)
    wait(lambda: win.engine.current_hint is not None)
    assert win.engine.current_hint.id == hint
    session_dir = win.log.dir
    win.close()

    meta = json.loads((session_dir / "meta.json").read_text())
    assert meta["gaze_source"]["source"] == "webcam" and meta["calibration"]["aoi_tolerance_deg"] == 2.0
    replay = ReplaySource(session_dir / "gaze.csv")  # evaluated like the original
    assert replay.aoi_tolerance_deg == 2.0 and replay.max_step_us == webcam.WebcamSource.max_step_us


def test_lost_eyes_during_calibration_can_be_retried(qapp, player):
    win = start(player)
    cal = win.calibration
    wait(cal.source.camera.eyes_seen)
    QTest.keyClick(win, SPACE)
    player.eyes = False
    wait(lambda: cal.state == "error")
    assert "not seen" in cal.message
    player.eyes = True
    QTest.keyClick(win, Qt.Key.Key_R)
    assert calibrate(win, player).state == "result"
    QTest.keyClick(win, Qt.Key.Key_Escape)
    assert win.mode == "end"
    win.close()


def test_unplugged_camera_ends_the_session(qapp, player):
    win = start(player)
    calibrate(win, player)
    for _ in range(2):
        QTest.keyClick(win, SPACE)
    assert win.mode == "stimulus"
    player.broken = True
    wait(lambda: win.mode == "end")
    assert "camera" in win.message
    win.close()


def test_score_sessions_need_an_eye_tracker(qapp, player, monkeypatch):
    shown = []
    monkeypatch.setattr(app_mod.QMessageBox, "critical", lambda *a: shown.append(a[2]))
    cfg = RunConfig(participant="W02", session_path=str(ROOT / "stimuli" / "divergence.yaml"), source="webcam")
    assert app_mod.prepare_run(cfg) is None
    assert "eye tracker" in shown[0]


def test_launcher_offers_webcam_only_from_source(qapp, monkeypatch):
    dlg = Launcher(RunConfig(participant="W03", source="webcam", prolab=True), auto_check_updates=False)
    dlg._accept()
    assert dlg.cfg.source == "webcam" and not dlg.cfg.prolab
    monkeypatch.setattr("tobii_adapt.ui.launcher.paths.is_frozen", lambda: True)
    monkeypatch.setattr("tobii_adapt.ui.launcher.paths.bundled_session_files", lambda: [])
    dlg = Launcher(RunConfig(session_path=str(ROOT / "stimuli" / "medusa.yaml")), auto_check_updates=False)
    assert dlg.source.findData("webcam") == -1 and dlg.source.currentData() == "tobii"
