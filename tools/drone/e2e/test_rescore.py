import json
import math

import pytest
import rescore


def test_replay_uses_the_optical_frame_and_4hz_clock(tmp_path):
    ticks = tmp_path / "ticks.jsonl"
    rows = []
    for i in range(12):
        rows.append(
            {
                "i": i,
                "truth": [0, 0.06 if i == 0 else 1.25, 0],
                "flight": "flying" if i else "grounded",
                "time": 0.25 + i * 0.05,
                "action": "none",
                "sticks": {"turn": 1},
                "cameraPitch": -1,
                "pitch": 0,
            }
        )
    rows[3].update(n=0, exposureRotation=rescore.pose([], 0, -1)["rotation"])

    def save():
        ticks.write_text("".join(json.dumps(t) + "\n" for t in rows))

    outcome = {"time": 0.8, "requestedSeconds": 1}
    save()
    a, b = rescore.cameras(tmp_path, outcome)
    assert a["rotation"][0] < -0.4 and b["rotation"][1] < a["rotation"][1] < 0
    rows[3]["exposureRotation"] = rescore.pose([], math.pi, 0)["rotation"]
    save()
    with pytest.raises(ValueError, match="rotation mismatch"):
        rescore.cameras(tmp_path, outcome)
    del rows[3]["exposureRotation"]
    save()
    with pytest.raises(ValueError, match="verify"):
        rescore.cameras(tmp_path, outcome)
    del rows[5]["cameraPitch"]
    save()
    with pytest.raises(KeyError, match="cameraPitch"):
        rescore.cameras(tmp_path, outcome)


def test_never_accept_a_different_legacy_score():
    published = {"coarse": 0.5, "close": 0.25, "surface": 0.3}
    result = {k: {"legacy": v} for k, v in published.items()}
    actual = {"version": "reachable-v1", "room": result, "home": result}
    outcome = {**published, "room": published}
    rescore.verify(outcome, actual)
    with pytest.raises(ValueError, match="Legacy home surface"):
        rescore.verify(outcome | {"surface": 0.4}, actual)


def test_saved_poses_require_the_complete_count_and_valid_rotations(tmp_path):
    path = tmp_path / "score-poses.json"
    outcome = {"reachable": {"cameras": 1}}
    path.write_text("[]")
    with pytest.raises(ValueError, match="Incomplete"):
        rescore.cameras(tmp_path, outcome)
    path.write_text(json.dumps([{"position": [0, 0, 0], "rotation": [0] * 4}]))
    with pytest.raises(ValueError, match="Invalid"):
        rescore.cameras(tmp_path, outcome)
    pose = rescore.pose([0, 1.2, 0], 0, 0)
    path.write_text(json.dumps([pose]))
    assert rescore.cameras(tmp_path, outcome) == [pose]


def test_missing_folder_evidence_is_listed_without_publishing_a_score(
    tmp_path, monkeypatch
):
    import sys

    folder = tmp_path / "home-1"
    folder.mkdir()
    monkeypatch.setattr(sys, "argv", ["rescore", str(tmp_path), "--expect", "1"])
    monkeypatch.setattr(rescore, "build", lambda _: None)
    with pytest.raises(SystemExit) as result:
        rescore.main()
    assert result.value.code
    message = (tmp_path / "reachable-v1.md").read_text()
    assert "Unscored home-1" in message and "outcome.json" in message
    assert not (folder / "reachable-v1.json").exists()


def test_pre_room_replay_needs_known_cadence_and_a_matching_harness(monkeypatch):
    from types import SimpleNamespace

    def fake_command(cmd, **kwargs):
        return SimpleNamespace(returncode=0, stdout="RoomCoverage")

    monkeypatch.setattr(rescore.subprocess, "run", fake_command)
    with pytest.raises(ValueError, match="Missing room"):
        rescore.check_pre_room_revision("a" * 40)


def test_replay_rejects_crashes_even_with_an_outcome(tmp_path):
    (tmp_path / "outcome.json").write_text("{}")
    (tmp_path / "exit").write_text("-6\n")
    with pytest.raises(ValueError, match="INVALID"):
        rescore.payload(tmp_path)


