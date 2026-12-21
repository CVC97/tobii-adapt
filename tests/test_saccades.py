import math
import random

import pytest

from tobii_adapt.stimuli.saccades import Fixation, Saccade, SaccadeAlignment, alignment, sector

PPD = 41.0  # px per degree, 24" full HD at 65 cm


def gaze(points, hz=120, noise_deg=0.1, fix_ms=250, sacc_ms=40, seed=1):
    """Samples (t_us, x, y) for fixations at the given pixel positions, joined by smooth saccades."""
    rng = random.Random(seed)
    step = 1e6 / hz
    out, t = [], 0.0

    def add(x, y):
        nonlocal t
        out.append((int(t), x + rng.gauss(0, noise_deg * PPD), y + rng.gauss(0, noise_deg * PPD)))
        t += step

    for k, (x, y) in enumerate(points):
        if k:
            px, py = points[k - 1]
            n = max(1, round(sacc_ms * 1000 / step))
            for i in range(1, n):
                a = (1 - math.cos(math.pi * i / n)) / 2
                add(px + a * (x - px), py + a * (y - py))
        for _ in range(round(fix_ms * 1000 / step)):
            add(x, y)
    return out


def run(samples, inside=lambda x, y: True, **kw):
    m = SaccadeAlignment(inside, PPD, **kw)
    found = []
    for t, x, y in samples:
        found += m.update(t, x, y, not math.isnan(x))
    found += m.finish()
    return m, [f for f in found if isinstance(f, Fixation)], [s for s in found if isinstance(s, Saccade)]


def test_alignment_values():
    for a in (0, 90, 180, 270):
        assert alignment(a) == pytest.approx(1)
    for a in (45, 135, 225, 315):
        assert alignment(a) == pytest.approx(0)
    assert sum(alignment(a) for a in range(360)) / 360 == pytest.approx(0.5)


def test_sectors():
    assert [sector(a) for a in (0, 20, 45, 90, 135, 180, 270, 350)] == [
        "horizontal", "horizontal", "oblique", "vertical", "oblique", "horizontal", "vertical", "horizontal"]


@pytest.mark.parametrize("hz", [60, 120, 250])
@pytest.mark.parametrize("noise", [0.0, 0.1, 0.2])
def test_finds_every_fixation_despite_noise(hz, noise):
    pts = [(500, 500), (600, 500), (700, 500), (700, 600), (700, 700), (600, 700), (600, 600), (900, 300)]
    m, fix, sac = run(gaze(pts, hz, noise))
    assert len(fix) == len(pts)
    for f, (x, y) in zip(fix, pts, strict=True):
        assert math.hypot(f.x - x, f.y - y) < 0.2 * PPD
    assert m.result()["n"] == len(pts) - 1


def test_angle_convention():
    _, _, sac = run(gaze([(500, 500), (500, 400), (600, 400), (700, 300)], noise_deg=0))
    assert [s.angle_deg for s in sac] == pytest.approx([90, 0, 45], abs=1)  # up, right, up-right


def test_scores_separate_strategies():
    rows = [(500 + 100 * i, 500) for i in range(6)]
    cols = [(1000, 500 - 60 - 100 * i) for i in range(6)]
    grid, _, _ = run(gaze(rows))
    column, _, _ = run(gaze(cols))
    diagonal, _, _ = run(gaze([(500 + 100 * i, 500 + 100 * i) for i in range(6)]))
    assert grid.result()["score"] > 0.9 and grid.result()["horizontal"] == 1
    assert column.result()["score"] > 0.9 and column.result()["vertical"] == 1
    assert diagonal.result()["score"] < 0.1 and diagonal.result()["oblique"] == 1


def test_random_scanning_scores_about_half():
    rng = random.Random(3)
    x, y, pts = 0.0, 0.0, [(0.0, 0.0)]
    for _ in range(400):
        a = rng.uniform(0, 2 * math.pi)
        x, y = x + 150 * math.cos(a), y + 150 * math.sin(a)
        pts.append((x, y))
    m, _, _ = run(gaze(pts))
    assert m.result()["score"] == pytest.approx(0.5, abs=0.06)


def test_outside_and_short_saccades_do_not_count():
    pts = [(100, 100), (500, 500), (600, 500), (600, 540)]  # from outside, counted, ~1 deg
    m, _, sac = run(gaze(pts, noise_deg=0.02, sacc_ms=25), inside=lambda x, y: x > 400)
    assert [s.rejected for s in sac] == ["outside_aoi", "", "short"]
    assert m.result()["n"] == 1


def test_long_data_loss_breaks_the_saccade_chain():
    a = gaze([(500, 500)], noise_deg=0)
    b = [(t + a[-1][0] + 900_000, x, y) for t, x, y in gaze([(700, 500)], noise_deg=0)]
    lost = [(a[-1][0] + 8000 * i, math.nan, math.nan) for i in range(1, 100)]
    m, fix, sac = run(a + lost + b)
    assert len(fix) == 2 and [s.rejected for s in sac] == ["gap"]
    assert m.result()["score"] is None


def test_window_keeps_only_latest():
    pts = [(500, 500), (600, 600), (700, 700), (800, 700), (900, 700)]
    m, _, _ = run(gaze(pts, noise_deg=0), window=2)
    assert m.result()["n"] == 2 and m.result()["score"] > 0.99
