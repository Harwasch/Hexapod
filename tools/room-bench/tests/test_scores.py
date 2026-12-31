import json
from pathlib import Path

import pytest
from conftest import scene_bytes
from PIL import Image

from room_bench import scores
from room_bench.__main__ import propose
from room_bench.inputs import prepare
from room_bench.judging import judging


def test_check(room: Path, tmp_path: Path) -> None:
    job = prepare(room, tmp_path / "job", "A")
    out = job.work / "checks"
    report = scores.check(job.training, scene_bytes(), out)
    print("check", report["metrics"])
    assert report["training"] == len(list(out.iterdir())) == 4
    assert Image.open(out / "000.png").size == (256, 72)
    assert report["metrics"]["psnr"] > 0
    assert report["metrics"]["lpips"] >= 0
    assert report["metrics"]["depthMm"] < 100
    with pytest.raises(ValueError, match="GLB"):
        scores.check(job.training, b"", job.work / "bad")


def test_no_proxy_metric(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TORCH_HOME", "/nonexistent")
    with pytest.raises(ValueError, match="cached"):
        scores.distance()


def test_propose(room: Path, tmp_path: Path) -> None:
    job = prepare(room, tmp_path / "job", "C")
    data = scene_bytes()
    with judging(job.judge) as endpoint:
        with pytest.raises(ValueError, match="proposal refused"):
            propose(endpoint, b"invalid")
        win = propose(endpoint, data)
        print("propose", win["before"], "->", win["score"], "kept", win["kept"])
        assert set(win) == {"before", "score", "kept", "worst"}
        assert set(win["score"]) == set(win["before"]) == {"psnr", "lpips", "depthMm"}
        assert win["kept"] and win["score"]["lpips"] < win["before"]["lpips"]
        assert 1 <= len(win["worst"]) <= 3
        for region in win["worst"]:
            assert set(region) == {"bounds", "lpips"} and len(region["bounds"]) == 6
        tie = propose(endpoint, data)
        assert tie["before"] == win["score"] and not tie["kept"]
        assert not propose(endpoint, scene_bytes(delta=0.3))["kept"]
    log = [json.loads(line) for line in (job.judge / "versions.jsonl").read_text().splitlines()]
    assert [row["kept"] for row in log] == [True, False, False]
    assert (job.judge / log[0]["file"]).read_bytes() == data


def test_renderer_matches_kit(room: Path, tmp_path: Path) -> None:
    from dataclasses import replace

    import numpy as np
    from agent import judge
    from agent.rendering import render

    from room_bench.batch import renderer
    from room_bench.inputs import frames
    from room_bench.model import load_glb

    scene = load_glb(scene_bytes()).geometry()
    scene[0].vertices[:, 3:5] = np.random.default_rng(42).random((len(scene[0].vertices), 2))
    scene[0].texture = np.random.default_rng(7).integers(0, 256, (8, 8, 3), np.uint8)
    first, second, *_ = frames(prepare(room, tmp_path / "job", "A").training)
    cameras = [
        first,
        second,
        replace(second, image=second.image[::2, ::2], k=tuple(x / 2 for x in second.k)),
        first,
    ]
    expected = [render(scene, f) for f in cameras]

    def distance(a: np.ndarray, b: np.ndarray) -> float:
        return float(np.mean(abs(a - b)))

    kit = judge._Scores(evidence=False)
    for f in cameras:
        kit.measure(scene, f, distance)
    with renderer(scene) as draw:
        for f, (rgb, mm), reference in zip(cameras, expected, kit.samples, strict=True):
            color, depth = draw(f)
            np.testing.assert_array_equal(color, rgb)
            np.testing.assert_array_equal(depth, mm)
            assert scores.measure(draw, f, distance) == reference


def test_spread_training(room: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    job = prepare(room, tmp_path / "job", "C")
    path = job.training / "room.json"
    doc = json.loads(path.read_bytes())
    rows = doc["frames"]
    doc["frames"] = [{**rows[i % len(rows)], "id": str(i)} for i in range(121)]
    path.write_text(json.dumps(doc))
    monkeypatch.setattr(scores, "distance", lambda: lambda a, b: 0.0)
    result = scores.check(job.training, scene_bytes(), job.work / "pairs")
    assert result["available"] == 121 and result["training"] == 12
    assert result["views"] == [str(i * 120 // 11) for i in range(12)]
    assert len(list((job.work / "pairs").glob("*.png"))) == 12


def test_judge_keeps_all_views_and_repeats_promoted_reference(
    room: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import numpy as np

    from room_bench import judging as host

    # Use only synthetic training data for this unit test of reference caching.
    folder = prepare(room, tmp_path / "job", "A").training
    path = folder / "room.json"
    rows = json.loads(path.read_bytes())["frames"]
    path.write_text(
        json.dumps({"frames": [{**rows[i % len(rows)], "id": str(i)} for i in range(17)]})
    )
    calls = 0

    def metric(a: np.ndarray, b: np.ndarray) -> float:
        nonlocal calls
        calls += 1
        return float(np.mean(abs(a - b)))

    monkeypatch.setattr(host, "distance", lambda: metric)
    judge = host.Judge(folder)
    assert calls == 2 * 17
    win = judge.propose(scene_bytes())
    assert win["kept"] and calls == 4 * 17
    tie = judge.propose(scene_bytes())
    assert not tie["kept"] and tie["before"] == win["score"] and calls == 5 * 17
