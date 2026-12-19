"""Low-level client for the Tobii Pro Lab API (External Presenter workflow).

Pro Lab exposes three WebSocket services on localhost:8080:
``/clock``, ``/project`` and ``/record/externalpresenter``. Each request is a
JSON object with an "operation"; each response carries a "status_code"
(0 = OK). Connections die after ~30 s without traffic, so the caller must
call :meth:`ping` regularly (see ``recorder.ProLabRecorder``).

Protocol details follow Tobii's Pro Lab API documentation and the open-source
Titta toolbox (TalkToProLab), which has been used with Pro Lab for years.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

from websocket import create_connection

STATUS = {
    0: "Operation successful",
    100: "Bad request",
    101: "Invalid parameter",
    102: "Operation was unsuccessful",
    103: "Operation cannot be executed in current state",
    104: "Access to the service is forbidden",
    105: "Authorization during connection to a service has not been provided",
    201: "Recording finalization failed",
}

MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".bmp": "image/bmp", ".gif": "image/gif"}
CHUNK = 64_000


class ProLabError(RuntimeError):
    def __init__(self, operation: str, response: dict) -> None:
        code = response.get("status_code")
        super().__init__(f"Pro Lab {operation} failed: {code} ({STATUS.get(code, 'unknown')}) {response}")
        self.operation = operation
        self.status_code = code
        self.response = response


class ProLabClient:
    def __init__(self, host: str = "localhost", port: int = 8080, timeout: float = 15.0) -> None:
        base = f"ws://{host}:{port}"
        q = "?client_id=tobii_adapt"
        try:
            self._conns = {
                "clock": create_connection(f"{base}/clock{q}", timeout=timeout),
                "project": create_connection(f"{base}/project{q}", timeout=timeout),
                "presenter": create_connection(f"{base}/record/externalpresenter{q}", timeout=timeout),
            }
        except OSError as e:
            raise ConnectionError(
                f"Cannot reach Tobii Pro Lab at {base}. Is Pro Lab running with an External Presenter "
                f"project open?\n({e})"
            ) from e
        self._lock = threading.RLock()

    # -- plumbing ----------------------------------------------------------
    def _call(self, conn: str, msg: dict) -> dict:
        with self._lock:
            ws = self._conns[conn]
            ws.send(json.dumps(msg))
            resp = json.loads(ws.recv())
        if resp.get("status_code") != 0:
            raise ProLabError(msg["operation"], resp)
        return resp

    def ping(self) -> None:
        with self._lock:
            for ws in self._conns.values():
                ws.ping()

    def close(self) -> None:
        with self._lock:
            for ws in self._conns.values():
                try:
                    ws.close()
                except Exception:
                    pass

    # -- clock ---------------------------------------------------------------
    def get_api_version(self) -> str:
        return self._call("clock", {"operation": "GetApiVersion"}).get("version", "?")

    def get_timestamp_us(self) -> int:
        return int(self._call("clock", {"operation": "GetTimestamp"})["timestamp"])

    # -- project -------------------------------------------------------------
    def get_project_info(self) -> dict:
        return self._call("project", {"operation": "GetProjectInfo"})

    def list_participants(self) -> list[dict]:
        return self._call("project", {"operation": "ListParticipants"})["participant_list"]

    def ensure_participant(self, name: str) -> str:
        """Return the id of participant ``name``, creating it if needed."""
        for p in self.list_participants():
            if p["participant_name"] == name:
                return p["participant_id"]
        return self._call("project", {"operation": "AddParticipant", "participant_name": name})["participant_id"]

    def list_media(self) -> list[dict]:
        return self._call("project", {"operation": "ListMedia"})["media_list"]

    def upload_media(self, path: Path, name: str) -> str:
        """Upload an image; ``name`` should include the extension. Returns the media id."""
        mime = MIME.get(path.suffix.lower())
        if mime is None:
            raise ValueError(f"Unsupported media type: {path.suffix}")
        data = path.read_bytes()
        with self._lock:
            ws = self._conns["project"]
            ws.send(json.dumps({"operation": "UploadMedia", "mime_type": mime, "media_name": name,
                                "media_size": str(len(data))}))
            resp = json.loads(ws.recv())
            if resp.get("status_code") != 0:
                raise ProLabError("UploadMedia", resp)
            for i in range(0, len(data), CHUNK):
                ws.send_binary(data[i:i + CHUNK])
            resp = json.loads(ws.recv())  # final response once all bytes arrived
        if resp.get("status_code") != 0:
            raise ProLabError("UploadMedia", resp)
        return resp["media_id"]

    def ensure_media(self, path: Path, name: str) -> str:
        """Upload unless media with this name exists. Pro Lab lists names without extension."""
        stem = Path(name).stem
        for m in self.list_media():
            if m["media_name"] in (name, stem):
                return m["media_id"]
        return self.upload_media(path, name)

    def add_aois(self, media_id: str, aois: list[dict], merge_mode: str = "replace_aois") -> dict:
        """aois: [{"name", "color" (hex without #), "vertices": [(x, y), ...] in media pixels, "tags": [...]}]"""
        payload = []
        for a in aois:
            payload.append({
                "name": a["name"],
                "color": a["color"].lstrip("#").upper(),
                "key_frames": [{
                    "is_active": True,
                    "seconds": 0,
                    "vertices": [{"x": round(x), "y": round(y)} for x, y in a["vertices"]],
                }],
                "tags": a.get("tags", []),
            })
        return self._call("project", {"operation": "AddAois", "media_id": media_id, "aois": payload,
                                      "merge_mode": merge_mode})

    # -- external presenter --------------------------------------------------
    def get_state(self) -> str:
        return self._call("presenter", {"operation": "GetState"})["state"]

    def start_recording(self, name: str, participant_id: str, screen_w: int, screen_h: int,
                        screen_latency_us: int = 10_000) -> str:
        return self._call("presenter", {
            "operation": "StartRecording", "recording_name": name, "participant_id": participant_id,
            "screen_latency": screen_latency_us, "screen_width": screen_w, "screen_height": screen_h,
        })["recording_id"]

    def stop_recording(self) -> None:
        self._call("presenter", {"operation": "StopRecording"})

    def finalize_recording(self, recording_id: str) -> None:
        self._call("presenter", {"operation": "FinalizeRecording", "recording_id": recording_id})

    def send_stimulus_event(self, recording_id: str, media_id: str, start_us: int, end_us: int | None = None,
                            background: str | None = None) -> None:
        msg = {"operation": "SendStimulusEvent", "recording_id": recording_id, "media_id": media_id,
               "start_timestamp": str(start_us)}
        if end_us is not None:
            msg["end_timestamp"] = str(end_us)
        if background:
            msg["background"] = background.lstrip("#").upper()
        self._call("presenter", msg)

    def send_custom_event(self, recording_id: str, t_us: int, event_type: str, value: str = "") -> None:
        value = value.replace("\r", " ").replace("\n", " | ").replace("\t", " ")
        self._call("presenter", {"operation": "SendCustomEvent", "recording_id": recording_id,
                                 "timestamp": str(t_us), "event_type": event_type, "value": value})
