import json

import pytest
from landing_trace import trace


def flight(folder):
    folder.mkdir()
    (folder / "outcome.json").write_text('{"landed":true}')
    ticks = []
    for i in range(10):
        ticks.append(
            {
                "i": i,
                "time": 1 + i / 20,
                "flight": "flying" if i < 7 else "landing" if i == 7 else "grounded",
                "truth": [0, 1, 0],
                "phase": "land" if i >= 4 else "explore",
                "action": "none",
                "battery": 77,
                "coarse": 0.3 if i >= 4 else 0.2,
                "close": 0.1 if i >= 5 else 0,
                "surface": 0.1,
                "returning": i == 0 or i >= 3,
                "returnReason": "no progress" if i < 3 else "weak fix",
            }
        )
    ticks[4]["help"] = "landingSiteUnverified"
    ticks[5]["phase"] = "hover"
    ticks[6].update(
        action="land",
        descent={"latch": "battery", "reserveReached": True, "evidence": "unverified"},
    )
    (folder / "ticks.jsonl").write_text("".join(json.dumps(t) + "\n" for t in ticks))
    return folder


def test_last_return_excludes_regroup_and_gain_uses_preceding_wish(tmp_path):
    lines = trace(flight(tmp_path / "home-10"))
    assert len(lines) == 5
    assert "no progress at 1.00 s, final return weak fix at 1.15 s" in lines[0]
    assert "80.00% coarse" in lines[1]
    assert "0.10 s flying, 0.05 s site unverified" in lines[2]
    assert "no landing script, descent at 1.30 s by guard reserve" in lines[3]
    assert "down at 1.40 s" in lines[3]
    assert "coarse 0.000, close 10.000" in lines[4]


def test_no_question_is_distinct_from_an_unanswered_question(tmp_path):
    folder = flight(tmp_path / "home-12")
    events = folder / "landing.json"
    events.write_text("[]")
    assert "no question" in trace(folder)[3]
    events.write_text('[{"kind":"ask","time":1.2,"id":1}]')
    assert "asked at 1.20 s, no confirmation" in trace(folder)[3]
    (folder / "outcome.json").write_text('{"truncated":true}')
    with pytest.raises(ValueError, match="complete flight"):
        trace(folder)
