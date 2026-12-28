"""A build from what a scan has sent so far, before any archive exists."""

from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image
from test_live_segments import SOURCE, tar

import capture_bundle
import sfm
from conftest import make_recipe
from executor import execute
from plan import plan_recipe
from recipe import load_recipe
from runners import LocalRunner, RunnerSet
from workdir import Workdir


def rows() -> list[dict[str, Any]]:
    lines = (SOURCE / "frames.jsonl").read_text().splitlines()
    return [{**json.loads(line), "trackingState": "normal"} for line in lines]


def photo(live: Path, row: dict[str, Any], between: list[dict[str, Any]], **change: Any) -> None:
    image = io.BytesIO()
    pixels = np.full((row["imageHeight"], row["imageWidth"], 3), row["index"] * 9, np.uint8)
    Image.fromarray(pixels).save(image, "JPEG")
    data = image.getvalue()
    side = {"frame": row, "sha256": hashlib.sha256(data).hexdigest(), "between": between, **change}
    stem = f"photo_{row['index']:08d}"
    members = {f"{stem}.jpg": data, f"{stem}.json": json.dumps(side).encode()}
    tar(live / f"{row['index']:03d}.hexphoto", members)


def depth(live: Path, frames: list[dict[str, Any]], name: str) -> None:
    files = [row["depth"][key] for row in frames for key in ("file", "confidence")]
    tar(live / f"{name}.hexseg", {file: (SOURCE / file).read_bytes() for file in files})


def scan(live: Path, sent: range, *, lost: int | None = None) -> list[dict[str, Any]]:
    """Every other frame is a photo; its sidecar carries the frame before it."""
    live.mkdir(parents=True)
    log = rows()
    for n in sent:
        photo(live, log[n], [log[n - 1]] if n else [])
    depth(live, [row for row in log if row["index"] != lost], "depth")
    return log


def test_photos_and_the_frames_between_them(tmp_path: Path) -> None:
    log = scan(tmp_path / "live", range(1, 24, 2))
    sent = capture_bundle.live_photos(
        sorted((tmp_path / "live").glob("*.hexphoto")),
        sorted((tmp_path / "live").glob("*.hexseg")),
        tmp_path / "out",
    )
    assert [row["index"] for row in sent.photos] == list(range(1, 24, 2))
    assert [row["index"] for row in sent.log] == list(range(24))
    assert sent.log == log and len(sent.jpegs) == 12


def test_a_photo_whose_depth_is_not_here_yet_waits(tmp_path: Path) -> None:
    scan(tmp_path / "live", range(1, 24, 2), lost=5)
    live = tmp_path / "live"
    (live / "zz.hexphoto").write_bytes(b"not a segment")
    sent = capture_bundle.live_photos(
        sorted(live.glob("*.hexphoto")), sorted(live.glob("*.hexseg")), tmp_path / "out"
    )
    assert 5 not in [row["index"] for row in sent.photos]
    assert len(sent.photos) == len(sent.jpegs) == 11


def test_a_sidecar_cannot_name_a_file_outside(tmp_path: Path) -> None:
    live = tmp_path / "live"
    live.mkdir()
    row = rows()[1]
    row["depth"] = {**row["depth"], "file": "../escape"}
    photo(live, row, [])
    with pytest.raises(ValueError):
        capture_bundle.live_photos(sorted(live.glob("*.hexphoto")), [], tmp_path / "out")


def test_the_recipe_needs_no_machine_before_the_texture() -> None:
    stages = plan_recipe(load_recipe("live-mesh")).stages
    assert [(s.impl.name, s.gpu is None) for s in stages] == [
        ("live_frames", True),
        ("colmap", True),
        ("quick_mesh_lods", False),
    ]
    assert stages[1].params["solve"] is False


def test_frames_cameras_and_lidar_come_out_as_from_an_archive(tmp_path: Path) -> None:
    work = Workdir.create(tmp_path / "run")
    log = scan(work.input_path("upload") / "live", range(1, 24, 2))
    recipe = make_recipe(
        [
            {"id": "normalize", "impl": "live_frames", "params": {"max_frames": 10}},
            {
                "id": "pose",
                "impl": "colmap",
                "params": {"capture_bundle": True, "solve": False},
            },
        ],
        inputs=["upload"],
        name="live-mesh",
    )
    execute(recipe, work, RunnerSet(cpu=LocalRunner()))
    out = work.stage_dir("normalize") / "out"
    kept = json.loads((out / "frames_meta.json").read_text())
    assert len(kept["frames"]) == 10 == len(list((out / "frames").iterdir()))
    model = sfm.read_model(work.stage_dir("pose") / "out/poses")
    first = np.array(log[1]["transform"]).reshape(4, 4)
    assert model.registered == 10
    assert model.images[0].centre == pytest.approx(first[:3, 3])
    with np.load(out / "lidar.npz") as lidar:
        stems = {key.removesuffix(".depth") for key in lidar if key.endswith(".depth")}
    # The ten photos, and frames in between them hung on their nearest photo.
    assert len([s for s in stems if not s.startswith("~")]) == 10
    assert any(s.startswith("~") for s in stems)
