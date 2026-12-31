"""Guard the routing in addition to Swift value, clock and decoder tests."""

import json
from pathlib import Path

import pytest
from batch import fly

ROOT = Path(__file__).resolve().parents[3]
IOS = ROOT / "apps/ios"
SIM = IOS / "Modules/DroneKit/Sources/Simulated"
DRONE = ROOT / "tools/drone"
SORTIE = DRONE / "e2e/Sources/Sortie"


def test_scripted_paths_share_the_aircraft_receiver():
    for target in ["Paths", "Survey", "PadStudy", "MetrePath"]:
        assert "ScriptClock" in (SORTIE / f"{target}.swift").read_text()
    assert "receiver.enqueue(sample)" in (SORTIE / "Paths.swift").read_text()
    assert "readings.receive(at: now)" in (SIM / "SimulatedDrone.swift").read_text()
    assert "readings.receive" in (IOS / "App/Drone/Walkthrough.swift").read_text()
    for target in [
        "Clearance",
        "Flights",
        "Outdoor",
        "SpinComparison",
        "Route",
        "Replay",
        "Floor",
    ]:
        assert (
            "readings.sample"
            in (
                IOS / f"Modules/DroneTrack/Tests/DroneTrackTests/{target}.swift"
            ).read_text()
        )
    assert (
        "ScriptClock"
        in (IOS / "Modules/DroneTrack/Benchmarks/Passages.swift").read_text()
    )
    scorer = (DRONE / "sim/Sources/ScanSim/Tracking.swift").read_text()
    assert "velocity: state.measuredVelocity" in scorer
    assert "velocity: v.velocity, error:" not in scorer


def test_peers_do_not_reconstruct_motion_from_truth():
    for name in ("fake_neo2/aircraft.py", "e2e/peer.py"):
        source = (DRONE / name).read_text()
        for channel in ["motion", "power", "gimbal"]:
            assert f'packet["{channel}"]' in source
        assert "motion = bytearray" not in source
    assert "packet: air.controllerPacket" in (SORTIE / "World.swift").read_text()


def test_unmarked_and_perfect_runs_never_count_as_realistic(tmp_path):
    out = tmp_path / "survey-1"
    out.mkdir()
    for record in [{}, {"readings": "perfect-readings"}]:
        (out / "outcome.json").write_text(json.dumps({"seconds": 10, **record}))
        with pytest.raises(ValueError, match="readings"):
            fly(tmp_path, "survey:1", 10)
