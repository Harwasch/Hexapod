import json
import subprocess
import sys

import batch
import compare
import phone_build
import pytest

OLD = "70fe4e803"


def shown(ref, path):
    return subprocess.check_output(["git", "show", f"{ref}:{path}"])


def test_each_commit_brings_its_own_module_and_the_app_stays(tmp_path):
    head, old = compare.revision("HEAD"), compare.revision(OLD)
    phone_build.lay_out(tmp_path, {"A": head, "C": old, "G": head, "S": old})
    modules = compare.MODULES
    for ref, name in [
        (head, modules / "DroneKit/Sources/DroneKit/FlightGuard.swift"),
        (old, modules / "DroneTrack/Sources/DroneTrack/Tracker.swift"),
        (head, modules / "DroneExplore/Sources/DroneExplore/Explorer.swift"),
        (old, modules / "DroneKit/Sources/Simulated/World.swift"),
    ]:
        assert (tmp_path / name).read_bytes() == shown(ref, name)
    mission = "apps/ios/App/Drone/Mission.swift"
    assert (tmp_path / mission).read_bytes() == (
        phone_build.ROOT / mission
    ).read_bytes()
    # Shared with the harness by link, which must lead to the copy.
    shared = tmp_path / "tools/drone/e2e/Sources/PhoneFlight/World.swift"
    assert shared.is_symlink() and shared.resolve().is_relative_to(tmp_path.resolve())


@pytest.mark.parametrize(
    "extra, words",
    [
        (["home:1", "--owner", "yes"], "no doors"),
        (["home:1", "--ground", "HEAD"], "no separate ground check"),
        (["ranch:1"], "home and homes only"),
    ],
)
def test_phone_refuses_what_it_cannot_fly(tmp_path, monkeypatch, capsys, extra, words):
    argv = ["batch.py", str(tmp_path / "out"), *extra, "--loop", "phone"]
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit) as stop:
        batch.main()
    assert stop.value.code == 2 and words in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_a_folder_keeps_one_loop(tmp_path, monkeypatch):
    def build(work, refs):
        pilot = work / "PhoneFlight"
        pilot.write_text("phone")
        return pilot

    monkeypatch.setattr(phone_build, "build", build)
    refs = dict.fromkeys("ACGS", "HEAD")
    out = tmp_path / "out"
    batch.compile_pilot(out, refs, None, loop="phone")
    assert (out / "pilot").read_text() == "phone"
    assert json.loads((out / "refs.json").read_text())["loop"] == "phone"
    batch.compile_pilot(out, refs, None, loop="phone")
    with pytest.raises(SystemExit, match="other commits"):
        batch.compile_pilot(out, refs, None)


def test_measured_spin_keeps_legacy_results_separate(tmp_path, monkeypatch):
    def build(work, refs):
        pilot = work / "PhoneFlight"
        pilot.write_text("phone")
        return pilot

    monkeypatch.setattr(phone_build, "build", build)
    refs = dict.fromkeys("ACGS", "HEAD")
    out = tmp_path / "out"
    batch.compile_pilot(out, refs, None, loop="phone", phone_scan="measured")
    assert json.loads((out / "refs.json").read_text())["phone_scan"] == "measured"
    with pytest.raises(SystemExit, match="other commits"):
        batch.compile_pilot(out, refs, None, loop="phone")


def test_survey_has_no_launch_scan(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        sys, "argv", ["batch.py", str(tmp_path), "survey:2", "--phone-scan", "measured"]
    )
    with pytest.raises(SystemExit):
        batch.main()
    assert "needs a guarded flight" in capsys.readouterr().err


@pytest.mark.parametrize("mode", ["measured", "legacy"])
def test_worker_uses_recorded_scan_mode(tmp_path, monkeypatch, mode):
    (tmp_path / "refs.json").write_text(
        json.dumps({"phone_scan": mode} if mode == "measured" else {})
    )
    monkeypatch.setenv("SORTIE_PHONE_SCAN", "unexpected")
    seen = []

    def run(command, *, env, **kwargs):
        seen.append(env["SORTIE_PHONE_SCAN"])
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", run)
    batch.fly(tmp_path, "factory:1", 10, "perfect-readings")
    assert seen == [mode]


def test_scan_response_is_part_of_the_cached_flight(tmp_path):
    out = tmp_path / "factory-1"
    out.mkdir()
    (out / "outcome.json").write_text('{"requestedSeconds":60,"readings":"realistic"}')
    (out / "scan.json").write_text('{"policy":"move"}')
    with pytest.raises(ValueError, match="different scan"):
        batch.fly(tmp_path, "factory:1", 60, scan_person="follow")
    with pytest.raises(ValueError, match="Invalid scan"):
        batch.fly(tmp_path, "survey:1", 60, scan_person="move")
