import json
from types import SimpleNamespace

import batch
import pytest
from ends import Ending


@pytest.mark.parametrize(
    "bad",
    [
        "yes",
        "yes:",
        "yes:NaN",
        "yes:inf",
        "yes:-1",
        "yes:1e999",
        "yes:" + "9" * 400,
        "no:1",
        "",
    ],
)
def test_invalid_answer_never_starts_a_flight(bad):
    with pytest.raises(ValueError):
        batch.landing_policy(bad)


def test_default_is_inert_and_resume_cannot_change_the_tap(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setenv("SORTIE_LAND_PERSON", "yes:0")

    def launch(cmd, **args):
        seen.append(args["env"].get("SORTIE_LAND_PERSON"))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(batch.subprocess, "run", launch)
    baseline = batch.fly(tmp_path, "home:1", 25)
    assert not (baseline / "land-person.json").exists()
    assert batch.landing_row(baseline, Ending()) is None
    for policy in ["no", "none", "yes:4.5"]:
        folder = batch.fly(tmp_path, "home:1", 25, land_person=policy)
        assert json.loads((folder / "land-person.json").read_text()) == policy
    assert seen == [None, "no", "none", "yes:4.5"]
    (folder / "outcome.json").write_text("{}")
    with pytest.raises(ValueError, match="different landing"):
        batch.fly(tmp_path, "home:1", 25, land_person="none")
    with pytest.raises(ValueError, match="guarded"):
        batch.fly(tmp_path, "survey:1", 25, land_person="yes:4")


def event(kind, time, x=0, **extra):
    return dict(
        kind=kind, time=time, place=[x, 0 if kind == "touchdown" else 1, 0], **extra
    )


def report(folder, policy, events, end):
    (folder / "land-person.json").write_text(json.dumps(policy))
    (folder / "landing.json").write_text(json.dumps(events))
    return batch.landing_row(folder, end)


def test_delayed_yes_is_person_evidence_not_camera_proof(tmp_path):
    end = Ending(last=9, descent=6, status="landed")
    end.describe(
        {
            "action": "land",
            "help": "landingSiteUnverified",
            "descent": {"latch": "operatorLand", "evidence": "person"},
        }
    )
    assert end.proof == "person"
    events = [event("ask", 2), event("yes", 6, 0.1, clear=True), event("touchdown", 9)]
    row = report(tmp_path, "yes:4", events, end)
    assert "yes 6.00 s (0.10, 1.00, 0.00)" in row and "9.00 s" in row
    for invalid in [
        [events[0], event("yes", 5.95, clear=True), events[2]],
        [events[0], event("yes", 6, 0.31, clear=True), events[2]],
        [events[0], event("yes", 6, clear=False), events[2]],
        [events[0], event("withdraw", 4), *events[1:]],
        [*events[:2], events[1], events[2]],
        events[:-1],
    ]:
        with pytest.raises(ValueError):
            report(tmp_path, "yes:4", invalid, end)
    with pytest.raises(ValueError):
        report(tmp_path, "none", events, end)
    with pytest.raises(ValueError):
        report(tmp_path, "yes:4", events, Ending(last=9, status="landed"))


def test_no_answer_is_independent_of_the_reserve(tmp_path):
    end = Ending(last=440, status="truncated")
    events = [event("ask", 1)]
    assert "| none | 1 |" in report(tmp_path, "none", events, end)
    end.status = "landed"
    end.proof = "forced · no LandingView"
    events.append(event("touchdown", 440))
    assert "440.00 s" in report(tmp_path, "none", events, end)
    events.insert(1, event("no", 5, clear=False))
    assert "no 5.00 s" in report(tmp_path, "yes:4", events, end)


def test_landing_fixture_stages_real_pilot_and_the_person(tmp_path):
    import compare
    import landing_prefix

    root = landing_prefix.stage(tmp_path)
    for module, ref in (
        ("DroneKit", "be0738b54"),
        ("DroneTrack", "7b0cdd3d7"),
        ("DroneExplore", "2db0eaff8"),
    ):
        compare.sources(root, module, compare.revision(ref))
    compare.aircraft(root)
    guard = root / "DroneKit/FlightGuard.swift"
    original = guard.read_bytes()
    assert b"command == .landHere" in original
    assert "-DSORTIE_GROUND" in compare.wire(root, compare.revision("829b2b1cb"))
    assert guard.read_bytes() == original
    assert (root / "Compare/LandingPerson.swift").exists()


def test_only_an_unexpired_tap_on_the_current_question_counts(tmp_path):
    end = Ending(last=13, descent=11.5, status="landed", proof="person")
    events = [
        event("ask", 1, id=1),
        event("yes", 11.5, id=1, pressed=11, clear=True),
        event("touchdown", 13),
    ]
    assert "yes 11.50 s" in report(tmp_path, "yes:10", events, end)
    for change in [
        {"id": 2},
        {"pressed": 10.4},
        {"pressed": 11.1},
        {"pressed": float("nan")},
    ]:
        with pytest.raises(ValueError):
            report(tmp_path, "yes:9", [events[0], events[1] | change, events[2]], end)
    renewal = event("renew", 11.05, id=2)
    with pytest.raises(ValueError):
        report(tmp_path, "yes:10", [events[0], renewal, *events[1:]], end)
    new = events[1] | {"id": 2, "pressed": 11.2}
    assert "| 1 |" in report(
        tmp_path, "yes:10", [events[0], renewal, new, events[2]], end
    )


def test_expired_tap_is_not_a_withdrawal_and_silence_can_renew(tmp_path):
    end = Ending(last=12, status="truncated")
    ask = event("ask", 1, id=1)
    expiry = event("expired", 6.05, id=1, pressed=5)
    renewal = event("renew", 11.05, id=2)
    assert "| 1 |" in report(tmp_path, "none", [ask, renewal], end)
    assert "| 1 |" in report(tmp_path, "yes:4", [ask, expiry, renewal], end)
    with pytest.raises(ValueError, match="withdrawal reason"):
        report(tmp_path, "none", [ask, event("withdraw", 2, id=1)], end)


@pytest.mark.parametrize(
    "args, expected",
    [
        (["home:10"], ("829b2b1cb", "yes:4")),
        (["factory:2", "--land-person", "none"], ("829b2b1cb", "none")),
        (["ranch:3", "--ground", "none"], (None, "yes:4")),
        (["home:1", "--ground", "custom", "--land-person", "no"], ("custom", "no")),
        (["survey:1"], (None, None)),
        (["straight:1"], (None, None)),
    ],
)
def test_guarded_landing_defaults_are_independent(
    tmp_path, monkeypatch, args, expected
):
    seen = []

    def compile_pilot(out, refs, image, walls):
        seen.append(refs["ground"])

    def fly(*args, **kwargs):
        seen.append(kwargs["land_person"])

    monkeypatch.setattr(batch, "compile_pilot", compile_pilot)
    monkeypatch.setattr(batch, "fly", fly)
    monkeypatch.setattr(batch, "report", lambda *args: False)
    monkeypatch.setattr(batch.sys, "argv", ["batch.py", str(tmp_path), *args])
    with pytest.raises(SystemExit) as done:
        batch.main()
    assert done.value.code == 0
    assert tuple(seen) == expected
