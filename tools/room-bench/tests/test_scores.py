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
