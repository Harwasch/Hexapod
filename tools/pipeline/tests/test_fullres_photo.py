"""Quality Fast's CPU pass: orientation, colour range, keyframes and tiles from a .hexcap."""

from __future__ import annotations

import io
import json
import struct
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fullres_scene import BLUE, RED, WHITE, archive, make_scan
from PIL import Image

import capture_bundle as bundle
import fullres_photo as fp
import video
from captures_bridge import unpack_spz
from conftest import make_recipe
from executor import execute
from recipe import load_recipe
from runners import LocalRunner, RunnerSet
from workdir import Workdir

RECIPE = Path(__file__).resolve().parents[1] / "recipes" / "photo-fullres.yaml"


@pytest.fixture(scope="module")
def scan(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("scan") / "bundle"
    make_scan(root)
    return root


def region_means(rgb: np.ndarray) -> dict[str, np.ndarray]:
    h, w = rgb.shape[:2]
    band = h // 4
    return {
        "blue": rgb[2 : band - 2, 4:-4].reshape(-1, 3).mean(axis=0),
        "red": rgb[band + 2 :, 4 : w // 2 - 4].reshape(-1, 3).mean(axis=0),
        "white": rgb[band + 2 :, w // 2 + 4 : -4].reshape(-1, 3).mean(axis=0),
    }


def decoded_rgb(scan: Path, colour: fp.Colour, index: int = 0) -> np.ndarray:
    (planes,) = fp.decode(scan / "rgb.mov", [index], 320, 180, "yuvj420p")
    size = (320, 180)
    return fp.ycbcr_to_rgb(
        planes.y, fp._resized(planes.cb, size), fp._resized(planes.cr, size), colour
    )


def test_clip_carries_the_display_matrix_and_autorotation_would_turn_it(scan: Path) -> None:
    meta = video.probe(scan / "rgb.mov")
    assert meta.rotation_deg == -90
    assert (meta.width, meta.height) == (320, 180)
    assert meta.color_range == "pc"
    # What ffmpeg does without -noautorotate: a portrait frame against landscape intrinsics.
    turned = subprocess.run(
        [
            *(video.ffmpeg_exe(), "-loglevel", "error", "-i", str(scan / "rgb.mov")),
            *("-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "pipe:1"),
        ],
        capture_output=True,
        check=True,
    ).stdout
    assert len(turned) == 320 * 180
    image = np.frombuffer(turned, np.uint8).reshape(320, 180)
    # The blue band (luma ~70) is now an edge column, not the top rows.
    band = min(image[:, :40].mean(), image[:, -40:].mean())
    assert band < 80 < image[:40].mean()


def test_decode_ignores_the_tag_and_matches_the_intrinsics(scan: Path) -> None:
    records = [json.loads(line) for line in (scan / "frames.jsonl").read_text().splitlines()]
    (planes,) = fp.decode(scan / "rgb.mov", [3], 320, 180, "yuvj420p")
    assert planes.index == 3
    assert planes.y.shape == (records[3]["imageHeight"], records[3]["imageWidth"]) == (180, 320)
    k = fp.normalized_k(records[3])
    # Square pixels: width / height = fy / fx in normalized intrinsics. Landscape.
    assert planes.y.shape[1] / planes.y.shape[0] == pytest.approx(k[1] / k[0])


def test_full_range_is_kept_and_video_range_would_clip(scan: Path) -> None:
    meta = video.probe(scan / "rgb.mov")
    colour = fp.colour_of(meta)
    assert colour.full and not colour.bt709
    means = region_means(decoded_rgb(scan, colour))
    for name, expected in (("blue", BLUE), ("red", RED), ("white", WHITE)):
        assert np.abs(means[name] - expected).max() < 6, (name, means[name])
    # The live bug: the same planes read as video range clip the near-white to 255.
    wrong = region_means(decoded_rgb(scan, fp.colour_of(meta, "video")))
    assert wrong["white"].min() > 254.5
    assert wrong["red"][0] > RED[0] + 10


def test_colour_rules() -> None:
    assert fp.colour_of(video.VideoMeta(color_range="tv")).full is False
    assert fp.colour_of(video.VideoMeta(color_range="pc")).full is True
    assert fp.colour_of(video.VideoMeta(pixel_format="yuvj420p", color_range="tv")).full
    untagged = fp.colour_of(video.VideoMeta())
    assert untagged.full and "ARKit" in untagged.reason
    assert fp.colour_of(video.VideoMeta(color_matrix="bt709")).bt709
    assert fp.colour_of(video.VideoMeta(color_range="pc"), "video").full is False
    with pytest.raises(ValueError, match="colour_range"):
        fp.Settings.from_params({"colour_range": "tv"})


def test_unsupported_pixel_format_is_refused(scan: Path) -> None:
    with pytest.raises(ValueError, match="unsupported pixel format"):
        list(fp.decode(scan / "rgb.mov", [0], 320, 180, "nv12"))


def test_windows_follow_the_live_spacing_and_never_overlap() -> None:
    records = [
        {
            "index": i,
            "timestamp": i / 15,
            "transform": np.eye(4).ravel().tolist(),
            "trackingState": "normal" if i != 7 else "limited:excessiveMotion",
            "depth": {"file": "x", "confidence": "y", "width": 1, "height": 1},
        }
        for i in range(40)
    ]
    for i, record in enumerate(records):
        transform = np.eye(4)
        transform[0, 3] = 0.06 * i
        record["transform"] = transform.ravel().tolist()
    picks = fp.windows(records, fp.Settings())
    flat = [i for window in picks for i in window]
    assert len(flat) == len(set(flat))
    assert 7 not in flat
    # 0.35 s at 15 fps is 6 frames, and 6 x 6 cm is past 18 cm: frames 0, 6, ..., 36.
    assert len(picks) == 7
    assert picks[0] == [0, 1, 2] and picks[1] == [4, 5, 6, 8, 9]
    # Standing still: one keyframe, however long.
    still = [dict(r, transform=np.eye(4).ravel().tolist()) for r in records]
    assert len(fp.windows(still, fp.Settings())) == 1


def test_depth_grid_never_spans_an_edge() -> None:
    z = np.full((192, 256), 2.0, np.float32)
    z[:, 100:] = 3.0
    z[0, 0] = np.nan
    valid = fp.valid_depth(z, np.full(z.shape, 2, np.uint8), 1)
    grid = fp.depth_grid(z, valid)
    assert grid.shape == (96, 128)
    assert grid[0, 0] == 0  # the NaN block
    assert grid[10, 10] == 2000 and grid[10, 60] == 3000
    assert grid[10, 49] == 2000 and grid[10, 50] == 3000  # 100 / 2 falls on a block edge
    low = fp.valid_depth(z, np.zeros(z.shape, np.uint8), 1)
    assert not fp.depth_grid(z, low).any()


def test_stage_writes_keyframes_and_tiles(scan: Path, tmp_path: Path) -> None:
    work = Workdir.create(tmp_path / "run")
    upload = work.input_path("upload")
    upload.mkdir()
    archive(scan, upload / "capture.hexcap")
    recipe = make_recipe(
        [{"id": "photo", "impl": "fullres_photo", "params": {"max_edge": 1920}}],
        inputs=["upload"],
    )
    execute(recipe, work, RunnerSet(cpu=LocalRunner()))
    out = work.stage_dir("photo") / "out" / fp.ARTIFACT
    document = json.loads((out / fp.DOCUMENT).read_text())
    assert document["schema"] == fp.SCHEMA
    assert document["decode"] == {"full": True, "bt709": False, "reason": "yuvj pixel format"}
    assert document["source"]["rotationDeg"] == -90
    keyframes = document["keyframes"]
    assert len(keyframes) == 5
    # The sharper (odd, textured) neighbour wins each window.
    assert all(entry["index"] % 2 for entry in keyframes)
    assert len(document["trajectory"]) == 30
    for entry in keyframes:
        blob = (out / entry["file"]).read_bytes()
        tag, w, h, *k = struct.unpack_from("<4sHH4f", blob)
        assert (tag, w, h) == (b"T2KF", 128, 96)
        assert k == pytest.approx(entry["k"], rel=1e-6)
        assert k[0] == pytest.approx(0.78) and k[2] == pytest.approx(0.5)
        depth = np.frombuffer(blob, "<u2", count=w * h, offset=24)
        assert (depth == 2000).all()
        jpeg = blob[24 + 2 * w * h :]
        assert fp.SENSOR_MARK in jpeg[:64]
        with Image.open(io.BytesIO(jpeg)) as image:
            assert image.size == (320, 180)
            means = region_means(np.asarray(image.convert("RGB")))
        assert np.abs(means["white"] - WHITE).max() < 6
        assert np.abs(means["blue"] - BLUE).max() < 8
        assert entry["pose"][3:] == pytest.approx([0, 0, 0, 1])
    (tile,) = document["tiles"]
    assert tile["frames"] == [e["index"] for e in keyframes]
    splat = unpack_spz((out / tile["file"]).read_bytes())
    # The wall is 2 m in front of the camera, which looks down -Z.
    assert np.abs(splat["z"] + 2).max() < 0.02
    # 2 cm cells over about 4 m x 1.44 m of wall: ~14,000 cells.
    assert len(splat["z"]) == tile["count"] > 10_000
    stats = document["stats"]
    assert stats["inputWidth"] == 320 and stats["outputWidth"] == 320
    assert stats["lumaAbove235"] > 0.2  # the near-white half, kept, not clipped
    assert stats["rgbClipped255"] < 0.01


def test_max_edge_halves_a_large_frame(tmp_path: Path) -> None:
    root = tmp_path / "bundle"
    make_scan(root, width=640, height=360, frames=4)
    capture = bundle.read_bundle(root)
    out = tmp_path / "out"
    out.mkdir()
    stats = fp.build(capture, out, fp.Settings(max_edge=320))
    assert (stats["outputWidth"], stats["outputHeight"]) == (320, 180)
    (entry,) = json.loads((out / fp.DOCUMENT).read_text())["keyframes"]
    blob = (out / entry["file"]).read_bytes()
    with Image.open(io.BytesIO(blob[24 + 2 * 128 * 96 :])) as image:
        assert image.size == (320, 180)


def test_frame_log_size_mismatch_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "bundle"
    make_scan(root, frames=2)
    capture = bundle.read_bundle(root)
    frames = [dict(f, imageWidth=180, imageHeight=320) for f in capture.frames]
    wrong = bundle.Bundle(root, capture.manifest, frames, [], None)
    with pytest.raises(ValueError, match="frame log says 180x320"):
        fp.build(wrong, tmp_path, fp.Settings())


def test_recipe_is_cpu_only() -> None:
    recipe = load_recipe(RECIPE)
    assert recipe.name == "photo-fullres"
    assert [stage.impl for stage in recipe.stages] == ["fullres_photo"]
    assert all(stage.gpu is None for stage in recipe.stages)
    fp.Settings.from_params(recipe.stages[0].params)


@pytest.mark.parametrize("transfer", ["arib-std-b67", "smpte2084"])
def test_hdr_is_tone_mapped_in_sensor_orientation(tmp_path: Path, transfer: str) -> None:
    root = tmp_path / "bundle"
    make_scan(root, frames=4)
    capture = bundle.read_bundle(root)
    source = root / "rgb.mov"
    # Keep the display matrix and encode a 10-bit BT.2020 HDR base layer.
    subprocess.run(
        [
            video.ffmpeg_exe(),
            "-loglevel",
            "error",
            "-noautorotate",
            "-i",
            str(source),
            "-c:v",
            "libx265",
            "-x265-params",
            "pools=1:frame-threads=1:log-level=error",
            "-pix_fmt",
            "yuv420p10le",
            "-color_range",
            "tv",
            "-colorspace",
            "bt2020nc",
            "-color_primaries",
            "bt2020",
            "-color_trc",
            transfer,
            str(tmp_path / "hdr.mov"),
        ],
        check=True,
    )
    (tmp_path / "hdr.mov").replace(source)
    meta = video.probe(source)
    assert meta.is_hdr and meta.pixel_format == "yuv420p10le"
    stats = fp.build(capture, tmp_path, fp.Settings())
    assert stats["colourBt709"] and not stats["colourFull"]
    assert "sRGB" in str(stats["colourReason"])
    document = json.loads((tmp_path / fp.DOCUMENT).read_text())
    (entry,) = document["keyframes"]
    blob = (tmp_path / entry["file"]).read_bytes()
    with Image.open(io.BytesIO(blob[24 + 2 * 128 * 96 :])) as image:
        assert image.size == (320, 180)
        means = region_means(np.asarray(image))
    assert means["blue"][2] > means["blue"][0]
    assert means["red"][0] > means["red"][2]


def test_no_usable_depth_cannot_replace_live_photos(tmp_path: Path) -> None:
    root = tmp_path / "bundle"
    make_scan(root, frames=4)
    for path in root.glob("*.u8"):
        path.write_bytes(bytes(path.stat().st_size))
    with pytest.raises(ValueError, match="usable depth"):
        fp.build(bundle.read_bundle(root), tmp_path, fp.Settings())


def test_tiles_are_flushed_while_decoding(
    scan: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = fp.decode

    def stream(*args: Any, **kwargs: Any) -> Iterator[fp.Planes]:
        yield from original(*args, **kwargs)
        # Only two frames of samples should ever need to be held in this build.
        assert len(list(tmp_path.glob("*.spz"))) == 2

    monkeypatch.setattr(fp, "decode", stream)
    stats = fp.build(bundle.read_bundle(scan), tmp_path, fp.Settings(tile_frames=2))
    assert stats["tiles"] == 3


def test_photos_stand_on_the_corrected_path_and_the_trajectory_on_the_phones(
    scan: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    capture = bundle.read_bundle(scan)
    asked: list[int] = []

    def find(records: list[dict[str, Any]], lidar: Any, names: list[str]) -> Any:
        assert all(f"{name}.depth" in lidar for name in names)
        asked.append(len(records))
        shift = np.array([0.0, 0.0, 0.5])
        times = (float(records[0]["timestamp"]), float(records[-1]["timestamp"]))
        return [(t, np.eye(3), shift) for t in times], {"corrected": True}

    monkeypatch.setattr("true_path.find", find)
    documents = []
    for name, on in (("phone", False), ("true", True)):
        out = tmp_path / name
        out.mkdir()
        fp.build(capture, out, fp.Settings(true_path=on))
        documents.append(json.loads((out / "photo.json").read_text()))
    phone, true = documents
    assert asked and phone["truePath"] is None and true["truePath"]["corrected"]
    assert true["trajectory"] == phone["trajectory"]
    for a, b in zip(phone["keyframes"], true["keyframes"], strict=True):
        assert np.allclose(np.subtract(b["pose"][:3], a["pose"][:3]), [0, 0, 0.5], atol=1e-6)
        assert a["bounds"][2] + 0.5 == pytest.approx(b["bounds"][2], abs=1e-3)
