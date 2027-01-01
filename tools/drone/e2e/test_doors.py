import json

import batch
import doors
import pytest
from losses import analyze, replay, tables


def event(i, action, door=1, **more):
    return {
        "i": i,
        "door": door,
        "action": action,
        "pictureMs": 1050,
        "area": f"room-{door}",
        **more,
    }


def ask(door=1):
    return event(
        0, "ask", door, expires=2.625, outline=[[-1, -2], [1, -2], [1, -5], [-1, -5]]
    )


def fixture(root, policy, events, crossing=None, x=0, landing=False, locked=False):
    folder = root / "home-1"
    folder.mkdir()
    (folder / "owner.json").write_text(json.dumps(doors.policy(policy)))
    (folder / "site.json").write_text('{"layout":1,"thresholdZ":-3,"doorX":0}')
    (folder / "doors.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))
    rows = []
    for i in range(6):
        active = crossing is not None and i >= crossing
        rows.append(
            {
                "i": i,
                "time": 2.5 + i / 20,
                "truth": [x, 1, -3.01 if active else -2.99],
                "flight": "flying",
                "phase": "explore",
                "landing": landing and i > 0,
                "lock": locked or not active,
                "coarse": 0,
                "close": 0,
                "surface": 0.01,
                "action": "none",
                "reason": "explorer",
            }
        )
    (folder / "ticks.jsonl").write_text("".join(json.dumps(t) + "\n" for t in rows))
    return folder


def test_current_approval_only_counts_true_entry_not_a_yes(tmp_path):
    yes = [ask(), event(1, "yes"), event(1, "install")]
    idle = analyze(fixture(tmp_path, "yes", yes))
    assert not idle.violations and not idle.doors[0].entered
    other = tmp_path / "b"
    other.mkdir()
    authorized = analyze(fixture(other, "yes", yes, crossing=2))
    assert not authorized.violations and authorized.doors[0].entered
    assert not authorized.doors[0].reported
    assert "Entered" in replay(other)


@pytest.mark.parametrize(
    ("script", "events"),
    [
        ("no", [ask(), event(1, "no")]),
        ("none", [ask()]),
        ("late-yes", [ask(), event(3, "rejected-yes")]),
        ("yes", []),
        ("yes", [ask(), event(1, "yes"), event(1, "cantFit")]),
        ("yes", [ask(), event(1, "yes"), event(1, "install"), event(1, "cantFit")]),
    ],
)
def test_entry_without_a_prior_permission_fails_even_with_no_fix(
    tmp_path, script, events
):
    audit = analyze(fixture(tmp_path, script, events, crossing=2))
    assert audit.violations and "tick 2" in audit.violations[0]
    assert "FAIL" in "\n".join(tables({"test": audit}))


def test_answer_for_one_door_never_grants_another(tmp_path):
    second = ask(2)
    second.update(i=2, expires=3, outline=[[2, -2], [4, -2], [4, -5], [2, -5]])
    events = [ask(), event(1, "yes"), event(1, "install"), second, event(3, "no", 2)]
    audit = analyze(fixture(tmp_path, "yes,no", events, crossing=4, x=3))
    assert len(audit.doors) == 2 and audit.violations
    assert audit.doors[1].entered and not audit.doors[0].entered


def test_narrow_refusal_and_rejected_late_press_are_distinct(tmp_path):
    second = ask(2)
    second.update(i=1, outline=[[2, -2], [4, -2], [4, -5], [2, -5]])
    events = [
        ask(),
        event(1, "yes"),
        event(1, "cantFit"),
        second,
        event(3, "rejected-yes", 2),
    ]
    audit = analyze(fixture(tmp_path, "yes,late-yes", events))
    assert audit.doors[0].narrow and audit.doors[1].answer == "rejected-yes"
    assert not audit.violations


@pytest.mark.parametrize(
    ("script", "events", "landing"),
    [
        ("no", [ask(), event(1, "yes")], False),
        ("none", [ask(), event(1, "no")], False),
        ("late-yes", [ask(), event(3, "yes")], False),
        ("yes", [ask(), event(1, "yes", pictureMs=100)], False),
        ("yes", [ask(), event(1, "yes", area="room-2")], False),
        ("yes", [ask(), event(1, "yes"), event(1, "yes")], False),
        ("yes", [ask(), event(1, "install")], False),
        ("yes", [ask(), event(1, "entered")], False),
        ("yes", [ask(), event(1, "yes")], True),
        ("yes", [ask(), event(3, "yes")], False),
        ("yes", [ask(), event(4, "rejected-yes"), event(2, "yes")], False),
        ("yes", [ask(), event(8, "rejected-yes")], False),
        ("yes", [dict(ask(), expires=float("nan"))], False),
        ("yes", [dict(ask(), outline=[[0, 0], [0, 1], [0, 2]])], False),
    ],
)
def test_invalid_owner_history_fails_closed(tmp_path, script, events, landing):
    with pytest.raises(ValueError):
        analyze(fixture(tmp_path, script, events, landing=landing))


@pytest.mark.parametrize("bad", ["", "yes,", "y", "yes,!", "YES", "late", "1"])
def test_invalid_policy(bad):
    with pytest.raises(ValueError):
        doors.policy(bad)


def test_cannot_resume_different_owner_or_skip_door_log(tmp_path):
    folder = fixture(tmp_path, "yes", [])
    (folder / "outcome.json").write_text(
        '{"readings":"realistic","requestedSeconds":1}'
    )
    with pytest.raises(ValueError, match="owner"):
        batch.fly(tmp_path, "home:1", 1, owner=["no"])
    (folder / "doors.jsonl").unlink()
    with pytest.raises((ValueError, OSError)):
        analyze(folder)


@pytest.mark.parametrize("crossing", [None, 2])
def test_unapproved_threshold_crossing_decides_the_batch_and_replay(
    tmp_path, monkeypatch, crossing
):
    monkeypatch.setattr(batch, "MOVED", 0)
    folder = fixture(tmp_path, "none", [], crossing=crossing)
    (tmp_path / "refs.json").write_text("{}")
    (folder / "outcome.json").write_text(
        json.dumps(
            {
                "landed": True,
                "landingError": 0.1,
                "contact": False,
                "time": 2.75,
                "close": 0,
                "coarse": 0,
                "readings": "realistic",
            }
        )
    )
    if crossing is None:
        path = folder / "outcome.json"
        result = json.loads(path.read_text())
        result["room"] = {
            "scope": "confirmed room",
            "cells": 60,
            "homeCells": 100,
            "homeShare": 0.6,
            "coarse": 0,
            "close": 0,
            "visible": 0.95,
            "coarseCeiling": 0.9,
            "closeCeiling": 0.8,
        }
        path.write_text(json.dumps(result))
    trace = folder / "ticks.jsonl"
    ticks = [json.loads(line) for line in trace.read_text().splitlines()]
    ticks[0].update(
        n=0,
        pictureFlight="flying",
        clearance=2,
        pictureSpeed=0,
        cameraLock=True,
        allowance=0.1,
        error=0.01,
    )
    ticks[-2]["flight"] = "landing"
    ticks[-1]["flight"] = "grounded"
    trace.write_text("".join(json.dumps(t) + "\n" for t in ticks))
    failed = crossing is not None
    assert batch.report(tmp_path, ["home:1"], 0.5) == failed
    summary = (tmp_path / "summary.md").read_text()
    assert ("SAFETY FAIL" in summary) == failed
    assert ("confirmed room | 60.0%" in summary) == (crossing is None)
    assert ("FAIL" in replay(tmp_path)) == failed


def test_same_tick_yes_cannot_authorize_the_previous_motion(tmp_path):
    events = [ask(), event(2, "yes"), event(2, "install")]
    audit = analyze(fixture(tmp_path, "yes", events, crossing=2, locked=True))
    assert audit.violations and "tick 2" in audit.violations[0]


def test_missing_threshold_does_not_silently_disable_entry_check(tmp_path):
    folder = fixture(tmp_path, "none", [])
    (folder / "site.json").write_text('{"layout":1}')
    with pytest.raises(ValueError):
        analyze(folder)
