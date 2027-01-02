import io
import tarfile

import pytest
from compare import sources, summary


def test_untested_controls_and_early_stop_stay_visible():
    data = [
        {
            "cause": "guard",
            "reason": "stale",
            "direct": {"lock": True},
            "directCause": "usable",
            "fix": {"lock": True, "bound": 0.05, "error": 0.06},
        }
    ]
    outcome = {
        "tracker": "DroneTracker",
        "truncated": True,
        "landed": False,
        "contact": False,
        "coarse": 0,
        "close": 0,
    }
    report = summary(data, outcome)
    assert report["Motion blur"] == "—"
    assert report["Guard · other details"] == "stale 1"
    assert report["Beyond bound"] == "1"
    assert report["End"] == "window ended"
    outcome["tracker"] = "fake"
    with pytest.raises(ValueError):
        summary(data, outcome)


@pytest.mark.parametrize(
    "name",
    ["DroneExplore/../unsafe", "DroneKit/foreign", "/absolute", "DroneExplore/link"],
)
def test_selection_accepts_only_module_sources(tmp_path, monkeypatch, name):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as archive:
        item = tarfile.TarInfo(name)
        if name.endswith("link"):
            item.type = tarfile.SYMTYPE
            item.linkname = "bad"
        archive.addfile(item)
    monkeypatch.setattr("subprocess.check_output", lambda args: data.getvalue())
    with pytest.raises(ValueError, match="Unexpected"):
        sources(tmp_path, "DroneExplore", "a" * 40)
    assert not list(tmp_path.iterdir())


def test_guard_ref_cannot_replace_the_aircraft_or_leave_a_transition(
    tmp_path, monkeypatch
):
    guard = tmp_path / "DroneKit"
    guard.mkdir()
    (guard / "Transition.swift").write_text("new guard")
    world = tmp_path / "DroneSimulated"
    world.mkdir()
    (world / "World.swift").write_text("fixed")

    def archive(args):
        assert args[-2:] == ["old:apps/ios/Modules/DroneKit/Sources", "DroneKit"]
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w") as tar:
            item = tarfile.TarInfo("DroneKit/FlightGuard.swift")
            item.size = 3
            tar.addfile(item, io.BytesIO(b"old"))
        return data.getvalue()

    monkeypatch.setattr("subprocess.check_output", archive)
    sources(tmp_path, "DroneKit", "old")
    assert (guard / "FlightGuard.swift").read_text() == "old"
    assert not (guard / "Transition.swift").exists()
    assert (world / "World.swift").read_text() == "fixed"


def test_selecting_a_matching_simulator_is_independent(tmp_path, monkeypatch):
    def archive(args):
        assert args[-2:] == ["pad:apps/ios/Modules/DroneKit/Sources", "Simulated"]
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w") as tar:
            item = tarfile.TarInfo("Simulated/World.swift")
            item.size = 3
            tar.addfile(item, io.BytesIO(b"old"))
        return data.getvalue()

    monkeypatch.setattr("subprocess.check_output", archive)
    sources(tmp_path, "DroneSimulated", "pad")
    assert (tmp_path / "DroneSimulated/World.swift").read_text() == "old"
    assert not (tmp_path / "DroneKit").exists()


def test_historical_targets_cannot_receive_fabricated_guard_feedback(tmp_path):
    from compare import feedback_flags

    explorer = tmp_path / "DroneExplore"
    guard = tmp_path / "DroneKit"
    explorer.mkdir()
    guard.mkdir()
    (explorer / "Explorer.swift").write_text("public actor DroneExplorer {}")
    (guard / "FlightGuard.swift").write_text("public struct FlightGuardCore {}")
    assert feedback_flags(tmp_path) == ["-Xswiftc", "-DSORTIE_NO_FEEDBACK"]
    (explorer / "Explorer.swift").write_text("public func observeGuard(")
    assert feedback_flags(tmp_path) == ["-Xswiftc", "-DSORTIE_NO_WIND_READING"]
    (guard / "FlightGuard.swift").write_text("public var windAllowance: Double")
    assert not feedback_flags(tmp_path)


def test_joined_aircraft_keeps_physics_and_uses_current_sensors(tmp_path):
    from compare import MODULES, aircraft, revision, simulator_ref

    base = revision("70fe4e803")
    assert simulator_ref(base, revision("b98cff1a4")) == base
    assert simulator_ref(base, base) == base
    sources(tmp_path, "DroneSimulated", base)
    sources(tmp_path, "DroneKit", base)
    guard = tmp_path / "DroneKit"
    sim = tmp_path / "DroneSimulated"
    path = sim / "SimulatedDrone.swift"

    def physics():
        body = path.read_bytes()
        return body[
            body.index(b"  private func integrate(") : body.index(
                b"  private func deliver()"
            )
        ]

    def protected():
        return [
            physics(),
            *(
                p.read_bytes()
                for p in [
                    sim / "World.swift",
                    sim / "Sites.swift",
                    guard / "FlightGuard.swift",
                    guard / "Seams.swift",
                    guard / "Neo2/Observations.swift",
                ]
            ),
        ]

    before = protected()
    old = path.read_bytes()
    aircraft(tmp_path)
    assert protected() == before
    assert b"readings.enqueue(" in path.read_bytes()
    assert b"readings.receive(at: now)" in path.read_bytes()
    for name in ("Spin.swift", "Readings.swift", "Pasture.swift"):
        assert (sim / name).read_bytes() == (
            MODULES / "DroneKit/Sources/Simulated" / name
        ).read_bytes()
    path.write_bytes(old + b"// unexpected")
    with pytest.raises(ValueError, match="Unknown"):
        aircraft(tmp_path)


def test_staging_preserves_unchanged_sensor_files_but_replaces_obsolete_bytes(tmp_path):
    import os

    from compare import sensor_file

    src, dst = tmp_path / "new", tmp_path / "cached"
    src.write_bytes(b"sensor")
    sensor_file(src, dst)
    os.utime(dst, (1000, 1000))
    sensor_file(src, dst)
    assert dst.stat().st_mtime == 1000
    src.write_bytes(b"change")
    sensor_file(src, dst)
    assert dst.read_bytes() == b"change"


def test_turn_limits_join_only_adds_two_tracker_fields(tmp_path):
    import compare

    guard, tracker = map(compare.revision, ("81e0b7f2a", "ea9853aa5"))
    sources(tmp_path, "DroneKit", guard)
    sources(tmp_path, "DroneTrack", tracker)
    before = {f: f.read_bytes() for f in tmp_path.rglob("*") if f.is_file()}
    compare.rotation_fields(tmp_path, tracker)
    seams = tmp_path / "DroneKit/Seams.swift"
    assert seams.read_bytes() == compare.source(tracker, "DroneKit/Sources/DroneKit/Seams.swift")
    assert all(p.read_bytes() == content for p, content in before.items() if p != seams)
    compare.rotation_fields(tmp_path, tracker)
    assert seams.read_bytes().count(b"public var turnLimit") == 2


def test_old_guard_with_same_tracker_changes_only_simulation_seams(tmp_path):
    import compare

    guard, tracker = map(compare.revision, ("1d917cd54", "ea9853aa5"))
    sources(tmp_path, "DroneKit", guard)
    before = {f: f.read_bytes() for f in tmp_path.rglob("*.swift")}
    compare.rotation_fields(tmp_path, tracker)
    seams = tmp_path / "DroneKit/Seams.swift"
    assert seams.read_bytes() == compare.source(tracker, "DroneKit/Sources/DroneKit/Seams.swift")
    assert all(p.read_bytes() == content for p, content in before.items() if p != seams)
