"""Session data written by the app itself, independent of Pro Lab.

One folder per session:

    meta.json    app version, settings, tracker and Pro Lab info, timing
    gaze.csv     every gaze sample, plus which stimulus/hint was on screen
    events.csv   stimulus changes, AOI visits, hints shown/hidden, keys
    answers.csv  one row per task (only sessions with tasks)
    media/       the exact screen images shown (also uploaded to Pro Lab)

This is the ground truth for evaluating the adaptive logic: it records what
the algorithm saw and decided, with timestamps in the gaze source's clock.
"""

from __future__ import annotations

import csv
import json
import math
import platform
import re
from datetime import datetime
from pathlib import Path

from . import __version__
from .gaze.base import GazeSample

GAZE_COLUMNS = ["t_us", "x", "y", "valid", "stimulus", "hint",
                "device_time_stamp", "left_x", "left_y", "left_valid",
                "right_x", "right_y", "right_valid", "left_pupil", "right_pupil"]
ANSWER_COLUMNS = ["participant", "group", "position", "stimulus", "quantity", "correct", "answer", "is_correct",
                  "answer_time_s", "hint_start_ms", "hint_end_ms", "hint_needed", "matching_saccades", "valid_share"]
EVENT_COLUMNS = ["t_us", "kind", "target", "stimulus", "detail"]


def safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", s).strip("_") or "x"


class SessionLog:
    def __init__(self, root: Path, participant: str) -> None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.dir = root / f"{safe_name(participant)}_{stamp}"
        self.dir.mkdir(parents=True, exist_ok=False)
        self.media_dir = self.dir / "media"
        self.media_dir.mkdir()
        self.meta: dict = {
            "app_version": __version__,
            "participant": participant,
            "started": datetime.now().astimezone().isoformat(timespec="seconds"),
            "platform": platform.platform(),
            "python": platform.python_version(),
        }
        self._gaze_f = open(self.dir / "gaze.csv", "w", newline="", encoding="utf-8")
        self._gaze = csv.DictWriter(self._gaze_f, GAZE_COLUMNS, extrasaction="ignore")
        self._gaze.writeheader()
        self._ev_f = open(self.dir / "events.csv", "w", newline="", encoding="utf-8")
        self._ev = csv.DictWriter(self._ev_f, EVENT_COLUMNS)
        self._ev.writeheader()
        self._answers_f = None
        self.write_meta()

    def answer(self, row: dict) -> None:
        """One answered task. Empty cells: does not apply."""
        if self._answers_f is None:
            self._answers_f = open(self.dir / "answers.csv", "w", newline="", encoding="utf-8")
            self._answers = csv.DictWriter(self._answers_f, ANSWER_COLUMNS)
            self._answers.writeheader()
        self._answers.writerow(row)
        self._answers_f.flush()

    def gaze(self, s: GazeSample, stimulus: str, hint: str) -> None:
        row = dict(s.raw or {})
        row.update(t_us=s.t_us, x="" if math.isnan(s.x) else f"{s.x:.5f}",
                   y="" if math.isnan(s.y) else f"{s.y:.5f}", valid=int(s.valid),
                   stimulus=stimulus, hint=hint)
        self._gaze.writerow(row)

    def event(self, t_us: int, kind: str, target: str = "", stimulus: str = "", detail: dict | None = None) -> None:
        self._ev.writerow({"t_us": t_us, "kind": kind, "target": target, "stimulus": stimulus,
                           "detail": json.dumps(detail or {}, ensure_ascii=False)})
        self._ev_f.flush()

    def write_meta(self) -> None:
        (self.dir / "meta.json").write_text(json.dumps(self.meta, indent=2, ensure_ascii=False, default=str),
                                            encoding="utf-8")

    def close(self) -> None:
        self.meta["ended"] = datetime.now().astimezone().isoformat(timespec="seconds")
        self.write_meta()
        self._gaze_f.close()
        self._ev_f.close()
        if self._answers_f:
            self._answers_f.close()
