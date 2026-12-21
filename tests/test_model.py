from pathlib import Path

import pytest

from tobii_adapt.stimuli import Aoi, ConfigError, load_session
from tobii_adapt.stimuli.model import load_stimulus

ROOT = Path(__file__).resolve().parents[1]


def test_bundled_sessions_load():
    files = sorted((ROOT / "stimuli").glob("*.yaml"))
    assert files
    for f in files:
        s = load_session(f)
        assert s.stimuli
        for st in s.stimuli:
            assert all(h.aoi in {a.id for a in st.aois} for h in st.hints if not h.metric)


def test_instructions_stimulus_loads():
    st = load_stimulus(ROOT / "stimuli" / "instructions")
    assert st.aois == () and st.hints == () and st.advance == "key"


def test_example_stimulus_loads():
    st = load_stimulus(ROOT / "stimuli" / "example_xt_graph")
    assert {a.id for a in st.aois} >= {"y_axis", "point_t4"}


def test_medusa_stimulus_loads():
    st = load_stimulus(ROOT / "stimuli" / "medusa")
    eyes, shield = st.aoi("medusa_eyes"), st.aoi("perseus_shield")
    assert eyes.contains(792 / 1672, 307 / 941) and eyes.contains(845 / 1672, 307 / 941)  # both eye glows
    assert shield.contains(1324 / 1672, 548 / 941)  # shield centre
    assert not shield.contains(1324 / 1672, 498 / 941)  # Perseus' helmet, above the shield
    assert eyes.grace_ms > shield.grace_ms  # glances at the eyes add up, separate passes over the shield do not
    hints = {h.id: h for h in st.hints}
    assert hints["lost"].aoi == "medusa_eyes" and hints["won"].aoi == "perseus_shield"
    assert hints["lost"].final and hints["won"].final
    assert hints["lost"].dwell_ms < hints["won"].dwell_ms


def test_polygon_contains():
    tri = Aoi("t", ((0, 0), (1, 0), (0, 1)))
    assert tri.contains(0.2, 0.2)
    assert not tri.contains(0.8, 0.8)


def _write(tmp_path, stim_yaml, session_extra=""):
    d = tmp_path / "s1"
    d.mkdir()
    (d / "img.png").write_bytes(b"not really a png")
    (d / "stimulus.yaml").write_text(stim_yaml)
    (tmp_path / "session.yaml").write_text(f"stimuli: [s1]\n{session_extra}")
    return tmp_path / "session.yaml"


def test_unknown_trigger_aoi_is_reported(tmp_path):
    p = _write(tmp_path, """
id: s1
image: img.png
aois: [{id: a, rect: [0, 0, 0.5, 0.5]}]
hints: [{id: h, text: hi, box: [0, 0, 0.1, 0.1], trigger: {aoi: nope}}]
""")
    with pytest.raises(ConfigError, match="nope"):
        load_session(p)


def test_defaults_apply(tmp_path):
    p = _write(tmp_path, """
id: s1
image: img.png
aois: [{id: a, rect: [0, 0, 0.5, 0.5]}]
hints: [{id: h, text: hi, box: [0, 0, 0.1, 0.1], trigger: {aoi: a}}]
""", "defaults: {dwell_ms: 777, grace_ms: 42, advance: {after_s: 5}}\n")
    st = load_session(p).stimuli[0]
    assert st.hints[0].dwell_ms == 777
    assert st.grace_ms == 42
    assert st.advance == "time" and st.advance_after_s == 5


def test_missing_image(tmp_path):
    p = _write(tmp_path, "id: s1\nimage: missing.png\n")
    with pytest.raises(ConfigError, match="image not found"):
        load_session(p)


def test_aoi_grace_and_final_hint(tmp_path):
    p = _write(tmp_path, """
id: s1
image: img.png
aois: [{id: a, rect: [0, 0, 0.5, 0.5], grace_ms: 900}, {id: b, rect: [0.5, 0.5, 0.5, 0.5]}]
hints: [{id: h, text: hi, box: [0, 0, 0.1, 0.1], trigger: {aoi: a}, final: true}]
""")
    st = load_session(p).stimuli[0]
    assert st.aoi("a").grace_ms == 900 and st.aoi("b").grace_ms is None
    assert st.hints[0].final


def test_default_session_file_exists():
    from tobii_adapt import paths

    assert paths.default_session_file().is_file()


def test_divergence_session():
    s = load_session(ROOT / "stimuli" / "divergence.yaml")
    assert [st.id for st in s.stimuli] == ["divergence_field_a", "divergence_field_b", "divergence_field_c"]
    for st in s.stimuli:
        assert st.metrics[0].aoi == "field" and "{score}" in st.feedback.text
        x, y, w, h = st.feedback.box
        assert not st.aoi("field").contains(x, y) and x + w <= 1 and y + h <= 1


@pytest.mark.parametrize("extra, message", [
    ("metrics: [{id: m, aoi: nope}]", "nope"),
    ("metrics: [{id: m, aoi: a, type: magic}]", "magic"),
    ("metrics: [{id: m, aoi: a, window: 0}]", "window"),
    ("hints: [{id: feedback, text: x, box: [0, 0, 1, 1], trigger: {aoi: a}}]", "reserved"),
])
def test_metric_config_errors(tmp_path, extra, message):
    p = _write(tmp_path, f"id: s1\nimage: img.png\naois: [{{id: a, rect: [0, 0, 1, 1]}}]\n{extra}\n")
    with pytest.raises(ConfigError, match=message):
        load_session(p)
