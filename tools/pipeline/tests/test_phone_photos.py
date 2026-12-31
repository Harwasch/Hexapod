from __future__ import annotations

import hashlib
import io
import json
import subprocess
import tarfile
from pathlib import Path
from typing import Any

import imageio_ffmpeg
import pytest
from PIL import Image
from test_capture_bundle import archive, frame, make_bundle

import capture_bundle as bundle
from conftest import make_recipe, tree
from executor import execute
from runners import LocalRunner, RunnerSet
from workdir import Workdir


def photo(path: Path, row: dict[str, Any], fault: str = "") -> bytes:
    buffer = io.BytesIO()
    i = row["index"]
    size = (32, 24) if fault == "dimensions" else (320, 240)
    color = 1 if fault == "repeated" else i
    Image.new("RGB", size, (color, color, color)).save(buffer, "JPEG", quality=100)
    data = buffer.getvalue()
    if fault == "decode":
        data = data[:-150]
    digest = hashlib.sha256(data).hexdigest()
    if fault == "pose":
        row = {**row, "transform": [0] * 16}
    if fault == "digest":
        digest = "0" * 64
    metadata = json.dumps({"frame": row, "sha256": digest}).encode()
    with tarfile.open(path, "w", format=tarfile.USTAR_FORMAT) as tar:
        for suffix, value in [("jpg", data), ("json", metadata)]:
            info = tarfile.TarInfo(f"photo_{i:08d}.{suffix}")
            info.size = len(value)
            tar.addfile(info, io.BytesIO(value))
    return data


def run(root: Path, fault: str = "", video: bool = False, **extra: Any) -> tuple[Path, str, bytes]:
    root.mkdir()
    work = Workdir.create(root / "run")
    upload = work.input_path("upload")
    live = upload / "live"
    live.mkdir(parents=True)
    rows = [frame(i) for i in range(150)]
    for i, row in enumerate(rows):
        row["transform"][3] = (i % 10 if fault == "revisit" else i) * 0.07
    if fault == "tracking":
        rows[121]["trackingState"] = "limited"
    source = root / "source"
    payloads = {}
    if video:
        subprocess.run(
            [
                imageio_ffmpeg.get_ffmpeg_exe(),
                "-nostdin",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=size=320x240:rate=30",
                "-frames:v",
                str(len(rows)),
                "-threads",
                "2",
                str(root / "rgb.mov"),
            ],
            check=True,
        )
        payloads["rgb.mov"] = (root / "rgb.mov").read_bytes()
    make_bundle(source, rows, payloads=payloads)
    archive(source, upload / "capture.hexcap")
    first = b""
    if fault != "absent":
        indices = [i for i in range(150) if i % 5 != 0]
        if fault == "short":
            indices.pop()
        if fault == "gap":
            indices = list(range(120))
        for i in indices:
            jpeg = photo(live / f"{150 - i:03}.hexphoto", rows[i], fault if i == 121 else "")
            if not first:
                first = jpeg
        if fault == "duplicate":
            photo(live / "another.hexphoto", rows[1])
    params: dict[str, Any] = {"capture_bundle": True, "max_frames": 130, **extra}
    if fault == "focus":
        params["focus"] = {"center": [5, 0, 0], "radiusM": 10}
    recipe = make_recipe(
        [
            {
                "id": "normalize",
                "impl": "ffmpeg_frames",
                "params": params,
            }
        ],
        inputs=["upload"],
        name="photo-mesh",
    )
    execute(recipe, work, RunnerSet(cpu=LocalRunner()))
    return work.stage_dir("normalize") / "out", work.log_path("normalize").read_text(), first


def test_photos_bypass_unreadable_movie(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HEX_PHONE_PHOTOS", "1")
    out, log, jpeg = run(tmp_path / "valid")
    assert "phone photos" in log and "ffmpeg -" not in log
    meta = json.loads((out / "frames_meta.json").read_text())
    assert len(meta["arkit"]) == 120
    assert meta["arkit"][0]["index"] == 0 and meta["arkit"][0]["timestamp"] == 0
    assert meta["arkit"][0]["transform"][3] == 0.07
    assert meta["arkit"][0]["depth"] == frame(1)["depth"]
    assert meta["arkit"][-1]["intrinsics"] == frame(149)["intrinsics"]
    assert meta["frames"][0]["original"] == "photo_00000001.jpg"
    assert meta["photoTrack"]["origin"] == frame(1)["timestamp"]
    assert meta["photoTrack"]["trajectory"][1][:2] == [1, frame(1)["timestamp"]]
    assert (out / "frames" / bundle.frame_name(0, ".jpg")).read_bytes() == jpeg


def test_switch_off_matches_legacy_outputs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HEX_PHONE_PHOTOS", raising=False)
    old, _, _ = run(tmp_path / "legacy", "absent", video=True)
    off, log, _ = run(tmp_path / "off", video=True)
    assert tree(old) == tree(off)
    assert "video" in log and "disabled" in log
    # The stage may run where the worker's environment is not.
    told, log, _ = run(tmp_path / "told", phone_photos=True)
    assert "phone photos" in log and tree(told) != tree(off)
    monkeypatch.setenv("HEX_PHONE_PHOTOS", "1")
    refused, _, _ = run(tmp_path / "refused", video=True, phone_photos=False)
    assert tree(refused) == tree(off)
    missing, _, _ = run(tmp_path / "missing", "absent", video=True)
    assert tree(old) == tree(missing)


@pytest.mark.parametrize(
    "fault",
    [
        "short",
        "gap",
        "duplicate",
        "pose",
        "tracking",
        "dimensions",
        "decode",
        "digest",
        "revisit",
        "repeated",
    ],
)
def test_inconsistent_set_falls_back_without_mixed_frames(
    fault: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HEX_PHONE_PHOTOS", "1")
    out, log, _ = run(tmp_path / fault, fault, video=True)
    assert "video fallback" in log
    assert len(list((out / "frames").iterdir())) == 130
    assert not list((out / "frames").glob("*.jpg"))
    assert json.loads((out / "frames_meta.json").read_text())["frames"][0]["original"] == "rgb.mov"


def test_focus_with_enough_views_keeps_photos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HEX_PHONE_PHOTOS", "1")
    _, log, _ = run(tmp_path / "focused", "focus")
    assert "phone photos" in log
