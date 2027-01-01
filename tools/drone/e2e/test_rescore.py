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
