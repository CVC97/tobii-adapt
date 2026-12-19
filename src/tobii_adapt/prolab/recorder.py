"""High-level Pro Lab recording used by the app.

* Keeps the WebSocket connections alive (background pings).
* Converts timestamps from the gaze source's clock to Pro Lab's clock.
* During a recording, sends events from a worker thread so the display loop
  never blocks on Pro Lab. Errors are collected and reported at the end
  instead of crashing a running session.

Pro Lab's timeline must be gap-free: each media segment ends exactly when the
next one starts. We send each segment when it ends, with explicit start and end.
"""

from __future__ import annotations

import logging
import queue
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .client import ProLabClient

log = logging.getLogger(__name__)

KEEPALIVE_S = 10.0


@dataclass
class MediaSpec:
    name: str  # unique media name incl. extension, e.g. "xt_graph__base__1a2b3c4d.png"
    path: Path
    aois: list[dict]  # see ProLabClient.add_aois


class ClockSync:
    """Offset between the gaze source clock and Pro Lab's clock."""

    def __init__(self, client: ProLabClient, now_us: Callable[[], int], rounds: int = 7) -> None:
        best = None
        for _ in range(rounds):
            t0 = now_us()
            p = client.get_timestamp_us()
            t1 = now_us()
            rtt = t1 - t0
            if best is None or rtt < best[0]:
                best = (rtt, p - (t0 + t1) // 2)
        self.rtt_us, self.offset_us = best

    def to_prolab(self, t_local_us: int) -> int:
        return t_local_us + self.offset_us


class ProLabRecorder:
    enabled = True

    def __init__(self, now_us: Callable[[], int], host: str = "localhost", port: int = 8080,
                 client: ProLabClient | None = None) -> None:
        self.client = client or ProLabClient(host, port)
        self.now_us = now_us
        self.api_version = self.client.get_api_version()
        self.project = self.client.get_project_info()
        self.media_ids: dict[str, str] = {}
        self.participant_id: str | None = None
        self.recording_id: str | None = None
        self.sync: ClockSync | None = None
        self.errors: list[str] = []
        self._segment: tuple[str, int] | None = None  # (media name, local start)
        self._jobs: "queue.Queue[Callable[[], None] | None]" = queue.Queue()
        self._worker = threading.Thread(target=self._run, name="prolab", daemon=True)
        self._worker.start()

    # -- setup (synchronous, before the recording) ---------------------------
    def info(self) -> dict:
        return {
            "api_version": self.api_version,
            "project_name": self.project.get("project_name"),
            "project_id": self.project.get("project_id"),
            "participant_id": self.participant_id,
            "recording_id": self.recording_id,
            "clock_offset_us": self.sync.offset_us if self.sync else None,
            "clock_sync_rtt_us": self.sync.rtt_us if self.sync else None,
            "errors": self.errors,
        }

    def prepare(self, participant: str, media: list[MediaSpec],
                progress: Callable[[str], None] = lambda msg: None) -> None:
        self.participant_id = self.client.ensure_participant(participant)
        for i, m in enumerate(media, 1):
            progress(f"Uploading media to Pro Lab ({i}/{len(media)}): {m.name}")
            mid = self.client.ensure_media(m.path, m.name)
            self.media_ids[m.name] = mid
            if m.aois:
                self.client.add_aois(mid, m.aois)

    def start(self, recording_name: str, screen_w: int, screen_h: int) -> None:
        state = self.client.get_state()
        if state != "ready":
            raise RuntimeError(
                f"Pro Lab is not ready to record (state: {state!r}).\n"
                "In Pro Lab, open the External Presenter project and go to the Record tab."
            )
        self.sync = ClockSync(self.client, self.now_us)
        self.recording_id = self.client.start_recording(recording_name, self.participant_id, screen_w, screen_h)

    # -- during the recording (asynchronous) --------------------------------
    def show_media(self, name: str, t_local_us: int) -> None:
        """The screen now shows media ``name`` (since t_local_us)."""
        self._close_segment(t_local_us)
        self._segment = (name, t_local_us)

    def event(self, t_local_us: int, event_type: str, value: str = "") -> None:
        rid, t = self.recording_id, self.sync.to_prolab(t_local_us)
        self._submit(lambda: self.client.send_custom_event(rid, t, event_type, value))

    def stop(self, t_local_us: int) -> None:
        """End the recording: close the last segment, stop and finalize. Blocks until done."""
        self._close_segment(t_local_us)
        self._segment = None
        rid = self.recording_id

        def finish() -> None:
            self.client.stop_recording()
            self.client.finalize_recording(rid)

        self._submit(finish)
        self._jobs.join()

    def close(self) -> None:
        self._jobs.put(None)
        self._worker.join(timeout=5)
        self.client.close()

    # -- internals -----------------------------------------------------------
    def _close_segment(self, t_end_local: int) -> None:
        if self._segment is None:
            return
        name, t_start = self._segment
        rid, mid = self.recording_id, self.media_ids[name]
        start, end = self.sync.to_prolab(t_start), self.sync.to_prolab(t_end_local)
        self._submit(lambda: self.client.send_stimulus_event(rid, mid, start, end))

    def _submit(self, job: Callable[[], None]) -> None:
        self._jobs.put(job)

    def _run(self) -> None:
        while True:
            try:
                job = self._jobs.get(timeout=KEEPALIVE_S)
            except queue.Empty:
                try:
                    self.client.ping()
                except Exception as e:  # noqa: BLE001
                    self.errors.append(f"keepalive: {e}")
                continue
            if job is None:
                self._jobs.task_done()
                return
            try:
                job()
            except Exception as e:  # noqa: BLE001
                log.exception("Pro Lab job failed")
                self.errors.append(str(e))
            finally:
                self._jobs.task_done()


class NullRecorder:
    """Stand-in when Pro Lab is not used (development, or own-logging-only runs)."""

    enabled = False
    errors: list[str] = []

    def info(self) -> dict:
        return {"enabled": False}

    def prepare(self, participant, media, progress=lambda msg: None) -> None:
        pass

    def start(self, recording_name, screen_w, screen_h) -> None:
        pass

    def show_media(self, name, t_local_us) -> None:
        pass

    def event(self, t_local_us, event_type, value="") -> None:
        pass

    def stop(self, t_local_us) -> None:
        pass

    def close(self) -> None:
        pass
