"""Replay the gaze.csv of an earlier session in real time.

Useful for tuning trigger parameters on real data: run the same stimuli with
the recorded gaze and see when hints would fire. Only the gaze is replayed;
the stimulus order of the new run is not forced to match the recording.
"""

from __future__ import annotations

import csv
import json
import math
import threading
import time
from pathlib import Path

from .base import GazeSample, GazeSource


class ReplaySource(GazeSource):
    name = "replay"

    def __init__(self, path: str | Path, speed: float = 1.0) -> None:
        super().__init__()
        self.path = Path(path)
        self.speed = speed
        self._samples = load_gaze_csv(self.path)
        if not self._samples:
            raise ValueError(f"No samples in {self.path}")
        self._copy_settings(_recording_meta(self.path))
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def _copy_settings(self, meta: dict) -> None:
        """Evaluate the gaze like the source it was recorded with."""
        recorded_with = (meta.get("gaze_source") or {}).get("source")
        if recorded_with == "mouse":
            from .mouse import MouseSource

            self.fixation_velocity_deg_s = MouseSource.fixation_velocity_deg_s
        elif recorded_with == "webcam":
            from .webcam import MIN_TOLERANCE_DEG, WebcamSource

            self.max_step_us = WebcamSource.max_step_us
            self.show_gaze = WebcamSource.show_gaze
            self.smoothing_s = WebcamSource.smoothing_s
            self.smoothing_jump_deg = WebcamSource.smoothing_jump_deg
            self.aoi_tolerance_deg = (meta.get("calibration") or {}).get("aoi_tolerance_deg", MIN_TOLERANCE_DEG)

    def info(self) -> dict:
        return {"source": self.name, "path": str(self.path), "speed": self.speed, "n_samples": len(self._samples)}

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        t0_rec = self._samples[0][0]
        t0 = self.now_us()
        for t_rec, x, y, valid in self._samples:
            if self._stop.is_set():
                return
            target = t0 + (t_rec - t0_rec) / self.speed
            delay = (target - self.now_us()) / 1e6
            if delay > 0:
                time.sleep(delay)
            self.push(GazeSample(int(target), x, y, valid))


def _recording_meta(path: Path) -> dict:
    """The recording's meta.json, which sits next to its gaze.csv; empty if there is none."""
    try:
        meta = json.loads((path.parent / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return meta if isinstance(meta, dict) else {}


def load_gaze_csv(path: Path) -> list[tuple[int, float, float, bool]]:
    out = []
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            valid = row["valid"] == "1"
            x = float(row["x"]) if valid else math.nan
            y = float(row["y"]) if valid else math.nan
            out.append((int(row["t_us"]), x, y, valid))
    return out
