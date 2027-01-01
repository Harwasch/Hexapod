import json
import math

import pytest
from losses import analyze, replay, tables


def tick(i, *, lock=True, z=0, **kwargs):
    t = 0.25 + i / 20
    return {
        "i": i,
        "time": t,
        "flight": "flying",
        "lock": lock,
        "stamp": t,
        "pitch": -math.pi / 4,
        "truth": [0, 1, z],
        **kwargs,
    }


def home(root, rows):
    path = root / "home-7"
    path.mkdir()
    (path / "outcome.json").write_text(
        json.dumps({"tracker": "DroneTracker", "seed": 7})
    )
    (path / "ticks.jsonl").write_text("".join(json.dumps(t) + "\n" for t in rows))
    return path


def test_relock_and_drift_include_turnaround_and_censored_tail(tmp_path):
    folder = home(
        tmp_path,
        [
            tick(0, flight="grounded"),
            tick(1),
            tick(2, lock=False, z=-2),
            tick(3, lock=False, z=-4),
            tick(4, z=-2.5),
            tick(5, lock=False, z=-4),
            tick(6, flight="grounded", z=-4.5),
        ],
    )
    a = analyze(folder)
    first, second = a.spells
    assert first["duration"] == pytest.approx(0.1)
    assert first["found"] and first["drift"] == 2 and first["pitch"] == -45
    assert first["room"] == "spin room"
    assert not second["found"] and second["room"] == "next room"
    assert second["duration"] == pytest.approx(0.05) and second["drift"] == 0.5
    assert "home-7" in replay(tmp_path)
    assert "next room" in (tmp_path / "losses.md").read_text()


def test_old_hold_not_counted_as_recovery_and_missing_pitch_not_zero(tmp_path):
    folder = home(
        tmp_path,
        [tick(0), tick(1, lock=False, pitch=None), tick(2, stamp=0.25), tick(3)],
    )
    a = analyze(folder)
    assert len(a.spells) == 1 and a.spells[0]["duration"] == pytest.approx(0.1)
    assert a.spells[0]["pitch"] is None


def test_block_counts_are_first_veto_only_sorted_and_show_number(tmp_path):
    folder = home(
        tmp_path,
        [
            tick(
                0,
                reason="blocked",
                causes=["visual direction", "visual brake"],
                visual=[0, 0, 0.04],
                turn=0.5,
                phase="turn",
            ),
            tick(1, reason="blocked", causes=["speed limit"], speedLimit=0),
            tick(2, reason="blocked", causes=["speed limit"], speedLimit=-0.1),
        ],
    )
    a = analyze(folder)
    text = "\n".join(tables({"home-7": a}))
    assert text.index("speed limit | 2") < text.index("visual direction | 1")
    assert "0.040" in text and "0.030" in text and "visual brake" not in text
    assert len((folder / "blocked.jsonl").read_text().splitlines()) == 3


def test_recorded_evidence_keeps_actual_distance_and_limit(tmp_path):
    folder = home(tmp_path, [tick(0, reason="blocked", causes=["FC brake"])])
    (folder / "veto.jsonl").write_text(
        json.dumps(
            {
                "i": 0,
                "cause": "FC brake",
                "value": 0.012,
                "limit": 0.014,
                "unit": "m",
                "measure": "proved / stop",
            }
        )
    )
    a = analyze(folder)
    assert "0.012" in str(tables({"home-7": a}))
    assert "0.014" in str(tables({"home-7": a}))


@pytest.mark.parametrize(
    "row",
    [
        tick(0),
        tick(2),
        tick(1, z=float("nan")),
        tick(1, pitch=float("inf")),
        tick(1, time=-0.2),
        tick(1, lock=1),
    ],
)
def test_reject_hostile_or_missing_ticks(tmp_path, row):
    with pytest.raises(ValueError):
        analyze(home(tmp_path, [tick(0), row]))


