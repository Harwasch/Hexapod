import json

import pytest
from batch import score
from precision import precision, recovery


def row(i, bound=0.10):
    return {
        "n": i,
        "cruise": True,
        "clearance": 5,
        "camera": True,
        "moving": True,
        "lock": True,
        "bound": bound,
        "error": 0.04,
        "distance": i / 10,
    }


def test_large_bounds_are_not_useful_even_without_a_single_miss():
    rows = [row(i, 25) for i in range(200)]
    result = precision(rows)
    assert result["availability"] == 1 and result["useful"] == 0
    assert result["values"][1] == "25.000 / 25.000"
    assert result["values"][-1] == "0/200 (0.0%)"
    assert precision([row(0, 1)])["useful"] == 0
    assert precision([row(0, 0.30)], home=True)["useful"] == 0
    with pytest.raises(ValueError):
        precision([row(0, float("nan"))])


def test_ground_recovery_requires_supported_return():
    rows = [row(i) for i in range(201)]
    rows[-2]["bound"] = 2
    precision(rows)
    data = [{"ground": [0, 0, 0], "delivered": True, "anchored": False} for _ in rows]
    assert not recovery(data, rows)[1]
    data[-1]["anchored"] = True
    assert recovery(data, rows) == ("1 / 1 / 1", True)
    data[-1]["ground"] = [3, 0, 0]
    assert not recovery(data, rows)[1]


def test_active_explorer_can_stall_and_dropped_frames_count(tmp_path):
    (tmp_path / "outcome.json").write_text("{}")
    with (tmp_path / "ticks.jsonl").open("w") as f:
        for i in range(200):
            frame = {
                "i": i,
                "flight": "flying",
                "phase": "explore",
                "truth": [0, 1, -i / 20],
                "coarse": 0.0,
                "close": 0,
                "surface": 0.01,
                "completedViews": 2,
            }
            if i % 2 == 0:
                frame.update(
                    n=i // 2,
                    pictureFlight="flying",
                    clearance=1,
                    pictureSpeed=1,
                    cameraLock=True,
                )
                if i >= 6:
                    frame.update(allowance=0.1, error=0.03)
            print(json.dumps(frame), file=f)
    measured = score(tmp_path)
    assert measured["no_gain"] == 0.5 and measured["idle"] == 0
    assert measured["views"] == 12 and measured["values"][3] == "0.3"
    assert len((tmp_path / "coverage.jsonl").read_text().splitlines()) == 1


def test_recovery_before_loss_does_not_cover_a_later_inflated_bound():
    rows = [row(i) for i in range(202)]
    rows[199]["bound"] = 0.2
    rows[201]["bound"] = 25
    precision(rows)
    data = [{"ground": [0, 0, 0], "delivered": True, "anchored": True} for _ in rows]
    assert not recovery(data, rows)[1]


def test_turn_gains_credit_preceding_phase_and_first_veto_only():
    from activity import Activity, tables

    a = Activity()
    t = {
        "flight": "flying",
        "phase": "turn",
        "lock": True,
        "n": 1,
        "coarse": 0.1,
        "visited": 0,
        "waiting": False,
        "reason": "blocked",
        "causes": ["wall", "ceiling"],
        "request": "turn",
    }
    a.observe(t)
    a.observe(
        dict(t, phase="hover", reason="explorer", coarse=0.13, visited=1, waiting=True)
    )
    a.observe(dict(t, phase="explore", coarse=0.15, reason="explorer", visited=1))
    assert a.gain == pytest.approx(0.03)
    assert (a.changes, a.pictures, a.turns, a.views, a.sweeps) == (1, 1, 1, 1, 1)
    assert a.settling == 0.05
    assert a.blocked == {("wall", "turn"): 1}
    assert "| home-2 | wall | turn | 0.05 |" in tables({"home-2": a})


def test_paired_requires_eight_matched_realistic_complete_flights(tmp_path):
    from paired import compare, load

    refs = dict.fromkeys("ACSGF", "70fe4e803")
    (tmp_path / "refs.json").write_text(json.dumps(refs))
    result = {
        "truncated": False,
        "tracker": "DroneTracker",
        "readings": "realistic",
        "requestedSeconds": 750,
        "time": 0.25,
        "delivery": "phone",
        "coarse": 0.1,
        "landed": True,
        "landingError": 0.1,
        "contact": False,
    }
    for seed in range(1, 9):
        folder = tmp_path / f"home-{seed}"
        folder.mkdir()
        (folder / "outcome.json").write_text(json.dumps(dict(result, seed=seed)))
        (folder / "ticks.jsonl").write_text(
            json.dumps(
                {
                    "i": 0,
                    "time": 0.25,
                    "request": "move",
                    "error": 0.1,
                    "allowance": 0.12,
                }
            )
        )
    _, control = load(tmp_path)
    (folder / "ticks.jsonl").write_text(
        json.dumps(
            {"i": 0, "time": 0.25, "request": "move", "error": 0.13, "allowance": 0.12}
        )
    )
    _, trial = load(tmp_path)
    metrics, changes, failures = compare(control, trial)
    assert changes == [0] * 8 and metrics == [10] * 4 and failures == [8]
    for changes in [
        {"seed": 2},
        {"truncated": True},
        {"readings": "perfect-readings"},
    ]:
        (folder / "outcome.json").write_text(
            json.dumps({**result, "seed": 8, **changes})
        )
        with pytest.raises(ValueError, match="partial"):
            load(tmp_path)


def test_overview_counts_each_flying_refusal_once_across_wishes():
    from activity import Activity, overview
    from ends import Ending

    a = Activity()
    for i, phase in enumerate(["hover", "turn", "explore", "land"]):
        a.observe(
            {
                "flight": "landing" if phase == "land" else "flying",
                "phase": phase,
                "reason": "blocked",
                "causes": ["shaft", "second"] if i < 2 else [],
                "request": phase,
                "coarse": 0,
                "completedViews": 1,
            }
        )
    line = next(
        row
        for row in overview({"a": a}, {"a": Ending(status="landed")})
        if row.startswith("| a |")
    )
    assert (
        "| shaft 0.10 · unclassified 0.05 | hover 0.05 · turn 0.05 · explore 0.05 | 400.00 | landed |"
        in line
    )
