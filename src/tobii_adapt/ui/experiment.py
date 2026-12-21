"""The full-screen experiment window: calibration -> ready -> stimuli -> end.

Keys (operator):
    SPACE   start recording / end the stimulus (if it advances by key)

A stimulus with a ``feedback`` box has a second phase: when it ends, its AOIs
and metrics are frozen and the box (e.g. the score) is shown until SPACE.
Gaze is still logged then, marked "feedback", but no longer evaluated.

A stimulus with a ``task`` runs through more phases: fixation cross, the
stimulus itself for a fixed time, then the answer screen (1, 2, 3 choose,
SPACE confirms). Gaze outside the stimulus phase is logged, marked with the
phase, but not evaluated.

    D       toggle the debug overlay (AOIs, gaze, dwell times); logged. In sessions
            with tasks only if it was switched on in the start dialog
    Esc     calibration: abort; stimuli: press twice within 2 s to abort the session
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from ..datalog import SessionLog
from ..gaze import GazeSource
from ..stimuli import ANSWERS, FEEDBACK_ID, Event, GazeEngine, GazeSmoother, Session
from ..study import Plan, write_schedule
from .render import ANSWER, CROSS, RenderedState, answer_state, hint_text, is_live, live_values, render_live_hint

log = logging.getLogger(__name__)

TICK_MS = 8
ABORT_WINDOW_US = 2_000_000
ANSWER_KEYS = {Qt.Key.Key_1: ANSWERS[0], Qt.Key.Key_2: ANSWERS[1], Qt.Key.Key_3: ANSWERS[2]}
VIEW = "view"  # the phase in which the stimulus is shown and gaze is evaluated


class ExperimentWindow(QWidget):
    def __init__(self, session: Session, states: dict[tuple[str, str], RenderedState], source: GazeSource,
                 recorder, datalog: SessionLog, screen, calibrate: bool, debug: bool,
                 px_per_deg: float, plan: Plan | None = None) -> None:
        super().__init__()
        self.session = session
        self.states = states
        self.source = source
        self.recorder = recorder
        self.log = datalog
        self.screen_ = screen
        self.debug = debug
        self.px_per_deg = px_per_deg
        self.plan = plan or Plan(session)
        self.debug_allowed = debug or not any(s.task for s in session.stimuli)
        self.screen_w, self.screen_h = next(iter(states.values())).layout.screen_w, next(iter(states.values())).layout.screen_h

        self.mode = "ready"
        self.message = ""
        self.calibration = None
        self.index = -1
        self.engine: GazeEngine | None = None
        self.current: RenderedState | None = None
        self.live_image = None  # box with live values filled in, painted instead of current.image
        self.painted_sample = None  # gaze sample shown by the ring
        self.phase = VIEW  # VIEW, or CROSS, FEEDBACK_ID, ANSWER
        self.phase_t = 0  # when the current phase's screen appeared (CROSS and ANSWER)
        self.answer = ""  # selected on the answer screen
        self.shown_hints: dict[str, list[dict]] = {}  # stimulus id -> gaze-triggered hints as displayed
        self.undecided = 0  # tasks without a trigger decision because of poor tracking
        self.frozen_t: int | None = None  # set while the feedback box is shown
        self.stim_t0 = 0
        self.view_us = 0  # how long the last task's stimulus was shown
        self.onset_t: int | None = None  # first display of the current stimulus (Tobii clock, µs)
        self.esc_t = 0
        self._closed = False

        self.setWindowTitle("tobii_adapt")
        self.setStyleSheet("background: black;")
        self.setGeometry(screen.geometry())
        if source.name in ("tobii", "webcam"):
            self.setCursor(Qt.CursorShape.BlankCursor)
        if hasattr(source, "set_screen_geometry"):
            source.set_screen_geometry(screen.geometry())

        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(self._tick)

        if source.can_calibrate and (calibrate or source.requires_calibration):
            self._start_calibration()
        else:
            self._enter_ready()

    # -- phases --------------------------------------------------------------
    def _start_calibration(self) -> None:
        self.mode = "calibration"
        if self.source.name == "webcam":
            from .webcam_calibration import WebcamCalibration

            self.calibration = WebcamCalibration(self.source, self.screen_w, self.screen_h, self.px_per_deg)
        else:
            from .calibration import Calibration

            self.calibration = Calibration(self.source.tracker)
        self.calibration.changed.connect(self.update)
        self.calibration.finished.connect(self._calibration_done)
        self.calibration.start()

    def _calibration_done(self, accepted: bool, info: dict) -> None:
        self.log.meta["calibration"] = info
        self.log.write_meta()
        self.calibration = None
        if accepted:
            self._enter_ready()
        else:
            self._enter_end("Calibration aborted. Press Esc to close.", record=False)

    def _enter_ready(self) -> None:
        self.mode = "ready"
        target = "Pro Lab recording" if self.recorder.enabled else "the session (Pro Lab disabled)"
        self.message = f"Press SPACE to start {target}."
        self.update()

    def _start_session(self) -> None:
        self.message = "Starting…"
        self.repaint()
        try:
            self.recorder.start(f"{self.log.meta['participant']}_{self.log.dir.name}", self.screen_w, self.screen_h)
        except Exception as e:  # noqa: BLE001
            self.message = f"Could not start the recording:\n{e}\n\nFix this, then press SPACE to retry, Esc to quit."
            self.update()
            return
        self.log.meta["prolab"] = self.recorder.info()
        self.log.write_meta()
        self.source.start()
        self.source.drain()
        t = self.source.now_us()
        self.log.event(t, "session_start")
        self.recorder.event(t, "SessionStart", self.session.title)
        self.mode = "stimulus"
        self.timer.start()
        self._start_stimulus(0)

    def _start_stimulus(self, i: int) -> None:
        self.index = i
        stim = self.session.stimuli[i]
        base = self.states[(stim.id, "")]
        src = self.source
        smoother = None
        if src.smoothing_s > 0:
            smoother = GazeSmoother(int(src.smoothing_s * 1e6), src.smoothing_jump_deg * self.px_per_deg,
                                    self.screen_w, self.screen_h)
        self.engine = GazeEngine(stim, base.layout, self.px_per_deg, src.fixation_velocity_deg_s,
                                 src.aoi_tolerance_deg * self.px_per_deg, src.max_step_us, smoother,
                                 self.plan.hint_mode, self.plan.schedules.get(stim.id, ()))
        self.frozen_t = None
        self.current = None
        self.live_image = None
        self.onset_t = None
        self.stim_t0 = self.source.now_us()
        self.log.event(self.stim_t0, "stimulus_start", stim.id, stim.id, {"index": i})
        self.recorder.event(self.stim_t0, "StimulusStart", stim.id)
        self.answer = ""
        if stim.task and self.session.fixation_cross_s > 0:
            self.phase = CROSS
            self.phase_t = self._display(self.states[("", CROSS)])
        else:
            self._start_view()

    def _start_view(self) -> None:
        self.phase = VIEW
        self._sync_display()
        self.engine.onset_us = self.onset_t

    def _end_stimulus(self, reason: str) -> None:
        """Freeze the evaluation. Shows the feedback box if there is one, otherwise moves on."""
        self._process_new_samples()
        t = self.source.now_us()
        for ev in self.engine.finish(t):
            self._handle(ev)
        if self.session.stimuli[self.index].task:
            self.phase = ANSWER
            self.phase_t = self._display(self.states[("", answer_state())])
        elif self.session.stimuli[self.index].feedback:
            self.phase = FEEDBACK_ID
            self.frozen_t = t
            stim_id = self.session.stimuli[self.index].id
            self.log.event(t, "feedback_start", stim_id, stim_id, {"reason": reason})
            self.recorder.event(t, "FeedbackStart", stim_id)
            self._sync_display()
        else:
            self._next_stimulus(reason)

    def _confirm_answer(self, t: int) -> None:
        stim = self.session.stimuli[self.index]
        correct = self.answer == stim.task.correct
        time_s = round((t - self.phase_t) / 1e6, 3)
        decision = next(iter(self.engine.decisions.values()), {})
        if decision and decision["needed"] is None:
            self.undecided += 1
        hint = next(iter(self.shown_hints.get(stim.id, [])), {})
        self.log.event(t, "answer", self.answer, stim.id, {"correct": correct, "answer_time_s": time_s})
        self.recorder.event(t, "Answer", f"{stim.id}: {self.answer} ({'correct' if correct else 'wrong'})")
        metric = next(iter(self.engine.metrics.values()), None)
        self.log.answer({
            "participant": self.log.meta["participant"], "group": self.plan.group,
            "position": 1 + sum(s.task is not None for s in self.session.stimuli[:self.index]),
            "stimulus": stim.id, "quantity": stim.task.quantity, "correct": stim.task.correct, "answer": self.answer,
            "is_correct": int(correct), "answer_time_s": time_s,
            "hint_start_ms": hint.get("start_ms", ""), "hint_end_ms": hint.get("end_ms", ""),
            "hint_needed": {True: 1, False: 0}.get(decision.get("needed"), ""),
            "matching_saccades": metric.result().get("matching", "") if metric else "",
            "valid_share": round(min(1.0, self.engine.valid_us / max(1, self.view_us)), 3),
        })
        self._next_stimulus("answer")

    def _next_stimulus(self, reason: str) -> None:
        self._process_new_samples()
        t = self.source.now_us()
        stim = self.session.stimuli[self.index]
        self.log.event(t, "stimulus_end", stim.id, stim.id, {"reason": reason})
        self.recorder.event(t, "StimulusEnd", stim.id)
        if self.index + 1 < len(self.session.stimuli):
            self._start_stimulus(self.index + 1)
        else:
            self.log.meta["completed"] = True
            if self.plan.group == "IG":
                write_schedule(self.log.dir, self.plan, self.log.meta["participant"], self.source.name,
                               self.shown_hints, self.undecided)
            self._enter_end("Session complete. Thank you!\n\nPress Esc to close.")

    def _enter_end(self, message: str, record: bool = True) -> None:
        self.timer.stop()
        if record and self.mode == "stimulus":
            self.message = "Saving…"
            self.mode = "end"
            self.repaint()
            t = self.source.now_us()
            self.log.event(t, "session_end")
            self.recorder.event(t, "SessionEnd")
            self.recorder.stop(t)
            self.log.meta["prolab"] = self.recorder.info()
            self.log.write_meta()
            if self.recorder.errors:
                message += "\n\nPro Lab reported errors (see meta.json):\n" + "\n".join(self.recorder.errors[:5])
        self.source.stop()
        self.mode = "end"
        self.message = message + f"\n\nData: {self.log.dir}"
        self.update()

    # -- real-time loop ------------------------------------------------------
    def _tick(self) -> None:
        if self.mode != "stimulus":
            return
        self._process_new_samples()
        if self.source.error:
            self.log.event(self.source.now_us(), "aborted", "gaze_source", detail={"error": self.source.error})
            self._enter_end(f"The gaze source failed:\n{self.source.error}\n\nPress Esc to close.")
            return
        now = self.source.now_us()
        if self.phase == CROSS and now - self.phase_t >= self.session.fixation_cross_s * 1e6:
            self._start_view()
        if self.phase != VIEW:
            return  # feedback box and answer screen: only a key continues
        for ev in self.engine.tick(now):
            self._handle(ev)
        self._sync_display()
        stim = self.session.stimuli[self.index]
        if stim.advance == "time" and now - self.onset_t >= stim.advance_after_s * 1e6:
            self._end_stimulus("time")
        elif self.debug or (self.source.show_gaze and self.engine.last_sample is not self.painted_sample):
            self.update()

    def _process_new_samples(self) -> None:
        stim_id = self.session.stimuli[self.index].id
        for s in self.source.drain():
            if self.phase != VIEW:
                self.log.gaze(s, stim_id, self.phase)
                continue
            hint = self.engine.current_hint
            self.log.gaze(s, stim_id, hint.id if hint else "")
            for ev in self.engine.process(s):
                self._handle(ev)

    def _handle(self, ev: Event) -> None:
        stim_id = self.session.stimuli[self.index].id
        detail = ev.detail
        if ev.kind == "hint_show":
            detail = {**detail, "time_s": round(self._elapsed_s(ev.t_us), 3)}
        self.log.event(ev.t_us, ev.kind, ev.target, stim_id, detail)
        if ev.kind == "hint_show":
            self.recorder.event(ev.t_us, "HintShown", f"{stim_id}/{ev.target} after {detail['time_s']:.3f} s")
        elif ev.kind == "hint_hide":
            self.recorder.event(ev.t_us, "HintHidden", f"{stim_id}/{ev.target} ({ev.detail.get('reason', '')})")
        elif ev.kind == "hint_decision":
            self.recorder.event(ev.t_us, "HintDecision", f"{stim_id}/{ev.target} "
                                + " ".join(f"{k}={v}" for k, v in ev.detail.items()))
        elif ev.kind == "metric_result":
            self.recorder.event(ev.t_us, "MetricResult", f"{stim_id}/{ev.target} "
                                + " ".join(f"{k}={v}" for k, v in ev.detail.items()))

    def _sync_display(self) -> None:
        """Show the state matching the engine (stimulus alone, with hint or with feedback), if it changed."""
        stim = self.session.stimuli[self.index]
        hint = self.engine.current_hint if self.frozen_t is None else stim.feedback
        state = self.states[(stim.id, hint.id if hint else "")]
        if state is self.current:
            return
        detail = {}
        self.live_image = None
        if is_live(hint):
            base = self.states[(stim.id, "")]
            shown_t = self.engine.hint_shown_t if self.frozen_t is None else self.frozen_t
            metric = next(iter(self.engine.metrics.values()), None)
            values = live_values(self._elapsed_s(shown_t), metric and metric.result())
            self.live_image = render_live_hint(base.image, hint, base.layout, self.session.hint_style, values)
            detail = {"live_text": hint_text(hint, values)}
        t = self._display(state, detail)
        if self.onset_t is None:
            self.onset_t = t
        if hint and hint.metric:
            self.shown_hints.setdefault(stim.id, []).append(
                {"hint": hint.id, "start_ms": round((t - self.onset_t) / 1000, 1), "end_ms": None})

    def _display(self, state: RenderedState, detail: dict | None = None) -> int:
        """Put a screen on display. Returns when it appeared."""
        stim_id = self.session.stimuli[self.index].id
        if self.phase in (CROSS, ANSWER):
            self.live_image = None
        self.current = state
        self.repaint()  # paint now, so the timestamp below is close to the actual screen change
        t = self.source.now_us()
        for hint in self.shown_hints.get(stim_id, []):
            if hint["end_ms"] is None:
                hint["end_ms"] = round((t - self.onset_t) / 1000, 1)
        if self.phase == ANSWER and not self.answer:
            self.view_us = t - self.onset_t
        self.recorder.show_media(state.media.name, t)
        self.log.event(t, "display", state.media.name, stim_id, detail)
        return t

    def _elapsed_s(self, t_us: int) -> float:
        """Seconds since the current stimulus first appeared on screen."""
        return (t_us - (self.stim_t0 if self.onset_t is None else self.onset_t)) / 1e6

    # -- input ---------------------------------------------------------------
    def keyPressEvent(self, e) -> None:
        if e.isAutoRepeat():
            return  # a key held down must not skip the feedback box or count as a second Esc
        key = e.key()
        if self.mode == "calibration" and self.calibration:
            self.calibration.key(key)
            return
        if key == Qt.Key.Key_D and self.mode == "stimulus" and self.debug_allowed:
            self.debug = not self.debug
            self.log.event(self.source.now_us(), "debug_overlay", "on" if self.debug else "off")
            self.update()
        elif self.mode == "ready":
            if key == Qt.Key.Key_Space:
                self._start_session()
            elif key == Qt.Key.Key_Escape:
                self.close()
        elif self.mode == "stimulus":
            now = self.source.now_us()
            if self.phase == ANSWER and key in ANSWER_KEYS:
                self.answer = ANSWER_KEYS[key]
                self.log.event(now, "key", self.answer, self.session.stimuli[self.index].id)
                self._display(self.states[("", answer_state(self.answer))])
            elif key == Qt.Key.Key_Space and self.phase == ANSWER:
                if self.answer:
                    self._confirm_answer(now)
            elif key == Qt.Key.Key_Space and self.phase == CROSS:
                pass
            elif key == Qt.Key.Key_Space and self.frozen_t is not None:
                self.log.event(now, "key", "space", self.session.stimuli[self.index].id)
                self._next_stimulus("key")
            elif key == Qt.Key.Key_Space and self.session.stimuli[self.index].advance == "key":
                self.log.event(now, "key", "space", self.session.stimuli[self.index].id)
                self._end_stimulus("key")
            elif key == Qt.Key.Key_Escape:
                if now - self.esc_t < ABORT_WINDOW_US:
                    self.log.event(now, "aborted")
                    self.recorder.event(now, "Aborted")
                    self._enter_end("Session aborted. Press Esc to close.")
                else:
                    self.esc_t = now
        elif self.mode == "end" and key == Qt.Key.Key_Escape:
            self.close()

    def closeEvent(self, e) -> None:
        if not self._closed:
            self._closed = True
            if self.mode == "stimulus":
                self.log.event(self.source.now_us(), "aborted", "window_closed")
                self._enter_end("Window closed.")
            self.source.stop()
            self.recorder.close()
            self.log.close()
        super().closeEvent(e)

    # -- drawing -------------------------------------------------------------
    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        w, h = self.width(), self.height()
        if self.mode == "calibration" and self.calibration:
            self.calibration.paint(p, w, h)
            return
        if self.mode == "stimulus" and self.current:
            p.drawImage(QRectF(0, 0, w, h), self.live_image or self.current.image)
            if self.source.show_gaze:
                self._paint_gaze_ring(p, w, h)
            if self.debug and self.phase in (VIEW, FEEDBACK_ID):
                self._paint_debug(p, w, h)
            return
        p.fillRect(0, 0, w, h, QColor(self.session.background))
        font = QFont()
        font.setPixelSize(max(14, h // 36))
        p.setFont(font)
        p.setPen(QColor("#222222"))
        p.drawText(QRectF(w * 0.1, 0, w * 0.8, h), int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
                   self.message)

    def _paint_gaze_ring(self, p: QPainter, w: int, h: int) -> None:
        """An AOI counts as looked at when this ring touches it. Hidden while the eyes are not seen."""
        s = self.painted_sample = self.engine.last_sample
        if s is None or not s.valid or self.frozen_t is not None:
            return
        r = self.engine.tolerance_px * w / self.engine.layout.screen_w
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(Qt.BrushStyle.NoBrush)
        # dark under light, to be visible on any picture
        for color, width in ((QColor(0, 0, 0, 90), h / 200), (QColor(255, 255, 255, 170), h / 500)):
            p.setPen(QPen(color, width))
            p.drawEllipse(QPointF(s.x * w, s.y * h), r, r)

    def _paint_debug(self, p: QPainter, w: int, h: int) -> None:
        layout = self.engine.layout
        sx, sy = w / layout.screen_w, h / layout.screen_h
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont()
        font.setPixelSize(max(11, h // 70))
        p.setFont(font)
        for aid, tr in self.engine.trackers.items():
            pts = [layout.image_to_screen_px(u, v) for u, v in tr.aoi.polygon]
            poly = QPolygonF([QPointF(x * sx, y * sy) for x, y in pts])
            active = tr.state != tr.OUTSIDE
            p.setPen(QPen(QColor(tr.aoi.color), 3 if active else 1.5, Qt.PenStyle.SolidLine if active else Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolygon(poly)
            if self.engine.tolerance_px > 0:  # the area that counts: everything within this wide outline
                wide = QColor(tr.aoi.color)
                wide.setAlpha(50)
                p.setPen(QPen(wide, 2 * self.engine.tolerance_px * sx, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                              Qt.PenJoinStyle.RoundJoin))
                p.drawPolygon(poly)
                p.setPen(QColor(tr.aoi.color))
            p.drawText(poly.boundingRect().topLeft() + QPointF(4, -4), f"{aid}  {tr.dwell_us / 1000:.0f} ms")
        for metric in self.engine.metrics.values():
            self._paint_metric(p, metric, sx, sy, h)
        s = self.engine.last_sample
        if s and s.valid:
            p.setPen(QPen(QColor("#D55E00"), 2))
            p.setBrush(QColor(213, 94, 0, 90))
            p.drawEllipse(QPointF(s.x * w, s.y * h), 12, 12)
        p.setPen(QColor("#D55E00"))
        p.drawText(QPointF(10, h - 10), "DEBUG OVERLAY (D to hide) - not part of the recorded media")

    @staticmethod
    def _paint_metric(p: QPainter, metric, sx: float, sy: float, h: int) -> None:
        """Latest saccades (solid green: counted, dashed grey: ignored) and the running score."""
        for sac in metric.recent:
            p.setPen(QPen(QColor("#009E73"), 2.5) if sac.counted else QPen(QColor("#999999"), 1.5, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(sac.start.x * sx, sac.start.y * sy), QPointF(sac.end.x * sx, sac.end.y * sy))
        r = live_values(0, metric.result())
        p.setPen(QColor("#D55E00"))
        p.drawText(QPointF(10, h - 10 - 1.5 * p.font().pixelSize()),
                   f"score {r.get('score', '--')}  n={r['n']}  horizontal {r.get('horizontal', '--')} %  "
                   f"vertical {r.get('vertical', '--')} %  oblique {r.get('oblique', '--')} %"
                   + (f"  |  along {metric.axis}: {metric.matching()}" if hasattr(metric, "matching") else ""))