def test_fixed_path_counts_lost_exposures(tmp_path):
    folder = home(
        tmp_path,
        [
            {
                "n": i,
                "time": 0.25 + i * 0.1,
                "body": {"position": [i, 0, 0]},
                "telemetry": {"gimbalPitch": -0.5},
                "estimate": None if i == 1 else {"position": [i, 0, 0]},
            }
            for i in range(3)
        ],
    )
    (loss,) = analyze(folder).spells
    assert loss["found"] and loss["duration"] == pytest.approx(0.1)
    assert loss["pitch"] == pytest.approx(math.degrees(-0.5)) and loss["drift"] == 1


@pytest.mark.parametrize(
    "change",
    [
        {"i": 1},
        {"cause": "FC direction"},
        {"value": float("nan")},
        {"value": None},
        {"i": False},
        {"unit": ""},
    ],
)
def test_refuse_orphaned_or_invalid_probe(tmp_path, change):
    folder = home(tmp_path, [tick(0, reason="blocked", causes=["visual brake"])])
    veto = {
        "i": 0,
        "cause": "visual brake",
        "measure": "proved travel",
        "value": 0.0,
        "limit": 0.02,
        "unit": "m",
        **change,
    }
    (folder / "veto.jsonl").write_text(json.dumps(veto))
    with pytest.raises(ValueError):
        analyze(folder)


def test_recorded_layout_supersedes_historical_geometry(tmp_path):
    folder = home(tmp_path, [tick(0, lock=False, z=-2)])
    (folder / "site.json").write_text('{"layout":2,"thresholdZ":-1.9}')
    assert analyze(folder).spells[0]["room"] == "next room"


def test_optical_pitch_is_not_the_delayed_controller_pitch(tmp_path):
    folder = home(tmp_path, [tick(0, lock=False, cameraPitch=-math.pi / 3)])
    loss = analyze(folder).spells[0]
    assert loss["pitch"] == pytest.approx(-60)
    assert loss["reportedPitch"] == -45 and loss["optical"]
    survey = {
        "n": 0,
        "time": 0.25,
        "body": {"position": [0, 1, 0]},
        "camera": {"rotation": [-0.5, 0, 0, math.sqrt(0.75)]},
    }
    (folder / "ticks.jsonl").write_text(json.dumps(survey))
    loss = analyze(folder).spells[0]
    assert loss["pitch"] == pytest.approx(-60)
    assert loss["reportedPitch"] is None and loss["optical"]


def test_landing_withdrawals_are_counted_separately_from_lost_poses(tmp_path):
    path = home(tmp_path, [tick(0), tick(1, lock=False), tick(2)])
    events = []
    for i, reason in enumerate(["move", "gap", "move", "stop"], 1):
        events.extend(
            [{"kind": "ask", "id": i}, {"kind": "withdraw", "id": i, "reason": reason}]
        )
    log = path / "landing.json"
    log.write_text(json.dumps(events))
    data = analyze(path)
    assert len(data.spells) == 1
    assert data.withdrawals == {"move": 2, "gap": 1, "stop": 1}
    report = replay(tmp_path)
    assert "home-7" in report and "move 2" in report and "gap 1" in report
    log.write_text(json.dumps([{"kind": "ask"}, {"kind": "withdraw"}]))
    assert analyze(path).withdrawals == {"unrecorded": 1}