def test_motion_uses_previous_tick_and_requires_the_actual_rate(tmp_path):
    rows = [
        {
            "i": i,
            "time": 0.25 + 0.05 * i,
            "flight": "flying" if i == 5 else "grounded",
            "action": "none",
            "sticks": {"turn": 0},
            "cameraPitch": 0.004 if i == 5 else 0,
            "trueYaw": math.pi - 0.003 if i == 5 else -math.pi,
            "truth": [0, 0.06, 0],
            "rate": [0.2, 0, 0],
        }
        for i in range(6)
    ]
    path = tmp_path / "ticks.jsonl"
    path.write_text("".join(json.dumps(t) + "\n" for t in rows))
    outcome = {"requestedSeconds": 1, "time": 0.5}
    frames = rescore.cameras(tmp_path, outcome)
    (motion,) = rescore.scored_motion(tmp_path, outcome, frames)
    assert motion["angular"] == pytest.approx(0.1)
    assert motion["velocity"] == [0.2, 0, 0]
    del rows[-1]["rate"]
    path.write_text("".join(json.dumps(t) + "\n" for t in rows))
    with pytest.raises(ValueError, match="Missing motion"):
        rescore.scored_motion(tmp_path, outcome, frames)
    (tmp_path / "score-motion.json").write_text("[]")
    with pytest.raises(ValueError, match="invalid exposure"):
        rescore.scored_motion(tmp_path, outcome, frames)


def test_blur_reports_actual_pair_shares_in_room_first_order():
    count = {"pairs": 4, "dim": 1, "room": 2, "daylight": 3}
    scope = {key: count for key in ("surface", "coarse", "close")}
    home = {key: {"pairs": 0} for key in scope}
    row = rescore.blur_table([("test", {"home": home, "room": scope})])[-2]
    assert row.startswith("| test | 25.00% / 50.00% / 75.00% | — |")


def test_replay_stages_home_plans_even_after_source_cleanup(tmp_path, monkeypatch):
    monkeypatch.chdir(rescore.HERE.parents[2])
    monkeypatch.setattr(rescore.subprocess, "run", intercept_build(rescore.subprocess.run))
    rescore.build(tmp_path)
    assert (tmp_path / "Sources/DroneSimulated/HomePlans.swift").read_bytes() == (
        rescore.HERE / "benchmark/HomePlans.swift"
    ).read_bytes()


def intercept_build(run):
    def intercept(command, **kwargs):
        if command[0] != "swift":
            return run(command, **kwargs)

    return intercept


def test_room_planner_only_moves_legacy_surface_comparison(tmp_path):
    published = {"coarse": 0.5, "close": 0.25, "surface": 0.3}
    room = {"scope": "confirmed room", "coarse": 0.9, "close": 0.7}
    outcome = {**published, "room": room}
    actual = {
        "version": "reachable-v1",
        "home": {k: {"legacy": v} for k, v in (published | {"surface": 0.2}).items()},
        "room": {k: {"legacy": v} for k, v in (published | room).items()},
    }
    assert not rescore.planner(tmp_path, room, {})
    (tmp_path / "worker.log").write_text("ROOM_SCORE 65 0.0 0.0\n")
    assert rescore.planner(tmp_path, room, {})
    (tmp_path / "worker.log").unlink()
    assert rescore.planner(tmp_path, room, {"D": "depth"})
    assert not rescore.planner(tmp_path, {"scope": "start room in confirmed home"}, {"D": "depth"})
    with pytest.raises(ValueError, match="Legacy home surface"):
        rescore.verify(outcome, actual)
    rescore.verify(outcome, actual, legacy_room=True)
    for metric in published:
        with pytest.raises(ValueError, match="Legacy"):
            rescore.verify(outcome | {metric: 0.4}, actual, legacy_room=True)


def test_clipped_tables_identify_unscored_home():
    room = {metric: {"legacy": 0.25, "score": 0.5, "pairs": 0}
            for metric in ("surface", "coarse", "close")}
    for render in (rescore.table, rescore.blur_table):
        row = render([("planner", {"room": room})])[-2]
        assert row.count("room only") == 3


def test_verified_original_footprint_still_checks_the_clipped_surface():
    data = {"version": rescore.VERSION, "room": {"surface": {"legacy": 0.4}}}
    rescore.verify({"surface": 0.4}, data, True, verified_footprint=True)
    with pytest.raises(ValueError, match="Legacy room surface"):
        rescore.verify({"surface": 0.5}, data, True, verified_footprint=True)
