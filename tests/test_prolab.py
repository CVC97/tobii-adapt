"""Recorder logic against a fake Pro Lab client (no Pro Lab needed)."""

from tobii_adapt.prolab import ProLabRecorder

OFFSET = 1_000_000_000


class FakeClient:
    def __init__(self):
        self.calls = []
        self.now = 0

    def get_api_version(self):
        return "1.0"

    def get_project_info(self):
        return {"project_name": "test", "project_id": "p"}

    def get_timestamp_us(self):
        return self.now + OFFSET

    def ensure_participant(self, name):
        return "pid"

    def ensure_media(self, path, name):
        return f"id-{name}"

    def add_aois(self, media_id, aois):
        self.calls.append(("add_aois", media_id, len(aois)))

    def get_state(self):
        return "ready"

    def start_recording(self, *a):
        return "rec"

    def send_stimulus_event(self, rid, mid, start, end=None):
        self.calls.append(("stim", mid, start, end))

    def send_custom_event(self, rid, t, kind, value=""):
        self.calls.append(("custom", kind, t))

    def stop_recording(self):
        self.calls.append(("stop",))

    def finalize_recording(self, rid):
        self.calls.append(("finalize", rid))

    def ping(self):
        pass

    def close(self):
        pass


def test_segments_are_gap_free_and_in_prolab_time():
    fake = FakeClient()
    rec = ProLabRecorder(lambda: fake.now, client=fake)
    rec.media_ids = {"a.png": "A", "b.png": "B"}
    rec.participant_id = "pid"
    rec.start("r", 1920, 1080)
    assert rec.sync.offset_us == OFFSET

    rec.show_media("a.png", 100)
    rec.event(150, "HintShown", "x")
    rec.show_media("b.png", 200)
    rec.stop(300)
    rec.close()

    stims = [c for c in fake.calls if c[0] == "stim"]
    assert stims == [("stim", "A", 100 + OFFSET, 200 + OFFSET), ("stim", "B", 200 + OFFSET, 300 + OFFSET)]
    assert ("custom", "HintShown", 150 + OFFSET) in fake.calls
    assert fake.calls[-2:] == [("stop",), ("finalize", "rec")]
    assert rec.errors == []


def test_errors_are_collected_not_raised():
    fake = FakeClient()

    def boom(*a):
        raise RuntimeError("nope")

    fake.send_custom_event = boom
    rec = ProLabRecorder(lambda: fake.now, client=fake)
    rec.participant_id = "pid"
    rec.start("r", 1920, 1080)
    rec.event(10, "X")
    rec.stop(20)
    rec.close()
    assert any("nope" in e for e in rec.errors)
