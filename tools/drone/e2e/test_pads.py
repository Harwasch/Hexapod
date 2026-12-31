import json
import math

import pytest
from pads import HEIGHTS, describe, reliability, score, valid


def frames(count):
    return [
        {"i": 20 + i, "height": 0.04 * i, "lock": True, "error": 0.1, "bound": 0.1}
        for i in range(count)
    ]


def test_reliability_requires_six_consecutive_bounded_positions():
    rows = frames(13)
    assert reliability(rows[:5]) is None
    assert reliability(rows[:6]) == (0, 0, 0.2, 0.5)
    rows[5]["error"] = 0.10001
    rows[6]["lock"] = False
    assert reliability(rows[:-1]) is None
    r = reliability(rows)
    assert r == pytest.approx((0.28, 0.7, 0.48, 1.2))
    assert describe({"reliable": r}) == ["28", "0.7", "31.5", "48", "1.2", "54.0"]
    rows[0], rows[1] = rows[1], rows[0]
    with pytest.raises(ValueError):
        reliability(rows)


@pytest.mark.parametrize("x", [math.inf, math.nan, -1])
def test_invalid_evidence(x):
    for key in ["error", "bound"]:
        t = frames(1)[0]
        t[key] = x
        with pytest.raises(ValueError):
            valid(t)


def test_independent_holds_do_not_multiply_the_pad_or_climb(tmp_path):
    runs = []
    for h in HEIGHTS:
        data = frames(40 + (h + 3) // 4 if h else 120)
        for i, f in enumerate(data):
            f.update(i=i, height=min((h or 144) / 100, max(i - 20, 0) * 0.04))
        data[2]["error"] = 0.2
        runs.append(
            {
                "frames": data,
                "target": h,
                "spinSeconds": 16.5,
                "initial": 0.032,
                "start": "Ready",
            }
        )
    path = tmp_path / "frames.jsonl"
    path.write_text("\n".join(map(json.dumps, runs)))
    s = score(path)
    assert s["locks"] == [20] * 5 and s["climb"] == 100 and s["bad"] == 1
    runs[2]["frames"][2]["error"] = 0
    path.write_text("\n".join(map(json.dumps, runs)))
    with pytest.raises(ValueError, match="replay"):
        score(path)
