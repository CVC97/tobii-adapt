"""How accurate is webcam gaze on this computer? Calibrate, then look at test dots.

    uv sync --extra webcam
    uv run python tools/webcam_accuracy.py --distance-cm 65

Takes about a minute. 9 calibration dots, then 8 test dots at other positions
(two of them where Medusa's eyes and Perseus' shield are), shown twice: the
second round shows whether the accuracy fades as the head drifts.

Results go to ~/Documents/tobii_adapt/webcam_test/<time>/: summary.json and
samples.csv. Camera images are processed on this computer only and are neither
shown nor saved. On first use, EyeTrax downloads its face model from Google.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics as st
import sys
import time
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QFont, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from tobii_adapt import paths
from tobii_adapt.app import FALLBACK_WIDTH_MM
from tobii_adapt.gaze.webcam import CALIBRATION_POINTS, MIN_SAMPLES, Camera, Dot, DotRun, open_camera, predict, train
from tobii_adapt.ui.webcam_calibration import BACKGROUND, paint_dot

TEST = [(0.49, 0.33), (0.79, 0.58), (0.25, 0.30), (0.70, 0.80), (0.30, 0.50), (0.75, 0.25), (0.50, 0.70), (0.25, 0.75)]


# -- evaluation (no camera or Qt needed) -----------------------------------------


def evaluate(targets: list[dict], distance_mm: float) -> dict:
    """targets: [{"phase", "x_mm", "y_mm", "gaze": [(x_mm, y_mm), ...]}, ...]

    Accuracy: distance from the target to the median gaze point. Precision:
    RMS scatter around the mean gaze point. Both in degrees of visual angle.
    """
    def deg(mm: float) -> float:
        return math.degrees(math.atan(mm / distance_mm))

    rows = []
    for t in targets:
        row = {"phase": t["phase"], "x_mm": round(t["x_mm"], 1), "y_mm": round(t["y_mm"], 1), "n": len(t["gaze"])}
        if len(t["gaze"]) >= MIN_SAMPLES:
            xs, ys = zip(*t["gaze"])
            dx, dy = st.median(xs) - t["x_mm"], st.median(ys) - t["y_mm"]
            scatter = math.sqrt(st.pvariance(xs) + st.pvariance(ys))
            row |= {"error_deg": round(deg(math.hypot(dx, dy)), 2), "dx_deg": round(deg(dx), 2),
                    "dy_deg": round(deg(dy), 2), "precision_deg": round(deg(scatter), 2)}
        rows.append(row)

    def summary(sel: list[dict]) -> dict | None:
        good = [r for r in sel if "error_deg" in r]
        if not good:
            return None
        err = [r["error_deg"] for r in good]
        return {"targets_measured": len(good), "targets_missed": len(sel) - len(good),
                "mean_error_deg": round(st.mean(err), 2), "max_error_deg": max(err),
                "mean_precision_deg": round(st.mean(r["precision_deg"] for r in good), 2),
                "mean_dx_deg": round(st.mean(r["dx_deg"] for r in good), 2),
                "mean_dy_deg": round(st.mean(r["dy_deg"] for r in good), 2)}

    return {"overall": summary(rows), "round_1": summary([r for r in rows if r["phase"] == "test1"]),
            "round_2": summary([r for r in rows if r["phase"] == "test2"]), "targets": rows}


def verdict(overall: dict | None, distance_mm: float, width_mm: float) -> str:
    """Limits follow a simulation of the Medusa game with 2-3 deg of extra room around its AOIs.

    They are relative to the screen width, because the picture shrinks with the screen
    but the error in degrees does not. On a 24-inch screen at 65 cm: 2 and 3 deg.
    """
    if overall is None:
        return "No result: the eyes were not seen well enough."
    if overall["targets_missed"] > 2:
        return "Unreliable: the eyes were lost at several dots. Check light, glasses and camera position."
    e = distance_mm * math.tan(math.radians(overall["mean_error_deg"])) / width_mm
    if e <= 0.043:
        return "Good enough for a webcam version of Medusa."
    if e <= 0.065:
        return "Borderline: playable, but with unfair losses. Try again with more light and a still head."
    return "Too inaccurate for Medusa."


# -- window ------------------------------------------------------------------------


class Window(QWidget):
    def __init__(self, camera: Camera, width_mm: float, height_mm: float, distance_mm: float, out_root: Path) -> None:
        super().__init__()
        self.camera, self.distance_mm, self.out_root = camera, distance_mm, out_root
        self.size_mm = (width_mm, height_mm)
        self.result: dict | None = None
        self.message = ""
        self._reset()
        self.setCursor(Qt.CursorShape.BlankCursor)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(16)

    def _reset(self) -> None:
        self.state = "setup"  # setup | dots | result | error
        self.run: DotRun | None = None

    # -- sequence ------------------------------------------------------------------
    def _tick(self) -> None:
        try:
            if self.camera.error and self.state != "error":
                raise RuntimeError(self.camera.error)
            if self.state == "dots":
                self.run.update()
                if self.run.done:
                    self._finish()
        except Exception as e:  # noqa: BLE001
            self._fail(str(e))
        self.update()

    def _fail(self, message: str) -> None:
        self.state, self.message = "error", message

    def _finish(self) -> None:
        w, h = self.size_mm
        dots, captured = self.run.dots, self.run.captured
        model = self.camera.estimator
        train(model, dots, captured)

        targets, samples = [], []
        for dot, frames in zip(dots, captured):
            gaze = []
            for f in frames:
                gx = gy = None
                if f.features is not None:
                    gx, gy = predict(model, f.features)
                    gx, gy = gx * w, gy * h
                    if f.ok:
                        gaze.append((gx, gy))
                samples.append([round(f.t, 4), dot.phase, round(dot.x * w, 1), round(dot.y * h, 1),
                                "" if gx is None else round(gx, 2), "" if gy is None else round(gy, 2),
                                int(f.features is not None), int(f.blink)])
            if dot.phase != "calibration":
                targets.append({"phase": dot.phase, "x_mm": dot.x * w, "y_mm": dot.y * h, "gaze": gaze})

        frames = [f for fs in captured for f in fs]
        gaps = [b.t - a.t for fs in captured for a, b in zip(fs, fs[1:])]
        self.result = {
            "screen_mm": [round(w, 1), round(h, 1)], "distance_mm": self.distance_mm,
            "camera_fps": round(1 / st.median(gaps), 1) if gaps and st.median(gaps) > 0 else None,
            "no_face_percent": round(100 * sum(f.features is None for f in frames) / len(frames), 1),
            "blink_percent": round(100 * sum(f.blink for f in frames) / len(frames), 1),
            **evaluate(targets, self.distance_mm),
        }
        self.result["verdict"] = verdict(self.result["overall"], self.distance_mm, w)

        out = self.out_root / time.strftime("%Y%m%d-%H%M%S")
        out.mkdir(parents=True)
        (out / "summary.json").write_text(json.dumps(self.result, indent=2), encoding="utf-8")
        with open(out / "samples.csv", "w", newline="", encoding="utf-8") as fh:
            wr = csv.writer(fh)
            wr.writerow(["t_s", "phase", "target_x_mm", "target_y_mm", "gaze_x_mm", "gaze_y_mm", "face", "blink"])
            wr.writerows(samples)
        self.message = self._result_text() + f"\n\nSaved in {out}"
        self.state = "result"
        print(self.message, flush=True)

    def _result_text(self) -> str:
        r = self.result
        lines = [r["verdict"]]
        if o := r["overall"]:
            lines += ["", f"Mean error {o['mean_error_deg']}° (worst dot {o['max_error_deg']}°)",
                      f"Jitter {o['mean_precision_deg']}°"]
            if r["round_1"] and r["round_2"]:
                lines.append(f"First round {r['round_1']['mean_error_deg']}°, second round {r['round_2']['mean_error_deg']}°")
            lines.append(f"Dots without enough data: {o['targets_missed']}")
        lines.append(f"Camera {r['camera_fps']} images/s, no face {r['no_face_percent']} %, blinks {r['blink_percent']} %")
        return "\n".join(lines)

    # -- input and drawing -----------------------------------------------------------
    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Escape:
            self.close()
        elif e.key() == Qt.Key.Key_Space and self.state == "setup" and self.camera.eyes_seen():
            self.run = DotRun(self.camera, [Dot("calibration", *p) for p in CALIBRATION_POINTS]
                              + [Dot("test1", *p) for p in TEST] + [Dot("test2", *p) for p in reversed(TEST)])
            self.state = "dots"
        elif e.key() == Qt.Key.Key_R and self.state in ("result", "error") and not self.camera.error:
            self._reset()

    def closeEvent(self, e) -> None:
        self.timer.stop()
        self.camera.stop()
        super().closeEvent(e)

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, BACKGROUND)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.state == "dots":
            if not self.run.done:
                paint_dot(p, self.run, w, h)
            return
        if self.state == "setup":
            seen = "Eyes found. Press SPACE to start." if self.camera.eyes_seen() else "Looking for your eyes…"
            text = (f"Webcam accuracy test\n\nSit {self.distance_mm / 10:.0f} cm from the screen, with light on your face.\n"
                    f"Look at the centre of each dot and keep your head still.\n\n{seen}\n\nEsc: quit")
        else:
            text = self.message + ("\n\nEsc: quit" if self.camera.error else "\n\nR: repeat    Esc: quit")
        font = QFont()
        font.setPixelSize(max(14, h // 36))
        p.setFont(font)
        p.setPen(Qt.GlobalColor.white)
        p.drawText(QRectF(w * 0.1, 0, w * 0.8, h), int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), text)


def main() -> int:
    ap = argparse.ArgumentParser(description="Measure webcam gaze accuracy on this computer.")
    ap.add_argument("--camera", default="0", help="camera number (default 0) or a video file")
    ap.add_argument("--distance-cm", type=float, default=65.0, help="distance from your eyes to the screen (default 65)")
    ap.add_argument("--width-mm", type=float, help="width of the visible screen area, if the monitor reports it wrongly")
    ap.add_argument("--screen", type=int, default=0, help="screen number (default 0)")
    args = ap.parse_args()

    try:
        cap, estimator = open_camera(args.camera)
    except RuntimeError as e:
        sys.exit(str(e))
    app = QApplication(sys.argv[:1])
    screens = app.screens()
    if not 0 <= args.screen < len(screens):
        sys.exit(f"--screen must be 0 to {len(screens) - 1}")
    screen = screens[args.screen]
    g = screen.geometry()
    width_mm = args.width_mm or screen.physicalSize().width()
    if not 200 <= width_mm <= 2000:
        width_mm = FALLBACK_WIDTH_MM
        print("Screen width unknown, assuming a 24-inch screen. Set it with --width-mm.")
    print(f"Screen: {width_mm:.0f} mm wide. If that is wrong, set --width-mm.")

    camera = Camera(cap, estimator)
    win = Window(camera, width_mm, width_mm * g.height() / g.width(), args.distance_cm * 10,
                 paths.data_dir() / "webcam_test")
    camera.start()
    win.setGeometry(g)
    win.showFullScreen()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
