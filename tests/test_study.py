"""Group assignment, yoking and task order (no Qt)."""

import json
import random
from pathlib import Path

import pytest

from tobii_adapt.stimuli import load_session
from tobii_adapt.study import StudyError, fingerprint, make_plan, write_schedule

LEARNING = Path(__file__).resolve().parents[1] / "stimuli" / "partial_derivatives_1_learning.yaml"


@pytest.fixture(scope="module")
def session():
    return load_session(LEARNING)


def ig_session(root, session, name, source="tobii", undecided=0, participant=None):
    plan = make_plan(session, "IG", root, name, source, random.Random(name))
    folder = root / f"{name}_1"
    folder.mkdir()
    (folder / "meta.json").write_text(json.dumps({"completed": True, "study": plan.info()}))
    hints = {plan.session.stimuli[3].id: [{"hint": "cue", "start_ms": 8010.5, "end_ms": 13020.0}]}
    write_schedule(folder, plan, participant or name, source, hints, undecided)
    return plan


def test_order_is_shuffled_with_the_instructions_first(session, tmp_path):
    orders = set()
    for seed in range(20):
        stimuli = make_plan(session, "KG2", tmp_path, "P", "tobii", random.Random(seed)).session.stimuli
        assert stimuli[0].id == "pd_intro_learning" and len(stimuli) == 13
        asked = [s.task.quantity for s in stimuli[1:]]
        assert all(a != b for a, b in zip(asked, asked[1:]))
        orders.add(tuple(s.id for s in stimuli))
    assert len(orders) == 20


def test_kg1_gets_hints_and_order_of_an_unused_partner(session, tmp_path):
    ig = {f"{n}_1": ig_session(tmp_path, session, n) for n in ("A", "B")}
    seen = []
    for i in range(2):
        plan = make_plan(session, "KG1", tmp_path, f"K{i}", "tobii")
        partner = ig[plan.partner]
        assert plan.hint_mode == "yoked"
        assert [s.id for s in plan.session.stimuli] == [s.id for s in partner.session.stimuli]
        (sid, hints), = plan.schedules.items()
        assert sid == partner.session.stimuli[3].id and (hints[0].start_ms, hints[0].end_ms) == (8010.5, 13020.0)
        seen.append(plan.partner)
        (tmp_path / f"K{i}_1").mkdir()
        (tmp_path / f"K{i}_1" / "meta.json").write_text(json.dumps({"completed": True, "study": plan.info()}))
    assert sorted(seen) == ["A_1", "B_1"]
    with pytest.raises(StudyError, match="already used: 2"):
        make_plan(session, "KG1", tmp_path, "K3", "tobii")


def test_aborted_kg1_session_leaves_the_partner_free(session, tmp_path):
    ig_session(tmp_path, session, "A")
    plan = make_plan(session, "KG1", tmp_path, "K", "tobii")
    (tmp_path / "K_1").mkdir()
    (tmp_path / "K_1" / "meta.json").write_text(json.dumps({"study": plan.info()}))
    assert make_plan(session, "KG1", tmp_path, "K2", "tobii").partner == "A_1"


@pytest.mark.parametrize("kw", [{"source": "mouse"}, {"undecided": 3}, {"participant": "K"}])
def test_unsuitable_partners(session, tmp_path, kw):
    ig_session(tmp_path, session, "A", **kw)
    with pytest.raises(StudyError):
        make_plan(session, "KG1", tmp_path, "K", "tobii")


def test_changed_settings_make_partners_unusable(session, tmp_path):
    ig_session(tmp_path, session, "A")
    folder = tmp_path / "A_1" / "hint_schedule.json"
    data = json.loads(folder.read_text())
    assert data["fingerprint"] == fingerprint(session)
    folder.write_text(json.dumps({**data, "fingerprint": "other"}))
    with pytest.raises(StudyError):
        make_plan(session, "KG1", tmp_path, "K", "tobii")


def test_group_is_required_only_with_adaptive_hints(session, tmp_path):
    with pytest.raises(StudyError, match="needs a group"):
        make_plan(session, "", tmp_path, "P", "tobii")
    transfer = load_session(LEARNING.with_name("partial_derivatives_2_transfer.yaml"))
    plan = make_plan(transfer, "", tmp_path, "P", "tobii")
    assert not transfer.adaptive and plan.session is transfer
