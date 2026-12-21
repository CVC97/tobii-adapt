"""How often would the highlight appear? Artificial viewers, evaluated by the app's real trigger.

    uv run python tools/simulate_trigger.py [--trials 20]

There are no recordings of these tasks yet, so the viewers below are ASSUMPTIONS. They serve to
pick plausible starting values for defaults.gaze_trigger (stimuli/partial_derivatives_1_learning.yaml)
and to see how sensitive the result is. Replace them with real gaze data as soon as there is some.

A viewer reads the question, then jumps from arrow to arrow: with probability ``targeted`` along the
axis of the derivative, otherwise out of habit (more often horizontally than vertically).
"""

from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

from tobii_adapt.gaze.base import GazeSample
from tobii_adapt.stimuli import GazeEngine, Layout, Stimulus, load_session

SESSION = Path(__file__).resolve().parents[1] / "stimuli" / "partial_derivatives_1_learning.yaml"
W, H, PX_PER_DEG = 1920, 1080, 41.3  # 24" full HD screen at 65 cm
HZ = 120
NOISE_DEG = 0.15  # SD per axis
LOST = 0.05  # share of time without valid gaze (blinks), in gaps of 150 ms
READING_S = 1.5  # on the question, before the first look at the field
FIXATION_S, FIXATION_SD = 0.28, 0.09
SACCADE_S = 0.04
HABIT = {"horizontal": 0.45, "vertical": 0.20, "oblique": 0.35}  # untargeted jumps
VIEWERS = {"compares along the axis (70 % targeted)": 0.7, "partly (35 %)": 0.35, "untargeted (0 %)": 0.0}


def path(axis: str, targeted: float, rng: random.Random, duration_s: float) -> list[tuple[float, float, float]]:
    """Fixations (duration, x, y)."""
    out, t = [], 0.0
    while t < READING_S:
        out.append((0.25, 120 + 400 * t, 90))
        t += 0.25 + SACCADE_S
    i, j = rng.randrange(8), rng.randrange(8)
    while t < duration_s:
        d = max(0.1, rng.gauss(FIXATION_S, FIXATION_SD))
        out.append((d, 480 + 100 * i, 260 + 100 * j))
        t += d + SACCADE_S
        kind = axis if rng.random() < targeted else rng.choices(list(HABIT), list(HABIT.values()))[0]
        while True:
            di = 0 if kind == "vertical" else rng.choice((-2, -1, 1, 2))
            dj = 0 if kind == "horizontal" else rng.choice((-2, -1, 1, 2))
            if kind == "oblique" and abs(di) != abs(dj):
                continue
            if 0 <= i + di < 8 and 0 <= j + dj < 8:
                break
        i, j = i + di, j + dj
    return out


def decide(stim: Stimulus, targeted: float, rng: random.Random) -> dict:
    """Run one viewer through the engine up to the check; returns its decision."""
    hint = stim.hints[0]
    engine = GazeEngine(stim, Layout(W, H, W, H), PX_PER_DEG)
    engine.onset_us = 0
    t, step, lost_until = 0.0, 1 / HZ, -1.0
    fixations = path(stim.metrics[0].axis, targeted, rng, hint.after_s + 1)
    for (d, x, y), (_, nx, ny) in zip(fixations, fixations[1:]):
        end = t + d
        while t < end + SACCADE_S:
            k = max(0.0, (t - end) / SACCADE_S)
            gx, gy = (a + k * (b - a) + rng.gauss(0, NOISE_DEG * PX_PER_DEG) for a, b in ((x, nx), (y, ny)))
            if t > lost_until and rng.random() < LOST * step / 0.15:
                lost_until = t + 0.15
            us = round(t * 1e6)
            engine.process(GazeSample.invalid(us) if t < lost_until else GazeSample(us, gx / W, gy / H, True))
            if engine.decisions:
                return engine.decisions[hint.id]
            t += step
    raise AssertionError("the check never ran")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--trials", type=int, default=20, help="per field and viewer")
    args = ap.parse_args()
    rng = random.Random(1)
    tasks = [s for s in load_session(SESSION).stimuli if s.hints]
    print(f"Highlight shown in % of tasks, check after {tasks[0].hints[0].after_s:g} s. * = current setting\n")
    for axis in ("horizontal", "vertical"):
        items = [s for s in tasks if s.metrics[0].axis == axis]
        now = items[0].hints[0].fewer_than
        print(f"{axis}: fewer than  " + "".join(f"{str(n) + ('*' if n == now else ''):>6}" for n in range(3, 11)))
        for name, targeted in VIEWERS.items():
            counts = [decide(s, targeted, rng)["matching"] for s in items for _ in range(args.trials)]
            row = "".join(f"{100 * sum(c < n for c in counts) / len(counts):6.0f}" for n in range(3, 11))
            print(f"  {name:<40}{row}   mean count {sum(counts) / len(counts):.1f}")
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
