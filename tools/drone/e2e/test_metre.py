import math

import pytest
from metre import measurements, parts, percentile, requirements, rotate, truth


def tick():
    return {
        "profile": {
            "body": [0.14, 0.06, 0.14],
            "brake": 1.2,
            "wind": 0.45,
            "breeze": [0, 0, 0],
        },
        "stamp": 0.9,
        "now": 1,
        "phase": "explore",
        "turn": 0,
        "wish": [0, 0, -0.16],
        "takeOff": False,
        "velocityError": 0.08,
        "rate": [0, 0, -0.1],
        "bound": 0.11,
        "telemetry": {"receivedAt": 0.95, "velocity": [0, 0, -0.1], "flight": "flying"},
        "capture": {
            "position": [0.003, 1, 0],
            "time": 0.82,
            "yaw": 0,
            "velocity": [0, 0, -0.12],
        },
        "truth": {"position": [0.003, 1, -0.02], "time": 1, "velocity": [0, 0, -0.1]},
        "height": 1.03,
        "body": {"position": [0, 1, 0], "rotation": [0, 0, 0, 1]},
    }


def test_charge_age_twice_but_only_one_braking_increment():
    t = tick()
    stop = 0.45 * 0.6 + 0.36 / 2.4
    q = {"unit": [0, 0, -1], "limit": stop}
    y = 0.06 + 0.08 + 0.11 + 0.69 * (0.1 + 0.45 + 0.5) + 0.03
    x = y - 0.03 - 0.06 + math.hypot(0.14, 0.14) + stop * math.sin(0.195)
    q["half"] = [x, y, x]
    a = parts(t, q)
    assert a["half"] == pytest.approx(q["half"])
    assert a["axial"] == pytest.approx([0.27, 0.15])
    assert a["terms"]["Age · wind"] == pytest.approx([0.045, 0.045])
    assert a["terms"]["Reaction age · velocity"] == pytest.approx([0.024, 0.024])
    assert len(requirements([(t, [a])])) == 24
    q["half"][1] += 0.00001
    with pytest.raises(ValueError, match="Unexplained"):
        parts(t, q)


def test_rotation_height_and_delay_on_different_clocks():
    assert rotate([0, 0, 0, 1], [1, 2, 3]) == [1, 2, 3]
    assert rotate([0, 1, 0, 1], [1, 0, 0]) == pytest.approx([0, 0, -1])
    t = tick()
    actual = truth(t)
    assert actual["velocity"] == pytest.approx(0.02)
    assert actual["error"] == pytest.approx(0.003)
    assert actual["lag"] == pytest.approx(0.02)
    assert actual["delay"] == pytest.approx(0.18)
    assert actual["age"] == pytest.approx(0.1)
    assert actual["baro"] == pytest.approx(0.03)
    t["takeOff"] = True
    t["phase"] = "hover"
    sample = parts(t, {"unit": [0, 1, 0], "limit": 1.32})
    assert sample["candidate"] == 0 and sample["speed"] == 0.1
    assert sample["lateral"] == 0.1


@pytest.mark.parametrize(
    "broken", ["wind", "velocity", "brake", "age", "future", "short", "negative"]
)
def test_bad_values_never_enter_table(broken):
    t = tick()
    q = {"unit": [0, 0, -1], "limit": 0.1}
    if broken == "wind":
        t["profile"]["wind"] = math.nan
    if broken == "velocity":
        t["velocityError"] = math.inf
    if broken == "brake":
        t["profile"]["brake"] = 0
    if broken == "age":
        t["now"] = 1.41
    if broken == "future":
        t["now"] = 0.89
    if broken == "short":
        q["unit"] = [0, 0, -0.8]
    if broken == "negative":
        q["limit"] = -0.2
    with pytest.raises(ValueError):
        parts(t, q)


def test_unpaired_exposure_invalidates_replay(tmp_path):
    (tmp_path / "trace.jsonl").write_text("{}\n")
    (tmp_path / "metre.jsonl").write_text("")
    with pytest.raises(ValueError, match="Missing"):
        measurements(tmp_path)
    with pytest.raises(ValueError):
        percentile([0.04, math.nan])
