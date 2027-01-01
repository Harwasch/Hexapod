import json
import subprocess

import batch
import pytest


def test_people_off_and_seeded_resume(tmp_path, monkeypatch):
    received = []
    monkeypatch.setenv("SORTIE_PEOPLE", "dog:5")

    def run(command, **kw):
        received.append(kw["env"].get("SORTIE_PEOPLE"))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(batch.subprocess, "run", run)
    control = batch.fly(tmp_path, "home:4", 12)
    assert not list(control.glob("people*"))
    folder = batch.fly(tmp_path, "home:5", 12, people="rise")
    batch.fly(tmp_path, "home:6", 12, people="run:0")
    assert received == [None, "rise:5", "run:0"]
    (folder / "outcome.json").write_text(
        json.dumps({"requestedSeconds": 12, "readings": "realistic"})
    )
    batch.fly(tmp_path, "home:5", 12, people="rise:5")
    assert len(received) == 3
    for other in ("rise:6", "side", None):
        with pytest.raises(ValueError, match="people"):
            batch.fly(tmp_path, "home:5", 12, people=other)


@pytest.mark.parametrize(
    "bad", ["run:-1", "two:", "door", "fly", "rise:18446744073709551616"]
)
def test_bad_people_trial(tmp_path, bad):
    with pytest.raises(ValueError):
        batch.fly(tmp_path, "home:1", 12, people=bad)


def test_people_cli_joins_only_compatible_rooms(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(
        batch, "compile_pilot", lambda out, refs, *_: seen.append(refs["S"])
    )
    monkeypatch.setattr(batch, "fly", lambda *a, **k: None)
    monkeypatch.setattr(batch, "report", lambda *a: False)
    for args, code in [
        (["home:1", "--people", "behind"], 0),
        (["home:1", "--people", "door:2", "--walls", "own"], 0),
        (["home:1", "--people", "two", "--simulator", "ac443f9dc"], 2),
        (["ranch:1", "--people", "run"], 2),
    ]:
        monkeypatch.setattr(batch.sys, "argv", ["batch.py", str(tmp_path), *args])
        with pytest.raises(SystemExit) as done:
            batch.main()
        assert done.value.code == code
    assert seen == [batch.PEOPLE_SIMULATOR] * 2


def test_measurements_keep_missing_detection_and_walker_contact_separate():
    from people import summarize

    hit = {
        "time": 5,
        "gap": 0,
        "personMoving": True,
        "droneMoving": False,
        "closing": 1.2,
        "aboveHead": -0.6,
    }
    view = {"time": 1.2, "gap": 0.19, "pixels": 3}
    subject = {
        "firstVisible": view,
        "freeWhileOccupied": {"0,1,2": 3.2},
        "longestFree": 1.7,
        "secondsWithFreeCells": 3.2,
        "spinVertices": 42,
        "spinSolidAtStart": 7,
        "spinSolidAtEnd": 6,
        "phonePoints": 50,
        "flightPoints": 2,
        "solidAtEnd": 6,
        "vacatedSolidAtEnd": 5,
    }
    data = {
        "scenario": "behind",
        "seed": 5,
        "subjects": [subject],
        "checks": 0,
        "alarms": [],
        "measurements": [{"still": hit, "contacts": [hit]}],
    }
    summary = summarize(data)
    assert summary["walkedIntoStopped"]
    assert summary["contacts"][0]["who"] == "person"
    assert summary["delay"] == "never" and summary["still"] == hit
    assert summary["moving"] is None and summary["freeCells"] == 1
    assert summary["spinVertices"] == 42 and summary["vacatedSolidAtEnd"] == 5
    assert summarize(dict(data, checks=2, alarms=[1.45]))["delay"] == pytest.approx(
        0.25
    )
    assert summarize(dict(data, checks=2, alarms=[0.7]))["delay"] == "never"
    assert (
        summarize(dict(data, subjects=[dict(subject, firstVisible=None)]))["delay"]
        == "never"
    )


def test_empty_is_unmeasured_without_a_detector():
    from people import summarize

    data = {
        "scenario": "empty",
        "seed": 5,
        "subjects": [],
        "checks": 0,
        "alarms": [],
        "measurements": [],
    }
    assert summarize(data)["falseAlarms"] is None
    assert summarize(dict(data, checks=8, alarms=[]))["falseAlarms"] == 0
    assert summarize(dict(data, checks=8, alarms=[1.2, 1.9]))["falseAlarms"] == 2


def test_subjects_do_not_overwrite_each_other_and_table_uses_earliest_hit(tmp_path):
    from people import audit, table

    hit = {
        "time": 5,
        "gap": 0,
        "personMoving": False,
        "droneMoving": True,
        "closing": 0.25,
        "aboveHead": -0.1,
    }
    subject = {
        "firstVisible": {"time": 0.25, "gap": 2, "pixels": 7},
        "freeWhileOccupied": {"1,2,3": 2},
        "longestFree": 2,
        "spinVertices": 7,
        "spinSolidAtStart": 2,
        "spinSolidAtEnd": 1,
        "phonePoints": 7,
        "flightPoints": 0,
        "solidAtEnd": 1,
        "vacatedSolidAtEnd": 0,
    }
    data = {
        "scenario": "two",
        "seed": 0,
        "checks": 0,
        "alarms": [],
        "subjects": [subject, subject],
        "measurements": [
            {"contacts": [hit], "moving": hit},
            {"contacts": [dict(hit, personMoving=True, time=3)]},
        ],
    }
    (tmp_path / "people.json").write_text(json.dumps(data))
    script = tmp_path / "people-script.json"
    script.write_text('"two:0"')
    row = audit(tmp_path)
    assert row["freeCells"] == 1 and row["spinVertices"] == 14
    assert not row["walkedIntoStopped"]
    assert "both at 3.000, drone at 5.000" in list(table({"home-2": row}))[-1]
    assert json.loads((tmp_path / "encounter.json").read_text()) == row
    script.write_text('"two:1"')
    with pytest.raises(ValueError, match="script"):
        audit(tmp_path)
