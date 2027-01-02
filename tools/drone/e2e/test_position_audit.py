import math
import subprocess

import pytest

import compare
import position_audit as audit
import position_probe


def test_probes_require_known_early_returns(tmp_path):
    for dest, path in [("CTracking", "DroneTrack/Sources/CTracking"),
                       ("DroneSimulated", "DroneKit/Sources/Simulated"), ("Compare", "")]:
        base = tmp_path / dest
        base.mkdir()
        if not path:
            (base / "Entry.swift").write_text((compare.HERE / "benchmark/Entry.swift").read_text())
            continue
        tracker = dest == "CTracking"
        ref = audit.REFS["C" if tracker else "S"]
        for name in (["Tracking.cpp", "Survey.hpp", "Pad.hpp"] if tracker else ["Render.swift"]):
            (base / name).write_bytes(subprocess.check_output(
                ["git", "show", f"{ref}:apps/ios/Modules/{path}/{name}"]))
    position_probe.install(tmp_path)
    assert "LossFlight" not in (tmp_path / "Compare/Entry.swift").read_text()
    assert (tmp_path / "CTracking/Tracking.cpp").read_text().count("@exit ") == 7
    with pytest.raises(ValueError):
        position_probe.counters("")


def test_refusal_accounting_and_bound():
    frames = [dict(submitted=False), dict(n=1, submitted=True, stamp=1, start="Ready", lock=False),
              dict(n=2, submitted=True, stamp=2, start="Ready", lock=True, error=.051, bound=.05)]
    audit.reasons(frames, ["@exit 1 no-supported-fit", "@exit 2 candidate"])
    assert audit.stats(frames[1:]) == dict(n=2, locks=1, past=1, reasons={"no-supported-fit": 1})
    with pytest.raises(ValueError):
        audit.reasons(frames, ["@exit 2 candidate"])
    assert audit.variation({"a": 1}, {"a": 3, "b": 1}) == .25
    assert audit.variation({}, {"a": 2}) is None


def test_motion_preserves_takeoff_and_retimes_samples():
    rows = []
    for i in range(50):
        pose = dict(position=[i, 0, 0], rotation=[0, 0, 0, 1])
        packet = dict(receivedAt=i/10 + .05, velocity=[1, 0, 0], attitude=[0, 0, 0])
        rows.append(dict(n=i, time=i/10, body=pose, camera=pose, telemetry=packet, rawTelemetry=packet))
    fast = list(audit.motion(rows, {"speed"}))
    assert fast[:41] == rows[:41]
    assert fast[41]["body"] == rows[43]["body"]
    assert fast[41]["telemetry"]["velocity"] == [3, 0, 0]
    for name in ("shake", "turn"):
        moved = list(audit.motion(rows, {name}))
        assert moved[:41] == rows[:41]
        assert moved[41]["body"]["position"] == rows[41]["body"]["position"]
        assert moved[41]["body"]["rotation"] != rows[41]["body"]["rotation"]
        assert math.isclose(math.hypot(*moved[41]["body"]["rotation"]), 1)


def test_report_keeps_denominators_and_discloses_stops(tmp_path, monkeypatch, capsys):
    import json
    from collections import Counter

    monkeypatch.setattr(audit, "public", lambda _: (Counter({"fit": 1, "scan-refused": 1}), 3))
    case = tmp_path / "home-base"
    case.mkdir()
    (case / "exit").write_text("0")
    rows = [dict(lock=True, error=.015, bound=.03, overlap=.2),
            dict(lock=False, reason="fit", overlap=.25),
            dict(lock=True, error=.05, bound=.04, overlap=.19)]
    (case / "frames.jsonl").write_text("\n".join(map(json.dumps, rows)))
    (case / "result.json").write_text(json.dumps(dict(all=audit.stats(rows), covered=audit.stats(rows[:2]))))
    audit.report(tmp_path, None)
    text = (tmp_path / "position.md").read_text()
    assert audit.WARNING in capsys.readouterr().out and audit.WARNING in text
    assert "2/3 | 1/2 | 1 | 1.50 | 0.500 / 0.000" in text
    (case / "exit").write_text("124")
    audit.report(tmp_path, None)
    assert "home-base | NO RESULT" in capsys.readouterr().out
