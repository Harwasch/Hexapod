import math

import pytest
from loss import annotate, classify, spells


def row(n=0):
    return {
        "n": n,
        "time": 0.25 + n * 0.1,
        "evaluated": 0.4 + n * 0.1,
        "link": {"lost": 0},
        "fix": {"time": 0.32 + n * 0.1, "lock": True},
        "direct": {"lock": True},
        "decoded": True,
        "reason": "explorer",
        "clearance": False,
        "features": [200, 0],
        "glare": False,
        "body": {"rotation": [0, 0, 0, 1], "position": [0, 1, 0]},
        "camera": {"rotation": [0, 0, 0, 1]},
    }


def test_one_first_cause():
    r = row()
    r.update(clearance=True, reason="blocked")
    assert classify(r) == "clearance"
    r["fix"]["lock"] = False
    r.update(features=[10, 0], pivot=True)
    assert classify(r) == "features"
    r.update(features=[100, 0])
    assert classify(r) == "rotation"
    r.update(features=[100, 1])
    assert classify(r) == "texture"
    r["evaluated"] = 1.0
    assert classify(r) == "late"
    r["decoded"] = False
    assert classify(r) == "decode"
    r["link"]["lost"] = 1
    assert classify(r) == "packet"
    assert classify(r, True) == "usable"


def test_stale_is_not_delivery_age():
    r = row()
    r.update(reason="stale")
    assert classify(r) == "guard"
    r["evaluated"] = r["fix"]["time"] + 0.501
    assert classify(r) == "late"


def test_relock_is_censored_without_terminal_fix():
    data = [row(i) for i in range(7)]
    for i in (0, 2, 3, 6):
        del data[i]["fix"]
    assert list(spells(data, "fix")) == [(2, 4), (6, None)]
    assert not list(spells(data, "direct"))


@pytest.mark.parametrize("invalid", ["nan", "order", "missing", "packet", "count"])
def test_invalid_replay(invalid):
    data = [row(), row(1)]
    features = [[100, 0], [100, 0]]
    if invalid == "order":
        data.reverse()
    if invalid == "nan":
        data[1]["body"]["rotation"][2] = math.nan
    if invalid == "missing":
        del data[0]["fix"]
    if invalid == "packet":
        data[0]["link"]["lost"] = 1
    if invalid == "count":
        features.pop()
    with pytest.raises(ValueError):
        annotate(data, features, features)


def test_quaternion_sign_is_not_a_turn():
    data = [row(), row(1)]
    data[1]["camera"]["rotation"][3] = -1
    features = [[100, 0], [100, 0]]
    annotate(data, features, features)
    assert not data[1]["pivot"]


def test_pitch_is_measured_relative_to_body_yaw():
    sample = row(1)
    s, c = math.sin(0.6), math.cos(0.6)
    u, v = math.sin(-0.12), math.cos(-0.12)
    sample["body"]["rotation"] = [0, s, 0, c]
    sample["camera"]["rotation"] = [c * u, s * v, -s * u, c * v]
    features = [[150, 0], [150, 0]]
    annotate([row(), sample], features, features)
    assert sample["yawDegrees"] == pytest.approx(math.degrees(1.2))
    assert sample["pitchStep"] == pytest.approx(math.degrees(0.24))


@pytest.mark.parametrize("field", ["bound", "error", "evaluated"])
def test_invalid_measurement_is_not_a_loss_rate(field):
    r = row()
    r["fix"].update(bound=0.04, error=0.01)
    target = r if field == "evaluated" else r["fix"]
    target[field] = math.nan
    with pytest.raises(ValueError):
        annotate([r], [[100, 0]], [[100, 0]])


def test_launch_probes_do_not_double_count_refusals():
    from loss import launch_report

    def blocked(up, stop):
        return {
            "launchProbe": {
                "unexpanded": 1,
                "expanded": up,
                "rise": 1,
                "brakeTravel": stop,
                "brakeDistance": 0.01,
            }
        }

    assert launch_report([{}]) == "—"
    assert (
        launch_report([blocked(0, 0), blocked(1, 0), blocked(0, 0.01)])
        == "3 blocked · shaft short 2 (2 only with uncertainty) · braking short 2 · both 1"
    )
