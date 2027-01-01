import json
import os
import subprocess
import sys
from pathlib import Path

import journey
import pytest


def test_exact_recorded_decision():
    assert journey.prescription("Do the west half of the parcel") == {
        "instruction": "Do the west half of the parcel",
        "direction": "W",
        "latency": 1.428,
    }
    assert (
        journey.prescription("Cover the south side of the property")["direction"] == "S"
    )
    for command in (
        "",
        "Do the west",
        'Do the west half of the parcel","ids":["east"]',
    ):
        with pytest.raises(ValueError):
            journey.prescription(command)


@pytest.mark.parametrize("items", [[2, 1], [0, 0], [4], [-1], [3]])
def test_reject_reordered_duplicate_unknown_or_missing_picture(tmp_path, items):
    (tmp_path / "poses.jsonl").write_text(
        "".join(json.dumps({"n": i, "bound": 0.12}) + "\n" for i in items)
    )
    with pytest.raises(ValueError):
        journey.indices(tmp_path, [{"delivered": i != 3} for i in range(4)])


def test_hevc_retains_gaps(tmp_path):
    pytest.importorskip("av")
    path = tmp_path / "camera.hevc"
    result = subprocess.run(
        [sys.executable, Path(journey.__file__).with_name("codec.py"), "-"],
        input=bytes([42]) * 480 * 270 * 3 * 4,
        stdout=subprocess.PIPE,
        check=True,
        env=dict(os.environ, SORTIE_ARCHIVE=str(path), OPENBLAS_NUM_THREADS="1"),
    )
    stride = 480 * 270 + 5
    shots = [
        {
            "n": n,
            "time": 0.25 + n / 10,
            "bytes": int.from_bytes(
                result.stdout[n * stride : n * stride + 4], "little"
            ),
        }
        for n in range(4)
    ]
    journey.remux(tmp_path, shots, [1, 3])
    shots[0]["bytes"] += 1
    with pytest.raises(ValueError, match="mismatch"):
        journey.remux(tmp_path, shots, [1, 3])


def test_no_position_cannot_become_a_finished_scan(tmp_path):
    outcome = {
        "landed": False,
        "truncated": False,
        "last": "grounded",
        "contact": False,
        "readings": "realistic",
        "time": 10,
        "coarse": 0,
        "close": 0,
    }
    (tmp_path / "outcome.json").write_text(json.dumps(outcome))
    (tmp_path / "poses.jsonl").write_text("")
    (tmp_path / "events.jsonl").write_text('{"n":0,"delivered":false}\n')
    result = journey.finish(tmp_path, None, False)
    assert result["pictures"] == 1 and not result["passed"]
    assert result["registered"] == 0 and result["archive"] is None


def test_recorded_flight_cannot_silently_replace_batch(tmp_path):
    folder = tmp_path / "home-7"
    folder.mkdir()
    (folder / "outcome.json").write_text("{}")
    with pytest.raises(ValueError, match="fresh"):
        journey.batch.fly(tmp_path, "home:7", 60, story="other")
    (folder / "scene.json").write_text("{}")
    with pytest.raises(ValueError, match="fresh"):
        journey.batch.fly(tmp_path, "home:7", 60)


@pytest.mark.parametrize(
    "options, guard, ground, answer",
    [
        ([], "1d917cd54", "829b2b1cb", "yes:4"),
        (
            ["--guard", "old", "--ground", "none", "--land-person", "none"],
            "old",
            None,
            "none",
        ),
    ],
)
def test_story_uses_guarded_defaults_and_respects_overrides(
    tmp_path, monkeypatch, options, guard, ground, answer
):
    seen = []

    def stage(out, refs, image, walls):
        seen.extend([refs["A"], refs["ground"]])

    def fly(*args, **kw):
        seen.append(kw["land_person"])
        return tmp_path

    monkeypatch.setattr(journey.batch, "compile_pilot", stage)
    monkeypatch.setattr(journey.batch, "fly", fly)
    monkeypatch.setattr(journey.batch, "report", lambda *args: False)
    monkeypatch.setattr(journey, "finish", lambda *args: {"passed": True})
    monkeypatch.setattr(sys, "argv", ["journey.py", str(tmp_path), "home:1", *options])
    (tmp_path / "outcome.json").write_text("{}")
    assert journey.main() == 0
    assert seen == [guard, ground, answer]