def test_room_scores_and_geometry_are_separate_from_whole_home(tmp_path):
    folder = home(tmp_path, [tick(0)])
    outcome = folder / "outcome.json"
    original = {"tracker": "DroneTracker", "coarse": 0.4, "close": 0.2}
    outcome.write_text(json.dumps(original))
    assert "Room coverage" not in replay(tmp_path)
    room = {
        "scope": "confirmed room",
        "cells": 60,
        "homeCells": 100,
        "homeShare": 0.61,
        "coarse": 0.5,
        "close": 0.25,
        "visible": 0.95,
        "coarseCeiling": 0.90,
        "closeCeiling": 0.75,
    }
    outcome.write_text(json.dumps({**original, "room": room}))
    text = replay(tmp_path)
    assert "Room coverage" in text and "real tracker" in text
    assert (
        "confirmed room | 61.0% | 40.0% | 20.0% | 50.0% | 25.0% | 95.0% | 90.0% | 75.0%"
        in text
    )
    assert json.loads(outcome.read_text())["coarse"] == 0.4
    for change in [
        {"cells": 0},
        {"homeShare": float("nan")},
        {"close": 0.51},
        {"visible": 0.89},
        {"closeCeiling": 1.2},
    ]:
        outcome.write_text(json.dumps({**original, "room": {**room, **change}}))
        with pytest.raises(ValueError):
            analyze(folder)


def test_hover_veto_records_the_cells_without_inferring_an_unseen_probe(tmp_path):
    cause = "hover place not proved free"
    folder = home(tmp_path, [tick(0, reason="blocked", causes=[cause])])
    veto = folder / "veto.jsonl"
    row = {
        "i": 0,
        "cause": cause,
        "measure": "proved travel",
        "unit": "m",
        "value": 0,
        "limit": 0.001,
        "hover": {
            "origin": [0, 1, 0],
            "size": 0.16,
            "cells": {"hit": [[0, 6, 1]], "uncertainty band": [[0, 6, -1]]},
        },
    }
    veto.write_text(json.dumps(row) + "\n")
    text = replay(tmp_path)
    assert cause in text and "hit 1" in text and "uncertainty band 1" in text
    assert (
        json.loads((folder / "blocked.jsonl").read_text())["measurement"]["hover"]
        == row["hover"]
    )
    for change in [{"value": 0.001}, {"hover": {"cells": {"hit": [[0, 0]]}}}]:
        veto.write_text(json.dumps({**row, **change}) + "\n")
        with pytest.raises(ValueError):
            analyze(folder)


def test_every_return_start_uses_the_live_flag_and_last_search(tmp_path):
    counts = {"flyingSpace": 4, "cell.band": 2, "viewValue": 9}
    folder = home(
        tmp_path,
        [
            tick(0, returning=False, candidateCounts={}),
            tick(1, returning=True, returnReason="no progress"),
            tick(2, returning=True, returnReason="no progress", phase="hover"),
            tick(3, returning=False, returnReason="no progress"),
            tick(
                4,
                returning=True,
                returnReason="station search exhausted",
                candidateCounts=counts,
                candidateTime=0.40,
            ),
            tick(
                5,
                returning=True,
                returnReason="station search exhausted",
                candidateCounts=counts,
                candidateTime=0.40,
            ),
            tick(6, returning=False),
            tick(7, returning=True, returnReason="station search exhausted"),
        ],
    )
    text = replay(tmp_path)
    assert "| 1 | 0.30 | no progress | — | — |" in text
    assert (
        "| 4 | 0.45 | station search exhausted | 0.40 | cell.band 2, flyingSpace 4, viewValue 9 |"
        in text
    )
    assert "| 7 | 0.60 | station search exhausted | — | — |" in text
    assert text.count("station search exhausted") == 2
    assert len(analyze(folder).returns) == 3


def test_return_without_an_explorer_reason_stays_unknown(tmp_path):
    home(tmp_path, [tick(0, returning=True), tick(1, returning=True)])
    assert "| 0 | 0.25 | unrecorded | — | — |" in replay(tmp_path)


@pytest.mark.parametrize("bad", [{"wayBack": True}, {"brakingSpace": -1}, []])
def test_invalid_station_totals_on_a_held_tick_are_not_evidence(tmp_path, bad):
    home(tmp_path, [tick(0, returning=False, candidateCounts=bad)])
    with pytest.raises(ValueError, match="candidate"):
        replay(tmp_path)
