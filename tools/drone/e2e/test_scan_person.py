import json
import subprocess

import batch
import pytest


def test_scan_script_and_resume(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setenv("SORTIE_SCAN_PERSON", "follow")

    def launch(command, **kwargs):
        seen.append(kwargs["env"].get("SORTIE_SCAN_PERSON"))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(batch.subprocess, "run", launch)
    batch.fly(tmp_path, "home:1", 11)
    folder = batch.fly(tmp_path, "factory:1", 11, scan_person="ignore")
    (folder / "outcome.json").write_text(
        '{"requestedSeconds":11,"readings":"realistic"}'
    )
    batch.fly(tmp_path, "factory:1", 11, scan_person="ignore")
    with pytest.raises(ValueError, match="different scan"):
        batch.fly(tmp_path, "factory:1", 11, scan_person="follow")
    with pytest.raises(ValueError, match="guarded"):
        batch.fly(tmp_path, "survey:1", 11, scan_person="follow")
    batch.fly(tmp_path, "ranch:1", 11, scan_person="follow")
    assert seen == [None, "ignore", "follow"]


def test_guarded_cli_follows_by_default(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(batch, "compile_pilot", lambda *args: None)
    monkeypatch.setattr(batch, "report", lambda *args: False)

    def fly(*args, **kw):
        seen.append(kw["scan_person"])

    monkeypatch.setattr(batch, "fly", fly)
    for args in [["factory:1"], ["home:1", "--scan-person", "ignore"], ["survey:1"]]:
        monkeypatch.setattr(batch.sys, "argv", ["batch.py", str(tmp_path), *args])
        with pytest.raises(SystemExit) as done:
            batch.main()
        assert done.value.code == 0
    assert seen == ["follow", "ignore", None]


def test_unready_phone_cannot_authorize_launch(tmp_path):
    (tmp_path / "scan-person.json").write_text('"ignore"')
    event = {
        "check": "Face nearby texture",
        "prompt": "Step left",
        "frames": 0,
        "finished": 23,
    }
    record = {"policy": "ignore", "ready": False, "events": [event]}
    file = tmp_path / "scan.json"
    file.write_text(json.dumps(record))
    assert "Step left | 0 | 23.00 | Step left | —" in batch.scan_row(tmp_path, {})
    with pytest.raises(ValueError, match="launch"):
        batch.scan_row(tmp_path, {"launch": 1.5})
    for bad in [{"frames": 2}, {"finished": 60.01}, {"check": "Ready"}]:
        file.write_text(json.dumps(dict(record, events=[event | bad])))
        with pytest.raises(ValueError, match="scan"):
            batch.scan_row(tmp_path, {})


def test_move_is_opt_in_and_requires_a_recorded_request(tmp_path, monkeypatch):
    seen = []

    def launch(command, **kwargs):
        seen.append(kwargs["env"]["SORTIE_SCAN_PERSON"])
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(batch.subprocess, "run", launch)
    folder = batch.fly(tmp_path, "factory:14", 11, scan_person="move")
    assert seen == ["move"]
    move = {
        "action": "Move pad",
        "prompt": "Move pad",
        "frames": 32,
        "check": "Face nearby texture",
        "finished": 57,
        "padFrom": [2, 0.06, -5],
        "padTo": [2, 0.06, -3.5],
    }
    ready = {
        "check": "Ready",
        "prompt": "Ready",
        "action": "ready",
        "frames": 0,
        "finished": 57,
    }
    file = folder / "scan.json"
    record = {"policy": "move", "events": [move, ready], "ready": True}
    file.write_text(json.dumps(record))
    ticks = folder / "ticks.jsonl"
    ticks.write_text(json.dumps({"truth": move["padFrom"]}))
    with pytest.raises(ValueError, match="start"):
        batch.scan_row(folder, {})
    ticks.write_text(json.dumps({"truth": move["padTo"]}))
    moves = []
    assert "move" in batch.scan_row(folder, {"launch": 1.25}, moves)
    file.write_text(json.dumps(dict(record, events=[ready])))
    batch.scan_row(folder, {}, moves)
    assert batch.move_summary(moves) == (
        "Pad policy move · 2 records · asked 1 · moved 1 · ready 2 · took off 1/2 · took off after moving 1"
    )
    for bad in [{"padTo": move["padFrom"]}, {"prompt": "Step right"}, {"frames": 0}]:
        file.write_text(json.dumps(dict(record, events=[move | bad, ready])))
        with pytest.raises(ValueError, match="pad"):
            batch.scan_row(folder, {})
