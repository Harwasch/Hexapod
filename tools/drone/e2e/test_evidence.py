import json
import math

import pytest
from evidence import EFFECTS, PASSAGES, pair, scenarios
from loss import classify, sampled


def sample(n=0, lock=False, off="none"):
    return {
        "n": n,
        "time": 0.25 + n * 0.1,
        "submitted": True,
        "lock": lock,
        "state": "locked" if lock else "lost",
        "distance": 1,
        "region": 40 <= n < 120,
        "sensor": {
            "noise": off != "noise",
            "gain": 1 if off == "exposure" else 1.2,
            "readoutMS": 0 if off == "rolling" else 12,
            "smearPixels": 0 if off == "blur" else 1,
            "light": 0.02 if 40 <= n < 120 else 1,
        },
        **({"error": 0.03, "bound": 0.06} if lock else {}),
    }


def experiment():
    arms = {
        key: [sample(off=key, lock=key in ("noise", "rolling"))]
        for key in ("none", *EFFECTS)
    }
    r = {
        "fix": {"time": 0.32, "state": "lost", "lock": False},
        "time": 0.25,
        "link": {"lost": 0},
        "decoded": True,
        "evaluated": 0.4,
        "sensor": sample()["sensor"],
    }
    return [r], arms


def test_rescues_count_once_and_preserve_transport_priority():
    data, arms = experiment()
    pair(data, arms)
    assert data[0]["rescued"] == ["rolling", "noise"]
    assert classify(data[0]) == "multiple"
    arms["rolling"] = [sample(off="rolling")]
    pair(data, arms)
    assert classify(data[0]) == "noise"
    assert sampled("noise", data, "cause") and not sampled("noise", data, "directCause")
    data[0]["link"]["lost"] = 1
    assert classify(data[0]) == "packet"


@pytest.mark.parametrize(
    "bad",
    ["clock", "wrong", "short", "missing", "nan", "mask", "switch", "bound", "order"],
)
def test_bad_controls_fail_closed(bad):
    data, arms = experiment()
    if bad == "clock":
        arms["noise"][0]["time"] += 0.1
    if bad == "wrong":
        arms["none"][0]["state"] = "searching"
    if bad == "short":
        arms["noise"].clear()
    if bad == "missing":
        del arms["rolling"]
    if bad == "nan":
        arms["blur"][0]["sensor"]["light"] = math.nan
    if bad == "mask":
        arms["exposure"][0]["submitted"] = False
    if bad == "switch":
        arms["rolling"][0]["sensor"]["readoutMS"] = 12
    if bad == "bound":
        arms["rolling"][0]["bound"] = math.inf
    if bad == "order":
        arms["noise"][0]["n"] = 1
    with pytest.raises(ValueError):
        pair(data, arms)


def test_scenarios_require_exercise_and_count_zero_lock_losses(tmp_path):
    for name in PASSAGES:
        (tmp_path / f"{name}.jsonl").write_text(
            "".join(json.dumps(sample(n, lock=True)) + "\n" for n in range(150))
        )
    assert len([s for s in scenarios(tmp_path) if "0 · 0.0% · 0.0 s" in s]) == 3
    (tmp_path / "glass.jsonl").write_text(
        "".join(json.dumps(dict(sample(n), region=False)) + "\n" for n in range(150))
    )
    with pytest.raises(ValueError, match="missed"):
        scenarios(tmp_path)


def test_doorway_keeps_bound_misses_visible_with_continuous_lock():
    from evidence import passage_stats

    flight = [sample(n, lock=True) for n in range(150)]
    flight[80]["error"] = 0.12
    result = passage_stats(flight, "doorway")
    assert result["Beyond bound / locks"] == "1 / 80"
    assert "2.00×) · 80" in result["Worst error / bound · picture"]


def test_raw_replay_never_claims_to_test_transport_or_guard():
    data, _ = experiment()
    for k in ("packet", "late", "decode", "clearance", "guard"):
        assert not sampled(k, data, "directCause")
        assert sampled(k, data, "cause")
