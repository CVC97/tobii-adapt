"""Evaluation in tools/webcam_accuracy.py. Needs neither a camera nor the webcam extra."""

import importlib.util
import math
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "webcam_accuracy", Path(__file__).resolve().parents[1] / "tools" / "webcam_accuracy.py")
wa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wa)

DEG = 650 * math.tan(math.radians(1))  # 1 deg in mm at 65 cm


def target(phase, dx=0.0, dy=0.0, n=20, jitter=0.0):
    gaze = [(100 + dx * DEG + (jitter if i % 2 else -jitter) * DEG, 100 + dy * DEG) for i in range(n)]
    return {"phase": phase, "x_mm": 100, "y_mm": 100, "gaze": gaze}


def test_error_and_precision_in_degrees():
    r = wa.evaluate([target("test1", dx=1), target("test2", dy=-3, jitter=0.5)], 650)
    assert r["round_1"]["mean_error_deg"] == pytest.approx(1, abs=0.01)
    assert r["round_2"]["mean_error_deg"] == pytest.approx(3, abs=0.05)
    assert r["overall"]["mean_error_deg"] == pytest.approx(2, abs=0.03)
    assert r["targets"][1]["dy_deg"] < 0  # above the target
    assert r["targets"][1]["precision_deg"] == pytest.approx(0.5, abs=0.01)


def test_missing_data_is_reported_not_averaged():
    r = wa.evaluate([target("test1", dx=1), target("test1", dx=30, n=3)], 650)
    assert r["overall"]["targets_missed"] == 1
    assert r["overall"]["mean_error_deg"] == pytest.approx(1, abs=0.01)
    assert wa.evaluate([target("test1", n=0)], 650)["overall"] is None


@pytest.mark.parametrize("error, width_mm, start", [
    (1.5, 527, "Good"), (2.5, 527, "Borderline"), (4, 527, "Too"),
    (2.5, 380, "Too"),  # the same error covers more of a smaller screen
])
def test_verdict(error, width_mm, start):
    assert wa.verdict(wa.evaluate([target("test1", dx=error)], 650)["overall"], 650, width_mm).startswith(start)


def test_medusa_positions_are_tested():
    """Two test dots lie in the game's AOIs, and no test dot is a calibration dot."""
    from tobii_adapt.stimuli.model import load_stimulus

    st = load_stimulus(Path(__file__).resolve().parents[1] / "stimuli" / "medusa")
    for aoi in st.aois:
        assert any(aoi.contains(*p) for p in wa.TEST), aoi.id
    assert not set(wa.TEST) & set(wa.CALIBRATION_POINTS)
