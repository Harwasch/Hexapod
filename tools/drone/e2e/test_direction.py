import json
import math

import pytest
from direction import cases, resume, slice_run
from direction_report import activity, refusal, rejects, summarize, trace


def tick(i):
    return {
        "i": i,
        "time": 0.25 + i * 0.05,
        "flight": "flying",
        "truth": [0, 1, 0.01 * i],
        "gap": 0.94,
        "rate": [0, 0, 0.2],
        "wish": [0, 0, 0.3],
        "turn": 0,
        "sticks": {"right": 0, "up": 0, "forward": 0, "turn": 0},
        "causes": [],
        "reason": "explorer",
        "action": "none",
        "phase": "hover",
        "confidence": 0.9,
        **dict.fromkeys(
            (
                "landing",
                "crossed",
                "lock",
                "pad",
                "seeking",
                "returning",
                "waiting",
                "expired",
            ),
            False,
        ),
    }


def write(d, rows):
    (d / "ticks.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))


def test_matrix_and_checkpoint_fail_closed(tmp_path):
    flights = cases(tmp_path)
    assert len(set(flights)) == 32
    assert {d.parent.name for d in flights} == set("abcd")
    with pytest.raises(ValueError):
        slice_run(tmp_path, 226)
    with pytest.raises(RuntimeError):
        resume(tmp_path)
    folder = flights[0]
    folder.mkdir(parents=True)
    (folder / "core").write_text("0")
    with pytest.raises(RuntimeError):
        slice_run(tmp_path, 1)


@pytest.mark.parametrize(
    "bad", ["nan", "delay", "reorder", "duplicate", "drain", "skipped", "missing"]
)
def test_broken_clock_cannot_be_scored(tmp_path, bad):
    rows = [tick(i) for i in range(7)]
    for n in [0, 1]:
        rows[3 + 2 * n].update(n=n, telemetryLag=0.05, pictureLag=0.15)
    if bad == "nan":
        rows[2]["gap"] = math.nan
    if bad == "delay":
        rows[5]["pictureLag"] = 0.151
    if bad == "reorder":
        rows.reverse()
    if bad == "duplicate":
        rows[5]["n"] = 0
    if bad == "drain":
        rows[5]["telemetryLag"] = 0.1
    if bad == "skipped":
        rows.pop(3)
    if bad == "missing":
        rows = []
    write(tmp_path, rows)
    with pytest.raises(ValueError):
        trace(tmp_path)


def test_holds_and_angular_refusals_are_not_progress():
    t = tick(0)
    t.update(lock=True, waiting=True)
    assert activity(t) == "settling" and refusal(t) is None
    t.update(reason="blocked", causes=["clearance against error", "visual direction"])
    assert activity(t) == "refused · clearance against error"
    assert rejects(t["wish"], [0.04, 0, 0])
    assert not rejects(t["wish"], [0.03, 0, 0])
    assert not rejects(t["wish"], [0, 0, 0.2])
    t.update(reason="stale", lock=False)
    assert refusal(t) == "no fix"
    t.update(landing=True, help="landingSiteUnverified")
    assert refusal(t) is None
    assert activity(t) == "landing · landingSiteUnverified"


def test_bound_miss_and_missing_landing_are_visible(tmp_path):
    folder = tmp_path / "a/home-2"
    folder.mkdir(parents=True)
    result = {
        "tracker": "DroneTracker",
        "seed": 2,
        "delivery": "phone",
        "time": 0.4,
        "truncated": True,
        "contact": True,
        "landingError": 5,
        "launch": 0.01,
        "landed": False,
        "remaining": 76,
        "coarse": 0,
        "close": 0,
        "surface": 0,
    }
    (folder / "outcome.json").write_text(json.dumps(result))
    data = [tick(i) for i in range(4)]
    data[1].update(rate=[0, 0, 0], gap=0)
    data[3].update(n=0, pictureLag=0.15, telemetryLag=0.05, allowance=0.1, error=0.11)
    write(folder, data)
    s = summarize(folder)
    assert s["landing"] is None and s["contact"] and s["end"] == "window"
    assert s["over"] == 1 and s["fixes"] == 1
    assert s["distance"] == pytest.approx(0.03)
    assert s["minGap"] == 0.94 and s["hover"] == 0.05


def test_no_launch_matrix_preserves_all_denominators(tmp_path):
    from direction_report import report

    folders = tmp_path / "direction"
    folders.mkdir()
    (folders / "refs.json").write_text(
        json.dumps(dict.fromkeys(["A", "C", "F", "OLD", "G"], "fixture"))
    )
    for d in cases(folders):
        d.mkdir(parents=True)
        rows = [dict(tick(i), flight="grounded") for i in range(4)]
        rows[3].update(n=0, telemetryLag=0, pictureLag=0.15)
        write(d, rows)
        (d / "exit").write_text("0")
        outcome = {
            "tracker": "DroneTracker",
            "delivery": "phone",
            "seed": int(d.name[-1]),
            "landed": False,
            "remaining": 100,
            "truncated": False,
            "contact": False,
            "time": 0.4,
            "coarse": 0,
            "close": 0,
        }
        (d / "outcome.json").write_text(json.dumps(outcome))
    report(folders)
    results = json.loads((folders / "summary.json").read_text())
    assert len(results) == 32
    assert all(r["end"] == "no launch" and r["surface"] is None for r in results)
    assert "Simulated" in (tmp_path / "direction.md").read_text()
    assert (tmp_path / "direction.png").stat().st_size > 0


def test_conflict_veto_is_distinct_from_direction_acceptance():
    from direction_report import compare_guards, transition_top

    steps = [tick(i) for i in range(3)]
    veto = dict(
        steps[1],
        reason="velocityConflict",
        stamp=0.2,
        velocityError=0.08,
        estimate=[0, 1.25, 0],
        bound=0.06,
    )
    steps[1]["sticks"] = dict(steps[1]["sticks"], right=0.1)
    delta = compare_guards(steps, [steps[0], veto])
    assert delta["i"] == 1 and delta["sameWish"]
    assert delta["after"] == "velocityConflict"
    assert compare_guards(steps, steps) is None
    assert compare_guards(steps, steps[:2])["after"] == "duration"
    assert transition_top(veto) == pytest.approx(
        1.25 + 0.14 + 0.06 + 0.27 * 0.185 + 0.6 * 0.885 + 0.2 + 0.72 * (0.885 + 2 / 3)
    )


def test_lost_route_is_not_low_charge():
    from direction_report import decision_end

    t = dict(tick(1), landing=True, reason="battery", battery=91)
    result = {"launch": 1, "landed": True}
    assert decision_end([t], result) == "no return budget → landed"
    t.update(budget=14, battery=22)
    assert decision_end([t], result) == "reserve → landed"


def test_pad_probe_must_match_original_flight():
    from direction_report import replay

    original = [tick(i) for i in range(6)]
    measured = [dict(t, shaft={"columns": 48}) for t in original[:4]]
    assert replay(original, measured) == measured
    measured[2]["truth"] = [0, 1, 0.03]
    with pytest.raises(ValueError, match="tick 2"):
        replay(original, measured)


def test_stopped_is_not_a_completed_flight(tmp_path):
    from direction_report import report

    (tmp_path / "refs.json").write_text("{}")
    with pytest.raises(ValueError, match="No completed"):
        report(tmp_path, finished_only=True)
    with pytest.raises(FileNotFoundError):
        report(tmp_path)
