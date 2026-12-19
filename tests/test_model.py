from pathlib import Path

import pytest

from tobii_adapt.stimuli import Aoi, ConfigError, load_session

ROOT = Path(__file__).resolve().parents[1]


def test_bundled_session_loads():
    s = load_session(ROOT / "stimuli" / "session.yaml")
    assert s.stimuli[0].id == "example_xt_graph"
    st = s.stimuli[0]
    assert {a.id for a in st.aois} >= {"y_axis", "point_t4"}
    assert all(h.aoi in {a.id for a in st.aois} for h in st.hints)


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
