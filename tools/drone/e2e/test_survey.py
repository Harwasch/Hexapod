import json
import math

import pytest
from survey_report import error_rows, report, stats


def picture(i):
    return {
        "time": 0.25 + 0.1 * i,
        "n": i,
        "leg": 0,
        "delivered": True,
        "source": "camera",
        "cameraLock": True,
        "clearance": 1,
        "ground": [0, 0, 0],
        "anchored": True,
        "body": {"position": [0, 1, -i * 0.1], "rotation": [0, 0, 0, 1]},
        "estimate": {
            "position": [0.04, 1.02, -i * 0.101 - 0.01],
            "rotation": [0, -math.sin(0.05), 0, math.cos(0.05)],
        },
        "bound": 0.1,
    }


def test_signed_components_heading_scale_and_unlocked_gaps():
    data = [picture(i) for i in range(60)]
    del data[1]["estimate"], data[1]["bound"]
    rows = list(error_rows(data))
    s = rows[50]
    assert s["along"] == pytest.approx(0.06)
    assert s["side"] == pytest.approx(0.04)
    assert s["height"] == pytest.approx(0.02)
    assert s["heading"] == pytest.approx(math.degrees(0.1))
    assert s["scale"] == pytest.approx(1.0)
    assert "scale" not in rows[51] and not rows[1]["lock"]
    assert stats(rows)[0] == "59/60"


@pytest.mark.parametrize(
    "bad",
    [
        {"bound": 0},
        {"bound": math.nan},
        {"time": math.inf},
        {"delivered": False},
        {"n": 1},
    ],
)
def test_invalid_exposures_cannot_be_scored(bad):
    with pytest.raises(ValueError):
        list(error_rows([picture(0) | bad]))


def test_survey_fails_on_a_single_miss_and_a_missing_result(tmp_path):
    f = tmp_path / "survey-1"
    f.mkdir()
    (tmp_path / "refs.json").write_text("{}")
    (f / "outcome.json").write_text(
        json.dumps(
            {
                "seed": 1,
                "seconds": 1,
                "shape": "crossed",
                "tracker": "DroneTracker",
                "wind": [1, 0, 0],
            }
        )
    )
    samples = [picture(i) for i in range(10)]
    samples[-1]["bound"] = 0.01
    (f / "ticks.jsonl").write_text("\n".join(map(json.dumps, samples)))
    assert report(tmp_path, ["survey:1", "survey:2"])
    assert "10/10 | 1 |" in (tmp_path / "summary.md").read_text()
    assert "| FAIL |" in (tmp_path / "summary.md").read_text()
    assert "30 s" in (tmp_path / "summary.md").read_text()
    assert len((f / "errors.jsonl").read_text().splitlines()) == 10


def test_full_return_can_pass_but_locks_only_on_pad_cannot(tmp_path):
    f = tmp_path / "survey-2"
    f.mkdir()
    (tmp_path / "refs.json").write_text("{}")
    (f / "outcome.json").write_text(
        json.dumps(
            {
                "seed": 2,
                "seconds": 720,
                "shape": "offset",
                "tracker": "DroneTracker",
                "wind": [1, 0, 0],
                "replay": False,
                "landingError": 0,
            }
        )
    )
    for moving, expected in [(True, "PASS"), (False, "INCOMPLETE")]:
        with (f / "ticks.jsonl").open("w") as file:
            for i in range(7200):
                row = picture(i)
                z = -min(i, 7199 - i, 300) * 0.1
                row["body"]["position"][2] = z
                row["estimate"]["position"][2] = z
                if z and not moving:
                    del row["estimate"], row["bound"]
                print(json.dumps(row), file=file)
        assert report(tmp_path, ["survey:2"]) is not moving
        assert f"| {expected} |" in (tmp_path / "summary.md").read_text()


def test_navigation_precision_is_reported_separately_from_moving_locks():
    data = [picture(i) for i in range(4)]
    for sample, bound in zip(data, [0.29, 0.30, 0.50, 1.0], strict=True):
        sample["bound"] = bound
    rows = list(error_rows(data))
    assert stats(rows)[-2:] == [1, "0.400"]
    assert stats([])[-2:] == [0, "—"]


def test_satellite_pair_has_the_same_motion_and_delivery(tmp_path):
    from survey_report import paired_inputs

    base = picture(0) | {
        "camera": {},
        "telemetry": {"receivedAt": 0.25},
        "sensor": {},
        "link": {},
    }
    folder = tmp_path / "survey-camera-1"
    folder.mkdir()
    (folder / "ticks.jsonl").write_text(json.dumps(base))
    partner = tmp_path / "survey-gps-1"
    packet = {
        "time": 0.25,
        "horizontalError": 1.2,
        "verticalError": 1.92,
        "obstruction": 0,
    }
    lost = base | {"satellite": packet}
    paired_inputs(partner, [lost])
    for corrupt in [
        base,
        lost | {"link": {"lost": 1}},
        lost | {"satellite": packet | {"time": 0.1}},
        lost | {"satellite": packet | {"horizontalError": math.nan}},
    ]:
        with pytest.raises(ValueError):
            paired_inputs(partner, [corrupt])
