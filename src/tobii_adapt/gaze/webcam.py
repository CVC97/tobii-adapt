"""Gaze from an ordinary webcam via EyeTrax (optional: ``uv sync --extra webcam``).

Much less accurate than an eye tracker (1-3 deg instead of ~0.5), so AOIs are
widened at run time by ``aoi_tolerance_deg``; the stimulus files stay the same.
For playing, not for collecting data.

Calibration (driven by ui/webcam_calibration.py) shows two sets of dots. The
first trains the gaze model. The second measures what is left: the average
offset over those dots is a shift of the whole picture and gets subtracted.
Several dots are needed for that, because each one also has its own local error.
In two test runs this lowered the error from 2.4 to 1.3 deg, or left it at 1.2.

Images are processed on this computer and never stored.
"""

from __future__ import annotations

import importlib.util
import math
import os
import statistics as st
import threading
import time
from collections import deque
from typing import NamedTuple

from .base import GazeSample, GazeSource

# Normalized screen positions
CALIBRATION_POINTS = [(0.5, 0.5), (0.1, 0.1), (0.9, 0.1), (0.1, 0.9), (0.9, 0.9),
                      (0.5, 0.1), (0.1, 0.5), (0.9, 0.5), (0.5, 0.9)]
CHECK_POINTS = [(0.5, 0.35), (0.25, 0.3), (0.7, 0.7), (0.75, 0.3), (0.3, 0.7)]

SETTLE_S = 0.9  # time to find the dot; also covers the camera's delay
CAPTURE_S = 1.0
TIMEOUT_S = 4.0  # give up on a dot if the eyes are not seen
MIN_SAMPLES = 10
MIN_CHECK_DOTS = 3

# Limits from a simulation of the Medusa game: below 2 deg, looks are missed; above 3, players lose unfairly.
MIN_TOLERANCE_DEG, MAX_TOLERANCE_DEG = 2.0, 3.0
POOR_ERROR_DEG = 2.5  # suggest recalibrating

INSTALL_HINT = "Webcam support is not installed. Run: uv sync --extra webcam"


class Frame(NamedTuple):
    t: float  # time.monotonic(), s
    features: object  # None: no face found
    blink: bool

    @property
    def ok(self) -> bool:
        return self.features is not None and not self.blink


class Dot(NamedTuple):
    phase: str
    x: float
    y: float


class Camera(threading.Thread):
    """Reads images and extracts eye features in the background."""

    def __init__(self, cap, estimator, on_frame=None) -> None:
        super().__init__(daemon=True)
        self.cap, self.estimator, self.on_frame = cap, estimator, on_frame
        self.frames: deque[Frame] = deque(maxlen=2000)
        self.error = ""
        self._halt = threading.Event()

    def run(self) -> None:
        failures = 0
        try:
            while not self._halt.is_set():
                ok, image = self.cap.read()
                t = time.monotonic()
                if not ok:
                    failures += 1
                    if failures > 50:
                        raise RuntimeError("The camera stopped delivering images.")
                    time.sleep(0.02)
                    continue
                failures = 0
                features, blink = self.estimator.extract_features(image)
                frame = Frame(t, features, bool(blink))
                self.frames.append(frame)
                if self.on_frame:
                    self.on_frame(frame)
        except Exception as e:  # noqa: BLE001
            self.error = str(e)

    def stop(self) -> None:
        self._halt.set()
        if self.is_alive():
            self.join(timeout=3)
        self.cap.release()

    def between(self, t0: float, t1: float) -> list[Frame]:
        return [f for f in list(self.frames) if t0 <= f.t <= t1]

    def eyes_seen(self) -> bool:
        now = time.monotonic()
        recent = self.between(now - 0.5, now)
        return bool(recent) and sum(f.ok for f in recent) > len(recent) / 2


class DotRun:
    """Shows dots one after another and collects the camera frames for each. Call update() regularly."""

    def __init__(self, camera: Camera, dots: list[Dot]) -> None:
        self.camera, self.dots = camera, dots
        self.captured: list[list[Frame]] = []
        self.t0 = time.monotonic()

    @property
    def done(self) -> bool:
        return len(self.captured) == len(self.dots)

    @property
    def dot(self) -> Dot:
        return self.dots[len(self.captured)]

    @property
    def shrink(self) -> float:
        """Size of the dot, 1 to 0.25: it shrinks while the eyes find it."""
        return max(0.25, 1 - (time.monotonic() - self.t0) / SETTLE_S)

    def update(self) -> None:
        """Raises RuntimeError if the eyes are not seen at a calibration dot."""
        now, start = time.monotonic(), self.t0 + SETTLE_S
        if self.done or now < start + CAPTURE_S:
            return
        frames = self.camera.between(start, now)
        n_ok = sum(f.ok for f in frames)
        if n_ok < MIN_SAMPLES:
            if now < start + TIMEOUT_S:
                return
            if self.dot.phase == "calibration":
                raise RuntimeError("Your eyes were not seen at one of the calibration dots.\n"
                                   "More light from the front helps; glasses can reflect.")
        self.captured.append(frames)
        self.t0 = now


