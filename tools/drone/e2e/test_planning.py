import json

import pytest

import planning


def test_pooled_timings_skip_stops_and_use_nearest_rank(tmp_path):
    for n, samples in enumerate(([10] * 99, [20, 30], [99999])):
        d = tmp_path / str(n)
        d.mkdir()
        (d / "exit").write_text("124" if n == 2 else "0")
        events = [dict(wallNS=t * 1000000, status="used") for t in samples]
        (d / "planner.json").write_text(json.dumps(dict(events=events, factor=1)))
    text = planning.table(sorted(tmp_path.iterdir()))
    assert "position easier than real" in text
    assert "Overall | 101 | 10.000 | 20.000 | 30.000" in text
    assert "99999" not in text and "NO RESULT" in text


def test_no_delay_without_matching_replay(tmp_path):
    with pytest.raises(FileNotFoundError):
        planning.options(1, tmp_path, "homes:1")


def test_planted_answer_must_time_out_and_never_fly(tmp_path):
    from planner_proof import check
    (tmp_path / "exit").write_text("0")
    first = dict(tick=0, stamp=0, delayNS=500000000, status="timeout", resolved=4)
    next_answer = dict(tick=11, stamp=11, delayNS=0, status="used")
    (tmp_path / "planner.json").write_text(json.dumps(dict(events=[first, next_answer])))
    ticks = [dict(stamp=i, reason="explorer", action="none", phase="hover") for i in range(12)]
    def verify():
        (tmp_path / "ticks.jsonl").write_text("\n".join(map(json.dumps, ticks)))
        check(tmp_path, 500000000)
    verify()
    ticks[3]["phase"] = "turn"
    with pytest.raises(ValueError, match="Movement"):
        verify()
    ticks[3]["phase"] = "hover"
    ticks[11]["stamp"] = 10
    with pytest.raises(ValueError, match="old answer"):
        verify()
