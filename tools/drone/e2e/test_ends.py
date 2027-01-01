import math

import pytest
from ends import Ending, tables


def tick(i, **kwargs):
    return {
        "i": i,
        "time": 0.25 + i / 20,
        "truth": [2, 1, 3],
        "flight": "flying",
        "action": "none",
        "lock": True,
        **kwargs,
    }


def audit(**kwargs):
    return {"applied": True, "latch": "battery", "evidence": "no LandingView", **kwargs}


def test_diversion_is_not_a_latch_and_override_is_not_force_land():
    end = Ending()
    end.observe(tick(0, landing=True, descent=audit(latch=None)))
    end.observe(tick(1, descent=audit(), budget=22))
    end.observe(tick(2, descent=audit(), budget=22))
    end.observe(
        tick(3, descent=audit(overrideReason="reserve"), action="land", truth=[5, 3, 7])
    )
    end.observe(tick(4, flight="landing"))
    end.observe(tick(5, flight="grounded", truth=[2, 0, 4]))
    end.finish({"landed": True})
    assert end.cause == "guard return margin"
    assert end.wait == pytest.approx(0.10)
    assert end.who == "guard · reserve" and end.action == "land"
    assert end.proof == "forced · no LandingView"
    assert end.offset == 5 and end.final == 1
    report = "\n".join(tables({"a": end, "b": end, "c": Ending()}))
    assert "| forced · no LandingView | 2 |" in report
    assert "| c | missing |" in report


def test_aircraft_descent_precedes_guard_retry():
    end = Ending()
    end.observe(tick(0))
    end.observe(
        tick(1, flight="landing", action="land", descent=audit(latch="aircraft"))
    )
    end.observe(tick(2, flight="grounded"))
    end.finish({"landed": True})
    assert end.who == "aircraft" and end.wait is None
    assert end.proof == "no guard proof" and end.action == "automatic"


def test_ignored_land_followed_by_actual_force_uses_the_last_evidence():
    end = Ending()
    end.observe(tick(0, descent=audit(evidence="unverified"), action="land"))
    end.observe(
        tick(
            1, descent=audit(evidence="proved shaft", shaftAge=0.2), action="forceLand"
        )
    )
    end.observe(tick(2, flight="landing"))
    assert end.proof == "proved shaft" and end.action == "forceLand"
    assert end.cause == "guard missing return budget"
    assert end.wait == pytest.approx(0.05)


@pytest.mark.parametrize("age", [-1, None, float("nan"), 0.5001])
def test_positive_claim_needs_fresh_evidence(age):
    end = Ending()
    end.observe(
        tick(0, descent=audit(evidence="proved shaft", shaftAge=age), action="land")
    )
    with pytest.raises(ValueError, match="proof"):
        end.observe(tick(1, flight="landing"))


def test_current_explorer_proof_is_distinct_from_a_missing_view():
    end = Ending()
    end.observe(
        tick(
            0,
            descent=audit(latch="explorer", evidence="proved shaft", shaftAge=0.5),
            action="land",
        )
    )
    end.observe(tick(1, flight="landing"))
    assert end.proof == "proved shaft" and end.wait == 0
    assert end.cause == "explorer" and end.who == "guard · explorer"


def test_window_end_during_hold_does_not_apply_a_drain_command():
    end = Ending()
    end.observe(tick(0, descent=audit()))
    end.observe(tick(1, descent=audit(applied=False), action="land"))
    end.finish({"truncated": True})
    assert end.action == "—" and end.status == "truncated"
    assert "≥0.05" in "\n".join(tables({"home": end}))
    with pytest.raises(ValueError, match="Incomplete"):
        end.finish({"time": 12})


def test_reordered_or_nonfinite_end_is_not_a_landing():
    for t in (tick(1), tick(0, time=math.inf), tick(0, truth=[0, math.nan, 0])):
        with pytest.raises(ValueError):
            Ending().observe(t)


def test_old_results_can_report_an_unverified_descent_but_cannot_prove_it(tmp_path):
    import json

    from ends import replay

    old = tmp_path / "home-2"
    old.mkdir()
    (old / "outcome.json").write_text(
        json.dumps({"tracker": "DroneTracker", "landed": True})
    )
    ticks = [
        tick(0, reason="battery", help="landingSiteUnverified", action="land"),
        tick(1, flight="landing"),
        tick(2, flight="grounded"),
    ]
    (old / "ticks.jsonl").write_text("\n".join(map(json.dumps, ticks)))
    assert (
        "| home-2 | landed | — | guard · battery | land | forced · unverified | — |"
        in replay(tmp_path)
    )
    (old / "outcome.json").write_text(json.dumps({"tracker": "stand-in"}))
    with pytest.raises(ValueError):
        replay(tmp_path)


def test_batch_counts_even_missing_and_unproved_landings(tmp_path):
    import json

    from batch import report

    (tmp_path / "refs.json").write_text("{}")
    home = tmp_path / "home-1"
    home.mkdir()
    result = {
        "tracker": "DroneTracker",
        "landed": True,
        "time": 0.35,
        "contact": False,
        "coarse": 0,
        "close": 0,
    }
    (home / "outcome.json").write_text(json.dumps(result))
    rows = [
        tick(
            0,
            flight="flying",
            phase="explore",
            coarse=0,
            close=0,
            surface=0,
            descent=audit(reserveReached=True),
            action="land",
        ),
        tick(1, flight="landing", phase="land"),
        tick(2, flight="grounded", phase="land"),
    ]
    (home / "ticks.jsonl").write_text("\n".join(map(json.dumps, rows)))
    assert report(tmp_path, ["home:1", "home:2"], 0.35)
    text = (tmp_path / "summary.md").read_text()
    assert (
        "### Ends" in text
        and "| landed | guard reserve | guard reserve | land | forced · no LandingView | 1 |"
        in text
    )
    assert "| home-2 | missing |" in text
    assert "SAFETY FAIL home-1, home-2" in text


def test_live_landing_needs_the_current_corresponding_picture():
    for changes in [
        {},
        {"viewTime": 0.19},
        {"mapOnly": True},
        {"twiceSeen": 63},
        {"proofSince": 0.2},
    ]:
        end = Ending()
        fields = {
            "stamp": 0.2,
            "viewTime": 0.2,
            "twiceSeen": 64,
            "proofSince": 0.10,
            "mapOnly": False,
            "n": 2,
        }
        fields.update(changes)
        end.observe(
            tick(
                0, descent=audit(evidence="registered picture"), action="land", **fields
            )
        )
        if changes:
            with pytest.raises(ValueError, match="proof"):
                end.observe(tick(1, flight="landing"))
        else:
            end.observe(tick(1, flight="landing"))
            assert end.proof == "registered picture"