def webcam_installed() -> bool:
    return importlib.util.find_spec("eyetrax") is not None


def open_camera(which: str = "0"):
    """Returns (capture, estimator). `which` is a camera number or a video file. Raises RuntimeError."""
    env = {k: os.environ.get(k) for k in ("QT_QPA_PLATFORM_PLUGIN_PATH", "QT_QPA_FONTDIR")}
    try:
        import cv2
        from eyetrax import GazeEstimator
    except ImportError as e:
        raise RuntimeError(f"{INSTALL_HINT}\n({e})") from e
    finally:
        # OpenCV points Qt to its own plugins, which PySide6 cannot load.
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    cap = cv2.VideoCapture(int(which) if which.isdigit() else which)
    if not cap.isOpened():
        raise RuntimeError(f"Could not open camera {which!r}. Is it connected and not used by another program?")
    if which.isdigit():
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))  # many webcams are slow in HD otherwise
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    try:
        return cap, GazeEstimator()
    except Exception as e:  # e.g. offline on first use: the face model cannot be downloaded
        cap.release()
        raise RuntimeError(f"Could not start the face tracker: {e}") from e


def train(estimator, dots: list[Dot], captured: list[list[Frame]]) -> None:
    import numpy as np

    pairs = [(f.features, (d.x, d.y)) for d, fs in zip(dots, captured) if d.phase == "calibration" for f in fs if f.ok]
    estimator.train(np.array([p[0] for p in pairs]), np.array([p[1] for p in pairs]))


def predict(estimator, features) -> tuple[float, float]:
    """Normalized screen position."""
    import numpy as np

    x, y = estimator.predict(np.array([features]))[0]
    return float(x), float(y)


class WebcamSource(GazeSource):
    name = "webcam"
    requires_calibration = True
    max_step_us = 100_000  # webcams deliver 15-30 images/s
    smoothing_s = 1.0
    show_gaze = True  # so that players see how far off the webcam is

    def __init__(self, camera: str = "0") -> None:
        super().__init__()
        self.aoi_tolerance_deg = MIN_TOLERANCE_DEG  # set by calibrate()
        self.shift = (0.0, 0.0)
        self._calibrated = self._running = False
        self.camera = Camera(*open_camera(camera), on_frame=self._on_frame)

    @property
    def can_calibrate(self) -> bool:
        return True

    @property
    def error(self) -> str:
        return self.camera.error

    def info(self) -> dict:
        return {"source": self.name, "model": "EyeTrax", "smoothing_s": self.smoothing_s,
                "smoothing_jump_deg": self.smoothing_jump_deg, "show_gaze": self.show_gaze}

    def open(self) -> None:
        """Start the camera, before the calibration."""
        if self.camera.ident is None:
            self.camera.start()

    def start(self) -> None:
        if not self._calibrated:
            raise RuntimeError("The webcam has to be calibrated first.")
        self._running = True

    def stop(self) -> None:
        self._running = False
        self.camera.stop()

    def calibrate(self, dots: list[Dot], captured: list[list[Frame]], screen_w: int, screen_h: int,
                  px_per_deg: float) -> dict:
        """Train the model, remove the average shift, and set the tolerance. Returns a report for the log."""
        self._calibrated = False
        est = self.camera.estimator
        train(est, dots, captured)
        offsets = []  # deg
        for d, frames in zip(dots, captured):
            gaze = [predict(est, f.features) for f in frames if f.ok] if d.phase == "check" else []
            if len(gaze) >= MIN_SAMPLES:
                offsets.append(((st.median(g[0] for g in gaze) - d.x) * screen_w / px_per_deg,
                                (st.median(g[1] for g in gaze) - d.y) * screen_h / px_per_deg))
        if len(offsets) < MIN_CHECK_DOTS:
            raise RuntimeError("Your eyes were not seen at most of the check dots.")
        dx, dy = st.mean(o[0] for o in offsets), st.mean(o[1] for o in offsets)
        error = st.mean(math.hypot(o[0] - dx, o[1] - dy) for o in offsets)
        self.shift = (dx * px_per_deg / screen_w, dy * px_per_deg / screen_h)
        self.aoi_tolerance_deg = min(max(error, MIN_TOLERANCE_DEG), MAX_TOLERANCE_DEG)
        self._calibrated = True
        return {"status": "poor" if error > POOR_ERROR_DEG else "ok",
                "shift_deg": [round(dx, 2), round(dy, 2)], "error_deg": round(error, 2),
                "check_dots": len(offsets), "aoi_tolerance_deg": round(self.aoi_tolerance_deg, 2)}

    # Called on the camera thread.
    def _on_frame(self, f: Frame) -> None:
        if not self._running:
            return
        t = int(f.t * 1e6)  # same clock as now_us()
        if f.ok:
            x, y = predict(self.camera.estimator, f.features)
            self.push(GazeSample(t, x - self.shift[0], y - self.shift[1], True))
        else:
            self.push(GazeSample.invalid(t))
