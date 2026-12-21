"""Study groups for sessions with gaze-triggered hints. Pure Python, no Qt.

    IG    hints appear when the participant's own gaze calls for them
    KG1   yoked control: the hints of one IG participant, at the same times
    KG2   no hints

A complete IG session leaves a ``hint_schedule.json`` in its session folder. A
KG1 session draws one of these at random. Each can be used once, and only if
it was made with exactly the same stimuli and settings (``fingerprint``) and the
same kind of gaze source, so that test runs with the mouse never end up as the
partner of a real participant. The KG1 session also takes over the task order.
"""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass, field, replace
from itertools import groupby
from pathlib import Path

from .stimuli import ScheduledHint, Session

GROUPS = {
    "IG": ("adaptive", "IG: gaze-adaptive hints"),
    "KG1": ("yoked", "KG1: hints of an IG participant (yoked)"),
    "KG2": ("none", "KG2: no hints"),
}
SCHEDULE_FILE = "hint_schedule.json"
MAX_UNDECIDED = 2  # an IG session with more tasks without a decision (poor tracking) is no partner


class StudyError(ValueError):
    pass


@dataclass(frozen=True)
class Plan:
    """What one participant gets."""

    session: Session  # tasks in the order to be shown
    group: str = ""
    hint_mode: str = "adaptive"
    schedules: dict[str, tuple[ScheduledHint, ...]] = field(default_factory=dict)  # by stimulus id
    partner: str = ""  # KG1: session folder of the IG participant
    fingerprint: str = ""

    def info(self) -> dict:
        return {"group": self.group, "hint_mode": self.hint_mode, "partner": self.partner,
                "fingerprint": self.fingerprint}


def make_plan(session: Session, group: str, sessions_dir: Path, participant: str, source: str,
              rng: random.Random | None = None) -> Plan:
    rng = rng or random.Random()
    if not session.adaptive:
        return Plan(shuffle_tasks(session, rng) if session.shuffle_tasks else session)
    if group not in GROUPS:
        raise StudyError(f"\"{session.title}\" needs a group ({', '.join(GROUPS)}).")
    mode, fp = GROUPS[group][0], fingerprint(session)
    if group == "KG1":
        partner = rng.choice(find_partners(sessions_dir, fp, participant, source))
        data = json.loads((partner / SCHEDULE_FILE).read_text(encoding="utf-8"))
        schedules = {sid: tuple(ScheduledHint(**h) for h in hints) for sid, hints in data["hints"].items()}
        return Plan(apply_order(session, data["order"]), group, mode, schedules, partner.name, fp)
    if session.shuffle_tasks:
        session = shuffle_tasks(session, rng)
    return Plan(session, group, mode, fingerprint=fp)


def find_partners(sessions_dir: Path, fp: str, participant: str, source: str) -> list[Path]:
    """IG sessions that a KG1 participant can be yoked to. Raises StudyError if there are none."""
    used, found = set(), []
    for meta_file in sorted(sessions_dir.glob("*/meta.json")):
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        study = meta.get("study") or {}
        if study.get("partner") and meta.get("completed"):
            used.add(study["partner"])
        schedule = meta_file.with_name(SCHEDULE_FILE)
        if not schedule.is_file():
            continue
        data = json.loads(schedule.read_text(encoding="utf-8"))
        if (data["fingerprint"] == fp and data["source"] == source and data["participant"] != participant
                and data["undecided"] <= MAX_UNDECIDED):
            found.append(meta_file.parent)
    free = [p for p in found if p.name not in used]
    if not free:
        raise StudyError("No IG session is available for this KG1 participant. It must be complete, have the same "
                         "stimuli, settings and gaze source, usable tracking, and not have been used before.\n\n"
                         f"Suitable but already used: {len(found)}")
    return free


def write_schedule(folder: Path, plan: Plan, participant: str, source: str,
                   hints: dict[str, list[dict]], undecided: int) -> None:
    data = {"participant": participant, "source": source, "fingerprint": plan.fingerprint, "undecided": undecided,
            "order": [s.id for s in plan.session.stimuli], "hints": hints}
    (folder / SCHEDULE_FILE).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def fingerprint(session: Session) -> str:
    """Changes with any change to the session file, a stimulus file or an image; not with the task order."""
    h = hashlib.sha256(session.path.read_bytes())
    for s in sorted(session.stimuli, key=lambda s: s.id):
        for part in (s.id.encode(), (s.folder / "stimulus.yaml").read_bytes(), s.image.read_bytes()):
            h.update(hashlib.sha256(part).digest())
    return h.hexdigest()[:16]


def shuffle_tasks(session: Session, rng: random.Random) -> Session:
    """Shuffle each run of consecutive tasks. Other stimuli (instructions) keep their place."""
    out = []
    for is_task, run in groupby(session.stimuli, key=lambda s: s.task is not None):
        run = list(run)
        out += _shuffled(run, rng) if is_task else run
    return replace(session, stimuli=tuple(out))


def _shuffled(tasks: list, rng: random.Random) -> list:
    """Random order, if possible without asking for the same quantity twice in a row."""
    order = list(tasks)
    for _ in range(1000):
        rng.shuffle(order)
        if all(a.task.quantity != b.task.quantity for a, b in zip(order, order[1:])):
            break
    return order


def apply_order(session: Session, ids: list[str]) -> Session:
    by_id = {s.id: s for s in session.stimuli}
    if sorted(by_id) != sorted(ids):
        raise StudyError("The IG session has different stimuli than this one.")
    return replace(session, stimuli=tuple(by_id[i] for i in ids))
