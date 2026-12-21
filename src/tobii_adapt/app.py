"""Wires everything together for one run: load, render, connect, run the window."""

from __future__ import annotations

import logging
import math
import shutil
from dataclasses import asdict

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog

from . import paths, study
from .datalog import SessionLog
from .gaze import make_source
from .prolab import NullRecorder, ProLabRecorder
from .stimuli import load_session
from .ui.experiment import ExperimentWindow
from .ui.launcher import RunConfig
from .ui.render import render_session

log = logging.getLogger(__name__)

FALLBACK_WIDTH_MM = 527.0  # 24" 16:9 screen


def prepare_run(cfg: RunConfig) -> ExperimentWindow | None:
    """Set up a run. Shows an error and returns None if anything fails."""
    source = recorder = datalog = None
    try:
        session = load_session(cfg.session_path)
        if cfg.source == "webcam" and any(s.metrics for s in session.stimuli):
            raise ValueError(f"\"{session.title}\" scores eye movements. A webcam is too inaccurate for that; "
                             "please use an eye tracker.")
        source = make_source(cfg.source, path=cfg.replay_path) if cfg.source == "replay" else make_source(cfg.source)

        plan = study.make_plan(session, cfg.group, paths.sessions_dir(), cfg.participant, source.name)
        session = plan.session  # tasks in the order of this participant

        screen = QApplication.screens()[cfg.screen]
        dpr = screen.devicePixelRatio()
        screen_w = round(screen.geometry().width() * dpr)
        screen_h = round(screen.geometry().height() * dpr)

        width_mm, width_from = _screen_width_mm(source, screen)
        px_per_deg = session.viewing_distance_cm * 10 * math.tan(math.radians(1)) * screen_w / width_mm

        datalog = SessionLog(paths.sessions_dir(), cfg.participant)
        datalog.meta.update({
            "config": asdict(cfg),
            "session": {"title": session.title, "path": str(session.path),
                        "stimuli": [s.id for s in session.stimuli]},
            "screen": {"name": screen.name(), "width_px": screen_w, "height_px": screen_h,
                       "device_pixel_ratio": dpr, "refresh_hz": screen.refreshRate()},
            "visual_angle": {"screen_width_mm": round(width_mm, 1), "width_from": width_from,
                             "viewing_distance_cm": session.viewing_distance_cm, "px_per_deg": round(px_per_deg, 2)},
            "gaze_source": {**source.info(), "fixation_velocity_deg_s": source.fixation_velocity_deg_s},
        })
        if session.adaptive:
            datalog.meta["study"] = plan.info()
        _copy_config(session, datalog)
        datalog.write_meta()

        progress = QProgressDialog("Preparing…", "", 0, 0)
        progress.setCancelButton(None)
        progress.setWindowModality(Qt.WindowModality.ApplicationModal)
        progress.setMinimumDuration(0)
        progress.show()

        def say(msg: str) -> None:
            progress.setLabelText(msg)
            QApplication.processEvents()

        say("Rendering stimuli…")
        states = render_session(session, screen_w, screen_h, datalog.media_dir)
        datalog.meta["media"] = {f"{k[0]}/{k[1] or 'base'}": v.media.name for k, v in states.items()}

        if cfg.prolab:
            say("Connecting to Tobii Pro Lab…")
            recorder = ProLabRecorder(source.now_us)
            recorder.prepare(cfg.participant, [s.media for s in states.values()], say)
        else:
            recorder = NullRecorder()
        datalog.meta["prolab"] = recorder.info()
        datalog.write_meta()
        progress.close()

        return ExperimentWindow(session, states, source, recorder, datalog, screen, cfg.calibrate, cfg.debug,
                                px_per_deg, plan)
    except Exception as e:  # noqa: BLE001
        log.exception("Setup failed")
        for cleanup in (recorder and recorder.close, source and source.stop):
            try:
                if cleanup:
                    cleanup()
            except Exception:  # noqa: BLE001
                pass
        if datalog:
            datalog.meta["setup_error"] = str(e)
            datalog.close()
        QMessageBox.critical(None, "Could not start", str(e))
        return None


def _screen_width_mm(source, screen) -> tuple[float, str]:
    """Best available physical screen width; monitors sometimes report nonsense, hence the range check."""
    for width, name in ((source.display_width_mm(), "tracker display setup"),
                        (screen.physicalSize().width(), "monitor")):
        if width and 200 <= width <= 2000:
            return float(width), name
    return FALLBACK_WIDTH_MM, "fallback (24-inch screen assumed)"


def _copy_config(session, datalog: SessionLog) -> None:
    """Keep the exact configuration with the data, so a session can be reproduced."""
    cfg_dir = datalog.dir / "config"
    cfg_dir.mkdir()
    shutil.copy2(session.path, cfg_dir / session.path.name)
    for s in session.stimuli:
        shutil.copy2(s.folder / "stimulus.yaml", cfg_dir / f"{s.id}.stimulus.yaml")
