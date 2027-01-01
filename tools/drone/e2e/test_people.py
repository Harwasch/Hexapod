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
        json.dumps(dict(requestedSeconds=12, readings="realistic"))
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
