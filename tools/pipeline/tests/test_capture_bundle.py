from __future__ import annotations

import io
import itertools
import json
import sqlite3
import subprocess
import tarfile
from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest

import arkit_ingest
import capture_bundle as bundle
import sfm
from contracts import StageContext


def frame(index: int = 0) -> dict[str, Any]:
    return {
        "index": index,
        "timestamp": index / 30,
        "transform": np.eye(4).ravel().tolist(),
        "intrinsics": [500, 0, 160, 0, 520, 120, 0, 0, 1],
        "imageWidth": 320,
        "imageHeight": 240,
        "trackingState": "normal",
        "depth": {
            "file": f"depth_{index}.f16",
            "confidence": f"depth_{index}.u8",
            "width": 2,
            "height": 1,
        },
    }


def make_bundle(
    root: Path,
    frames: list[dict[str, Any]] | None = None,
    locations: list[dict[str, Any]] | None = None,
    payloads: dict[str, bytes] | None = None,
) -> dict[str, Any]:
    root.mkdir()
    frames = frames or [frame()]
    (root / "rgb.mov").write_bytes(b"fake video; parser does not decode")
    (root / "frames.jsonl").write_text("".join(json.dumps(f) + "\n" for f in frames))
    for record in frames:
        (root / record["depth"]["file"]).write_bytes(np.array([1, 2], dtype="<f2").tobytes())
        (root / record["depth"]["confidence"]).write_bytes(bytes([1, 2]))
    if locations is not None:
        (root / "location.jsonl").write_text("".join(json.dumps(f) + "\n" for f in locations))
    for name, data in (payloads or {}).items():
        (root / name).write_bytes(data)
    manifest = {
        "version": 1,
        "format": "hex-capture",
        "device": "synthetic",
        "startedAt": "2026-01-01T00:00:00Z",
        "video": "rgb.mov",
        "frameLog": "frames.jsonl",
        "frameCount": len(frames),
        "depthFrameCount": len(frames),
        "smoothedDepthFrameCount": 0,
        "files": [{"path": p.name, "bytes": p.stat().st_size} for p in sorted(root.iterdir())],
    }
    if locations is not None:
        manifest["locationLog"] = "location.jsonl"
        valid = [fix for fix in locations if fix["horizontalAccuracyM"] > 0]
        manifest["location"] = (
            min(valid, key=lambda fix: fix["horizontalAccuracyM"]) if valid else None
        )
    (root / "manifest.json").write_text(json.dumps(manifest))
    return manifest


def archive(root: Path, target: Path) -> None:
    with tarfile.open(target, "w", format=tarfile.USTAR_FORMAT) as tar:
        for path in sorted(root.iterdir()):
            tar.add(path, arcname=path.name)


@pytest.mark.parametrize("angle", [0, np.pi / 2, np.pi, -0.7])
def test_pose_projection_inverse_and_quaternion(angle: float) -> None:
    c, s = np.cos(angle), np.sin(angle)
    transform = np.eye(4)
    transform[:3, :3] = [[c, 0, s], [0, 1, 0], [-s, 0, c]]
    transform[:3, 3] = [2, -3, 4]
    r, t = bundle.world_to_camera(transform)
    np.testing.assert_allclose(bundle.camera_to_world(r, t), transform, atol=1e-12)
    np.testing.assert_allclose(sfm.quat_to_matrix(bundle.quaternion(r).tolist()), r, atol=1e-12)
    camera_point = np.array([0.4, 0.3, -2])
    world_point = transform[:3, :3] @ camera_point + transform[:3, 3]
    colmap_point = r @ world_point + t
    np.testing.assert_allclose(colmap_point, [0.4, -0.3, 2], atol=1e-12)
    ar_pixel = [
        500 * camera_point[0] / -camera_point[2] + 160,
        520 * -camera_point[1] / -camera_point[2] + 120,
    ]
    colmap_pixel = [
        500 * colmap_point[0] / colmap_point[2] + 160,
        520 * colmap_point[1] / colmap_point[2] + 120,
    ]
    np.testing.assert_allclose(ar_pixel, colmap_pixel, atol=1e-10)
    np.testing.assert_allclose(-r.T @ t, transform[:3, 3], atol=1e-12)


def test_axis_flip_and_reject_reflection() -> None:
    r, t = bundle.world_to_camera(np.eye(4))
    np.testing.assert_array_equal(r, np.diag([1, -1, -1]))
    np.testing.assert_array_equal(t, np.zeros(3))
    reflection = np.eye(4)
    reflection[0, 0] = -1
    with pytest.raises(ValueError, match="proper rigid"):
        bundle.world_to_camera(reflection)


def test_bundle_round_trip(tmp_path: Path) -> None:
    source = tmp_path / "source"
    manifest = make_bundle(source, [frame(0), frame(1)])
    tar = tmp_path / "capture.hexcap"
    archive(source, tar)
    parsed = bundle.unpack(tar, tmp_path / "parsed")
    assert parsed.manifest == manifest
    assert parsed.frames == [frame(0), frame(1)]
    assert (parsed.directory / "depth_0.f16").read_bytes() == np.array(
        [1, 2], dtype="<f2"
    ).tobytes()


@pytest.fixture
def capture_info_bundle(tmp_path: Path) -> Path:
    source = tmp_path / "source"
    make_bundle(
        source,
        payloads={"capture-info.json": b'{"siteName":"Field scan","duration":18}'},
    )
    return source


def test_bundle_accepts_capture_info(capture_info_bundle: Path, tmp_path: Path) -> None:
    parsed = bundle.read_bundle(capture_info_bundle)
    assert parsed.manifest["frameCount"] == len(parsed.frames) == 1
    tar = tmp_path / "capture.hexcap"
    archive(capture_info_bundle, tar)
    assert bundle.unpack(tar, tmp_path / "parsed").manifest == parsed.manifest


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"[]", "capture-info.json must contain a JSON object"),
        (b"null", "capture-info.json must contain a JSON object"),
        (b'"details"', "capture-info.json must contain a JSON object"),
        (b"{", "capture-info.json must contain valid UTF-8 JSON"),
        (b"\xff", "capture-info.json must contain valid UTF-8 JSON"),
        (b'{"duration":NaN}', "capture-info.json must contain valid UTF-8 JSON"),
        (b" " * (64 * 1024 + 1), "capture-info.json exceeds 65536 byte limit"),
    ],
)
def test_bundle_rejects_invalid_capture_info(tmp_path: Path, data: bytes, message: str) -> None:
    source = tmp_path / "source"
    make_bundle(source, payloads={"capture-info.json": data})
    with pytest.raises(ValueError, match=message):
        bundle.read_bundle(source)


def test_capture_info_at_byte_limit(tmp_path: Path) -> None:
    source = tmp_path / "source"
    make_bundle(source, payloads={"capture-info.json": b"{}" + b" " * (64 * 1024 - 2)})
    assert len(bundle.read_bundle(source).frames) == 1


def test_capture_info_size_still_checked(capture_info_bundle: Path) -> None:
    with (capture_info_bundle / "capture-info.json").open("ab") as stream:
        stream.write(b" ")
    with pytest.raises(ValueError, match=r"file size/inventory mismatch: capture-info.json;"):
        bundle.read_bundle(capture_info_bundle)


@pytest.mark.parametrize("declared", [1, 3])
def test_mismatch_names_frame_counts(tmp_path: Path, declared: int) -> None:
    source = tmp_path / "source"
    manifest = make_bundle(source, [frame(0), frame(1)])
    manifest["frameCount"] = declared
    (source / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError) as error:
        bundle.read_bundle(source)
    assert str(error.value) == (
        f"capture bundle mismatch: frames.jsonl line count=2; manifest frameCount={declared}; "
        "inventory files not referenced=[]; referenced files missing from inventory=[]"
    )


def test_mismatch_lists_unreferenced_files(tmp_path: Path) -> None:
    source = tmp_path / "source"
    make_bundle(source, payloads={"z-orphan": b"z", "a-orphan": b"a"})
    with pytest.raises(ValueError) as error:
        bundle.read_bundle(source)
    assert str(error.value) == (
        "capture bundle mismatch: frames.jsonl line count=1; manifest frameCount=1; "
        'inventory files not referenced=["a-orphan", "z-orphan"]; '
        "referenced files missing from inventory=[]"
    )


def test_mismatch_truncates_filename_list(tmp_path: Path) -> None:
    source = tmp_path / "source"
    names = [f"orphan-{i:02}" for i in range(12)]
    make_bundle(source, payloads=dict.fromkeys(names, b"x"))
    with pytest.raises(ValueError) as error:
        bundle.read_bundle(source)
    assert f"inventory files not referenced={json.dumps(names[:10])} (+2 more);" in str(error.value)
    assert names[10] not in str(error.value)


@pytest.mark.parametrize("remove_from_disk", [False, True])
def test_mismatch_lists_missing_references(tmp_path: Path, remove_from_disk: bool) -> None:
    source = tmp_path / "source"
    manifest = make_bundle(source, locations=location_fixes())
    missing = {"depth_0.f16", "depth_0.u8", "location.jsonl"}
    manifest["files"] = [entry for entry in manifest["files"] if entry["path"] not in missing]
    if remove_from_disk:
        for name in missing:
            (source / name).unlink()
    (source / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError) as error:
        bundle.read_bundle(source)
    assert str(error.value) == (
        "capture bundle mismatch: frames.jsonl line count=1; manifest frameCount=1; "
        "inventory files not referenced=[]; "
        'referenced files missing from inventory=["depth_0.f16", "depth_0.u8", "location.jsonl"]'
    )


def test_mismatch_names_file_missing_from_disk(tmp_path: Path) -> None:
    source = tmp_path / "source"
    make_bundle(source)
    (source / "depth_0.f16").unlink()
    with pytest.raises(ValueError, match=r"inventoried file missing.*: depth_0\.f16"):
        bundle.read_bundle(source)


@pytest.mark.parametrize("name", ["rgb.mov", "frames.jsonl", "livesplat.ply"])
def test_mismatch_names_missing_top_level_reference(tmp_path: Path, name: str) -> None:
    source = tmp_path / "source"
    manifest = make_bundle(source)
    if name == "livesplat.ply":
        manifest["liveSplat"] = name
    else:
        manifest["files"] = [entry for entry in manifest["files"] if entry["path"] != name]
    (source / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError) as error:
        bundle.read_bundle(source)
    assert f'referenced files missing from inventory=["{name}"]' in str(error.value)


@pytest.mark.parametrize("name", ["rgb.mov", "frames.jsonl"])
def test_mismatch_names_empty_required_file(tmp_path: Path, name: str) -> None:
    source = tmp_path / "source"
    manifest = make_bundle(source)
    (source / name).write_bytes(b"")
    for entry in manifest["files"]:
        if entry["path"] == name:
            entry["bytes"] = 0
    (source / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError) as error:
        bundle.read_bundle(source)
    assert str(error.value) == f'required bundle files empty=["{name}"]'


@pytest.mark.parametrize("reuse", [False, True])
def test_depth_reference_diagnostic(tmp_path: Path, reuse: bool) -> None:
    source = tmp_path / "source"
    record = frame()
    if reuse:
        record["depth"]["confidence"] = record["depth"]["file"]
    else:
        record["depth"]["width"] = 3
    manifest = make_bundle(source)
    (source / "frames.jsonl").write_text(json.dumps(record) + "\n")
    for entry in manifest["files"]:
        entry["bytes"] = (source / entry["path"]).stat().st_size
    (source / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError) as error:
        bundle.read_bundle(source)
    assert str(error.value) == (
        "depth reference reused: depth_0.f16"
        if reuse
        else "depth reference wrong size: depth_0.f16; expected=6, inventoried=4"
    )


@pytest.mark.parametrize(
    "mutation",
    [
        "version",
        "count",
        "size",
        "path",
        "intrinsics",
        "index",
        "timestamp",
        "extra",
        "depth",
        "nan",
    ],
)
def test_malformed_bundle(tmp_path: Path, mutation: str) -> None:
    source = tmp_path / "source"
    manifest = make_bundle(source)
    if mutation == "version":
        manifest["version"] = 2
    elif mutation == "count":
        manifest["frameCount"] = 2
    elif mutation == "size":
        manifest["files"][0]["bytes"] += 1
    elif mutation == "path":
        manifest["files"][0]["path"] = "../outside"
    elif mutation == "extra":
        (source / "undeclared").write_bytes(b"extra")
    else:
        record = frame()
        if mutation == "intrinsics":
            record["intrinsics"] = [0] * 9
        elif mutation == "index":
            record["index"] = 1
        elif mutation == "timestamp":
            record["timestamp"] = 1
        elif mutation == "nan":
            record["transform"][0] = float("nan")
        elif mutation == "depth":
            record["depth"]["width"] = 3
        (source / "frames.jsonl").write_text(json.dumps(record) + "\n")
        for entry in manifest["files"]:
            entry["bytes"] = (source / entry["path"]).stat().st_size
    (source / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError):
        bundle.read_bundle(source)


@pytest.mark.parametrize(
    "kind", ["traversal", "absolute", "symlink", "hardlink", "duplicate", "directory"]
)
def test_archive_rejects_unsafe_members(tmp_path: Path, kind: str) -> None:
    path = tmp_path / "bad.hexcap"
    with tarfile.open(path, "w") as tar:
        entry = tarfile.TarInfo({"traversal": "../escape", "absolute": "/escape"}.get(kind, "file"))
        if kind == "symlink":
            entry.type = tarfile.SYMTYPE
            entry.linkname = "../escape"
        elif kind == "hardlink":
            entry.type = tarfile.LNKTYPE
            entry.linkname = "../escape"
        elif kind == "directory":
            entry.type = tarfile.DIRTYPE
        tar.addfile(entry, io.BytesIO())
        if kind == "duplicate":
            tar.addfile(entry, io.BytesIO())
    with pytest.raises(ValueError):
        bundle.unpack(path, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_seed_uses_database_image_ids_and_per_frame_calibration(tmp_path: Path) -> None:
    db_path = tmp_path / "colmap.db"
    with sqlite3.connect(db_path) as db:
        db.execute(
            "CREATE TABLE images (image_id INTEGER PRIMARY KEY, name TEXT, camera_id INTEGER)"
        )
        db.execute(
            "CREATE TABLE cameras (camera_id INTEGER PRIMARY KEY, model INTEGER, "
            "width INTEGER, height INTEGER, params BLOB, prior_focal_length INTEGER)"
        )
        db.execute("INSERT INTO images VALUES (17, 'frame_00000000.png', 1)")
        db.execute("INSERT INTO images VALUES (3, 'frame_00000001.png', 1)")
    records = [frame(0), frame(1)]
    records[1]["intrinsics"][0] = 600
    records[1]["transform"][3] = 2
    model = tmp_path / "model"
    arkit_ingest.seed_model(db_path, records, model)
    lines = (model / "images.txt").read_text().splitlines()
    assert lines[0].startswith("17 ") and lines[2].startswith("3 ")
    assert lines[1] == lines[3] == ""
    assert lines[2].split()[5:8] == ["-2.0", "0.0", "0.0"]
    with sqlite3.connect(db_path) as db:
        params = db.execute("SELECT params FROM cameras WHERE camera_id=3").fetchone()[0]
    np.testing.assert_array_equal(np.frombuffer(params, dtype="<f8"), [600, 520, 160, 120])


def normalized_bundle(
    tmp_path: Path, records: list[dict[str, Any]], impl: str = "ffmpeg_frames", **params: Any
) -> Path:
    from test_normalize import make_clip

    from conftest import make_recipe
    from executor import execute
    from runners import LocalRunner, RunnerSet
    from workdir import Workdir

    source = tmp_path / "source"
    make_bundle(source, records, locations=location_fixes())
    (source / "rgb.mov").unlink()
    make_clip(source / "rgb.mov", frames=len(records), fps=30)
    # make_clip creates stills beside its output; only archive the declared payload.
    import shutil

    shutil.rmtree(source / "stills")
    manifest = json.loads((source / "manifest.json").read_text())
    for entry in manifest["files"]:
        entry["bytes"] = (source / entry["path"]).stat().st_size
    (source / "manifest.json").write_text(json.dumps(manifest))
    work = Workdir.create(tmp_path / "run")
    upload = work.input_path("upload")
    upload.mkdir()
    archive(source, upload / "capture.hexcap")
    recipe = make_recipe(
        [
            {
                "id": "normalize",
                "impl": impl,
                "params": {"capture_bundle": True, **params},
            }
        ],
        inputs=["upload"],
    )
    execute(recipe, work, RunnerSet(cpu=LocalRunner()))
    return work.stage_dir("normalize") / "out"


def test_normalize_keeps_every_frame_at_native_size(tmp_path: Path) -> None:
    records = [frame(i) for i in range(4)]
    records[0]["trackingState"] = "limited:initializing"
    records[2]["trackingState"] = "limited:excessiveMotion"
    out = normalized_bundle(tmp_path, records)
    assert len(list((out / "frames").glob("*.png"))) == 4
    source_meta = json.loads((out / "source_meta.json").read_text())
    frames_meta = json.loads((out / "frames_meta.json").read_text())
    assert source_meta["location"] == {
        "lat": 37.002,
        "lon": -122,
        "altitudeM": 102,
        "accuracyM": 5,
        "source": "capture-bundle-corelocation",
    }
    assert frames_meta["arkit"] == records
    assert frames_meta["locations"] == location_fixes()
    assert len(frames_meta["frames"]) == 4
    # Exercise the actual georeference readers, including the historical altitude key.
    from types import SimpleNamespace

    import stages

    ctx = cast(
        StageContext, SimpleNamespace(has_input=lambda _: True, input=lambda name: out / name)
    )
    assert stages._sole_location(ctx, ()) == (37.002, -122, 102)
    assert stages._video_location_accuracy(ctx) == 5


def test_phone_frames_also_saves_the_lidar_of_each_kept_frame(tmp_path: Path) -> None:
    records = [frame(i) for i in range(4)]
    out = normalized_bundle(tmp_path, records, impl="phone_frames")
    names = [f["name"] for f in json.loads((out / "frames_meta.json").read_text())["frames"]]
    with_depth = {
        Path(name).stem
        for name, record in zip(names, records, strict=True)
        if isinstance(record.get("depth"), dict)
    }
    assert with_depth
    with np.load(out / "lidar.npz") as lidar:
        assert {key.split(".")[0] for key in lidar.files} == with_depth
        one = sorted(with_depth)[0]
        assert lidar[f"{one}.depth"].shape == lidar[f"{one}.confidence"].shape


def test_a_corrected_path_reaches_every_reader_of_the_frame_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import true_path

    records = [moving(i, 0.1 * i) for i in range(16)]
    last = records[-1]["timestamp"] - records[0]["timestamp"]
    still, along = np.eye(3), np.array([1.0, 0.0, 0.0])
    # The world shifts steadily by a metre from the first frame to the last.
    changes = [(0.0, still, 0 * along), (last, still, along)]
    report = {"corrected": True, "reason": None}
    monkeypatch.setattr(true_path, "find", lambda rows, lidar, names: (changes, report))
    out = normalized_bundle(
        tmp_path, records, impl="phone_frames", true_path=True, lidar_between=True, max_frames=10
    )
    meta = json.loads((out / "frames_meta.json").read_text())
    now = np.array([row["transform"][3] for row in meta["arkit"]])
    phone = np.array([row["phoneTransform"][3] for row in meta["arkit"]])
    times = np.array([row["timestamp"] for row in meta["arkit"]])
    assert len(now) == 10
    np.testing.assert_allclose(now - phone, times / last, atol=1e-6)
    with np.load(out / "lidar.npz") as lidar:
        moves = [lidar[key] for key in lidar.files if key.endswith(".move")]
    # The frames in between moved with their neighbours: 1/15 m more per frame than told.
    assert moves
    for move in moves:
        assert np.abs(move[:, 3]).max() == pytest.approx(0.1 + 1 / 15, rel=0.05)


def moving(index: int, x: float, yaw_deg: float = 0.0) -> dict[str, Any]:
    record = frame(index)
    angle = np.radians(yaw_deg)
    transform = np.eye(4)
    transform[:3, :3] = [
        [np.cos(angle), 0, np.sin(angle)],
        [0, 1, 0],
        [-np.sin(angle), 0, np.cos(angle)],
    ]
    transform[0, 3] = x
    record["transform"] = transform.ravel().tolist()
    return record


def test_mesh_selection_gates_motion_then_thins_evenly() -> None:
    # 0.01 m a frame: the 0.05 m gate keeps every fifth; untracked frames never count.
    records = [moving(i, 0.01 * i) for i in range(200)]
    records[5]["trackingState"] = "limited:excessiveMotion"
    gated = arkit_ingest.select_frames(records, 1000, min_move_m=0.05)
    assert gated[:3] == [0, 6, 11] and 5 not in gated
    thinned = arkit_ingest.select_frames(records, 12, min_move_m=0.05)
    assert len(thinned) == 12 and thinned[0] == 0 and thinned[-1] == gated[-1]
    # A turn on the spot is new evidence even without moving.
    turning = [moving(i, 0.0, 2.0 * i) for i in range(30)]
    assert arkit_ingest.select_frames(turning, 100, min_move_m=0.05, min_turn_deg=5.0)[:3] == [
        0,
        3,
        6,
    ]
    with pytest.raises(ValueError, match="at least"):
        arkit_ingest.select_frames(records, 3)


def test_mesh_selection_keeps_cameras_that_see_the_focus() -> None:
    # Cameras on the x axis looking down -Z; the focus sits 1 m in front of x = 2.
    records = [moving(i, 0.1 * i) for i in range(60)]
    focus = arkit_ingest.focus_of({"center": [2.0, 0.0, -1.0], "radiusM": 0.5})
    kept = arkit_ingest.select_frames(records, 100, focus=focus, reach_m=0.7)
    positions = [0.1 * i for i in kept]
    assert positions and all(abs(x - 2.0) < 1.0 for x in positions)
    # A camera turned away (looking +Z) does not see it.
    away = [moving(i, 2.0, 180.0) for i in range(20)]
    with pytest.raises(ValueError, match="see the focus"):
        arkit_ingest.select_frames(away, 100, focus=focus, reach_m=0.7)
    for bad in ({"center": [0, 0], "radiusM": 1}, {"center": [0, 0, 0], "radiusM": 0}, [1]):
        with pytest.raises(ValueError, match="focus"):
            arkit_ingest.focus_of(bad)


def test_bounded_normalize_decodes_only_the_selected_frames(tmp_path: Path) -> None:
    records = [moving(i, 0.03 * i) for i in range(24)]
    out = normalized_bundle(tmp_path, records, max_frames=10, min_move_m=0.05)
    names = sorted(p.name for p in (out / "frames").glob("*.png"))
    assert len(names) == 10 and names[0] == "frame_00000000.png"
    meta = json.loads((out / "frames_meta.json").read_text())
    log = meta["arkit"]
    assert [r["index"] for r in log] == list(range(10))
    assert log[0]["timestamp"] == 0 and all(
        b["timestamp"] > a["timestamp"] for a, b in itertools.pairwise(log)
    )
    chosen = arkit_ingest.select_frames(records, 10, min_move_m=0.05)
    assert [r["transform"] for r in log] == [records[i]["transform"] for i in chosen]
    previous = -1.0
    for index, record in enumerate(log):
        previous = bundle.validate_frame(record, index, previous)
    # The decoded frames are the chosen ones: the clip's frames differ from each other.
    from PIL import Image

    first = np.asarray(Image.open(out / "frames" / names[1]))
    (tmp_path / "all").mkdir()
    reference = normalized_bundle(tmp_path / "all", records)
    assert np.array_equal(
        first, np.asarray(Image.open(reference / "frames" / f"frame_{chosen[1]:08d}.png"))
    )
    source = json.loads((out / "source_meta.json").read_text())
    assert source["selection"] == "10/24"


def test_placement_keeps_arkit_metres_and_gravity(tmp_path: Path) -> None:
    from typing import cast

    import stages
    from contracts import StageContext

    class Defaults:
        def param(self, name: str, default: object = None) -> object:
            return default

    (tmp_path / "poses.json").write_text(json.dumps({"source": "hex-capture-v1"}))
    placed = stages._frame_from_poses(cast(StageContext, Defaults()), tmp_path, estimate_scale=True)
    assert placed["scale"] == 1.0
    assert placed["scaleSource"] == "arkit"
    assert placed["scaleEstimate"] is None
    np.testing.assert_allclose(np.asarray(placed["rotation"]) @ [0, 1, 0], [0, 0, 1], atol=1e-12)


def pose_context(tmp_path: Path, records: list[dict[str, Any]], **params: Any) -> Any:
    from types import SimpleNamespace

    (tmp_path / "frames_meta.json").write_text(
        json.dumps({"format": "hex-capture-v1", "arkit": records})
    )
    (tmp_path / "frames").mkdir()
    (tmp_path / "poses").mkdir()
    return SimpleNamespace(
        work_dir=tmp_path,
        input=lambda name: tmp_path / name,
        output=lambda name: tmp_path / name,
        param=lambda name, default=None: params.get(name, default),
    )


@pytest.mark.parametrize("minimum,normal,needed", [(10, 3, 10), (0, 1, 2)])
def test_pose_requires_enough_normal_frames(
    tmp_path: Path, minimum: int, normal: int, needed: int
) -> None:
    records = [frame(i) for i in range(normal + 2)]
    for record in records[:2]:
        record["trackingState"] = "limited:initializing"
    ctx = pose_context(tmp_path, records, min_tracked_frames=minimum)
    with pytest.raises(
        ValueError,
        match=(
            f"capture bundle has {normal} of {normal + 2} frames with normal "
            f"ARKit tracking; at least {needed} are needed"
        ),
    ):
        arkit_ingest.pose(ctx)


@pytest.mark.parametrize("process_error", [False, True])
@pytest.mark.parametrize("refinement", [False, True])
@pytest.mark.parametrize("phone_like", [False, True])
def test_pose_excludes_limited_frames_from_database_and_seed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    phone_like: bool,
    refinement: bool,
    process_error: bool,
) -> None:
    from types import SimpleNamespace

    records = [frame(i) for i in range(13)]
    records[0]["trackingState"] = records[1]["trackingState"] = "limited:initializing"
    records[7]["trackingState"] = "limited:excessiveMotion"
    if phone_like:
        records = phone_frames()
        out = normalized_bundle(tmp_path, records)
        assert len(list((out / "frames").glob("*.png"))) == len(records)
        # Preserve original observations, including degenerate untracked transforms.
        assert json.loads((out / "frames_meta.json").read_text())["arkit"] == records
        records = json.loads((out / "frames_meta.json").read_text())["arkit"]
    normal = [f for f in records if f["trackingState"] == "normal"]
    names = [f"frame_{f['index']:08d}.png" for f in normal]
    ctx = pose_context(tmp_path, records, arkit_refine=refinement)
    if phone_like:
        ctx.input = lambda name: out / name
    commands = []

    def run(argv: list[str]) -> None:
        commands.append(argv)
        if argv[1] == "feature_extractor":
            selected = Path(argv[argv.index("--image_list_path") + 1]).read_text().splitlines()
            assert selected == names
            with sqlite3.connect(tmp_path / "arkit.db") as db:
                db.execute(
                    "CREATE TABLE images (image_id INTEGER PRIMARY KEY, "
                    "name TEXT, camera_id INTEGER)"
                )
                db.execute(
                    "CREATE TABLE cameras (camera_id INTEGER PRIMARY KEY, model INTEGER, "
                    "width INTEGER, height INTEGER, params BLOB, prior_focal_length INTEGER)"
                )
                db.executemany(
                    "INSERT INTO images VALUES (?, ?, 1)",
                    [(100 + i, name) for i, name in enumerate(selected)],
                )
        elif "--report" in argv:
            if process_error:
                raise subprocess.CalledProcessError(1, argv)
            Path(argv[argv.index("--report") + 1]).write_text(
                json.dumps(
                    {"status": "fallback", "fallbackReason": "pose correction exceeds bound"}
                )
            )
        elif argv[1] == "point_triangulator":
            seed = (tmp_path / "arkit-seed" / "images.txt").read_text().splitlines()[::2]
            assert [line.split()[-1] for line in seed] == names

    ctx.run = run
    monkeypatch.setattr(sfm, "colmap_exe", lambda: "colmap-stand-in")
    images = []
    for record in normal:
        transform = np.array(record["transform"]).reshape(4, 4)
        rotation = transform[:3, :3]
        if phone_like:
            error = np.max(np.abs(rotation.T @ rotation - np.eye(3)))
            assert 1e-6 < error < 1.1e-4
        u, _, vt = np.linalg.svd(rotation)
        corrected = u @ vt
        assert np.linalg.det(corrected) > 0
        r = np.diag([1, -1, -1]) @ corrected.T
        t = -r @ transform[:3, 3]
        images.append(SimpleNamespace(rotation=r, tvec=t, to_dict=lambda: {}))
    model = SimpleNamespace(
        registered=10,
        points3d=1,
        mean_reprojection_error=1.5,
        cameras=[],
        images=images,
        by_name=lambda: dict(zip(names, images, strict=True)),
    )
    monkeypatch.setattr(sfm, "read_model", lambda _: model)
    outcome = arkit_ingest.pose(ctx)
    seed_lines = (tmp_path / "arkit-seed" / "images.txt").read_text().splitlines()[::2]
    for line, expected in zip(seed_lines, images, strict=True):
        values = [float(v) for v in line.split()[1:8]]
        np.testing.assert_allclose(sfm.quat_to_matrix(values[:4]), expected.rotation, atol=1e-12)
        np.testing.assert_allclose(values[4:], expected.tvec, atol=1e-12)
    report = json.loads((tmp_path / "poses" / "poses.json").read_text())
    assert report["tracking"] == {
        "total": len(records),
        "normal": 10,
        "excluded": 4 if phone_like else 3,
        "excludedByState": (
            {"notAvailable": 3, "limited:initializing": 1}
            if phone_like
            else {"limited:initializing": 2, "limited:excessiveMotion": 1}
        ),
    }
    assert outcome.metrics["excluded"] == (4 if phone_like else 3)
    excluded_counts = outcome.metrics["excludedByState"]
    assert isinstance(excluded_counts, str)
    assert json.loads(excluded_counts) == report["tracking"]["excludedByState"]
    assert len(commands) == (4 if refinement else 3)
    assert report["refinement"]["status"] == ("fallback" if refinement else "disabled")
    if refinement:
        reason = "exit status" if process_error else "exceeds"
        assert reason in report["refinement"]["fallbackReason"]


def phone_frames() -> list[dict[str, Any]]:
    """Synthetic float32 poses with prescribed drift, plus tracking startup records."""
    records = [frame(i) for i in range(14)]
    for i, record in enumerate(records):
        c, s = np.cos(i * 0.13), np.sin(i * 0.13)
        transform = np.eye(4)
        rotation = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
        # Model accumulated float32 drift, not just one cast of an exact rotation.
        drift = np.geomspace(1e-6, 5e-5, len(records))[i]
        rotation[0] *= 1 + drift
        rotation[1, 2] += drift / 2
        transform[:3, :3] = rotation
        transform[:3, 3] = [i * 0.03, 1.7, -2]
        transform[3, 0] = 2e-7
        record["transform"] = transform.astype(np.float32).astype(np.float64).ravel().tolist()
    for i, transform in enumerate((np.eye(4), np.zeros((4, 4)), np.diag([0, 1, 0, 1]))):
        records[i]["trackingState"] = "notAvailable"
        records[i]["transform"] = transform.ravel().tolist()
    records[3]["trackingState"] = "limited:initializing"
    records[3]["transform"] = np.zeros((4, 4)).ravel().tolist()
    return records


@pytest.mark.parametrize("kind", ["scale", "shear", "reflection", "last-row", "nan"])
def test_normal_pose_rejection_names_frame_and_measurement(tmp_path: Path, kind: str) -> None:
    records = [frame(i) for i in range(3)]
    transform = np.eye(4)
    if kind == "scale":
        transform[0, 0] = 1.1
    elif kind == "shear":
        transform[0, 1] = 0.02
    elif kind == "reflection":
        transform[0, 0] = -1
    elif kind == "last-row":
        transform[3, 0] = 2e-6
    else:
        transform[0, 0] = np.nan
    records[2]["transform"] = transform.ravel().tolist()
    source = tmp_path / "source"
    make_bundle(source, records)
    with pytest.raises(ValueError, match=r"proper rigid transform.*frame 2.*error="):
        bundle.read_bundle(source)


@pytest.mark.parametrize("field,bound", [("rotation", 1e-3), ("last-row", 1e-6)])
@pytest.mark.parametrize("factor,accepted", [(0.999, True), (1.001, False)])
def test_pose_precision_policy_boundary(
    field: str, bound: float, factor: float, accepted: bool
) -> None:
    transform = np.eye(4)
    transform[:3, 3] = [1, -2, 3]
    if field == "rotation":
        transform[0, 0] = np.sqrt(1 + factor * bound)
    else:
        transform[3, 0] = factor * bound
    if not accepted:
        with pytest.raises(ValueError, match="proper rigid"):
            bundle.world_to_camera(transform)
        return
    r, t = bundle.world_to_camera(transform)
    np.testing.assert_allclose(r @ r.T, np.eye(3), atol=1e-12)
    assert np.linalg.det(r) == pytest.approx(1)
    np.testing.assert_allclose(-r.T @ t, transform[:3, 3], atol=1e-12)


@pytest.mark.parametrize("state", ["notAvailable", "limited:initializing"])
@pytest.mark.parametrize("transform", [[0.0] * 15, [float("inf")] * 16])
def test_untracked_pose_still_requires_finite_4x4(
    tmp_path: Path, state: str, transform: list[float]
) -> None:
    record = frame()
    record.update(trackingState=state, transform=transform)
    source = tmp_path / "source"
    make_bundle(source, [record])
    with pytest.raises(ValueError):
        bundle.read_bundle(source)


def location_fixes() -> list[dict[str, Any]]:
    return [
        {
            "timestamp": 1800000000 + i,
            "lat": 37 + i / 1000,
            "lon": -122,
            "altitudeM": 100 + i,
            "horizontalAccuracyM": accuracy,
            "verticalAccuracyM": 10,
        }
        for i, accuracy in enumerate([-1, 20, 5, 5])
    ]


@pytest.mark.parametrize("vertical", [10, -1])
def test_bundle_location_round_trip(tmp_path: Path, vertical: int) -> None:
    fixes = location_fixes()
    fixes[2]["verticalAccuracyM"] = vertical
    source = tmp_path / "source"
    make_bundle(source, locations=fixes)
    tar = tmp_path / "capture.hexcap"
    archive(source, tar)
    parsed = bundle.unpack(tar, tmp_path / "out")
    assert parsed.locations == fixes
    assert parsed.location == {
        "lat": 37.002,
        "lon": -122,
        "altitudeM": 102 if vertical >= 0 else None,
        "accuracyM": 5,
        "source": "capture-bundle-corelocation",
    }


@pytest.mark.parametrize("mutation", ["latitude", "nan", "summary", "missing-log", "log-path"])
def test_bundle_rejects_invalid_locations(tmp_path: Path, mutation: str) -> None:
    fixes = location_fixes()
    if mutation == "latitude":
        fixes[0]["lat"] = 91
    elif mutation == "nan":
        fixes[0]["timestamp"] = float("nan")
    source = tmp_path / "source"
    manifest = make_bundle(source, locations=fixes)
    if mutation == "summary":
        manifest["location"] = fixes[1]
    elif mutation == "missing-log":
        del manifest["locationLog"]
    elif mutation == "log-path":
        manifest["locationLog"] = "../location.jsonl"
    (source / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError):
        bundle.read_bundle(source)


def test_no_usable_bundle_location(tmp_path: Path) -> None:
    source = tmp_path / "source"
    make_bundle(source, locations=location_fixes()[:1])
    parsed = bundle.read_bundle(source)
    assert parsed.locations == location_fixes()[:1]
    assert parsed.location is None


def test_optional_live_splat_is_inventoried_validated_and_not_a_frame(tmp_path: Path) -> None:
    root = tmp_path / "bundle"
    manifest = make_bundle(root)
    names = [
        "x",
        "y",
        "z",
        "nx",
        "ny",
        "nz",
        "f_dc_0",
        "f_dc_1",
        "f_dc_2",
        "opacity",
        "scale_0",
        "scale_1",
        "scale_2",
        "rot_0",
        "rot_1",
        "rot_2",
        "rot_3",
    ]
    ply = (
        "ply\nformat binary_little_endian 1.0\nelement vertex 0\n"
        + "".join("property float " + name + "\n" for name in names)
        + "end_header\n"
    ).encode()
    (root / "livesplat.ply").write_bytes(ply)
    manifest["files"].append({"path": "livesplat.ply", "bytes": len(ply)})
    manifest["liveSplat"] = "livesplat.ply"
    (root / "manifest.json").write_text(json.dumps(manifest))
    parsed = bundle.read_bundle(root)
    assert len(parsed.frames) == 1 and parsed.manifest["liveSplat"] == "livesplat.ply"
    # An inventoried arbitrary payload or an unreferenced PLY still fails closed.
    (root / "livesplat.ply").write_bytes(b"x" * len(ply))
    with pytest.raises(ValueError, match="header"):
        bundle.read_bundle(root)
    (root / "livesplat.ply").write_bytes(ply)
    del manifest["liveSplat"]
    (root / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="referenced"):
        bundle.read_bundle(root)


@pytest.mark.parametrize("video", [False, True])
def test_model_bundle(tmp_path: Path, video: bool) -> None:
    from PIL import Image

    root = tmp_path / "scan"
    data = io.BytesIO()
    Image.new("RGB", (320, 240)).save(data, format="JPEG")
    still = frame()
    del still["depth"]
    still.update(timestamp=0.3, exposureDurationS=0.001)
    row = {"file": "still_00000000.jpg", "frame": still, "blurPixels": 1.9}
    manifest = make_bundle(
        root,
        payloads={
            str(row["file"]): data.getvalue(),
            "stills.json": json.dumps([row]).encode(),
            "session.jsonl": b'{"version":1}\n',
            "session.bin": b"",
            "shutters.bin": b"rejected still",
        },
    )
    manifest.update(version=2, mode="model", stillLog="stills.json")
    if not video:
        del manifest["video"]
        (root / "rgb.mov").unlink()
        manifest["files"] = [e for e in manifest["files"] if e["path"] != "rgb.mov"]
    (root / "manifest.json").write_text(json.dumps(manifest))
    assert bundle.read_bundle(root).stills == (row,)
    row["blurPixels"] = 2.0
    (root / "stills.json").write_text(json.dumps([row]))
    with pytest.raises(ValueError, match="still metadata"):
        bundle.read_bundle(root)


@pytest.mark.parametrize("area", [False, True])
def test_model_archive_to_pose_inputs(tmp_path: Path, area: bool) -> None:
    from PIL import Image

    from conftest import make_recipe
    from executor import execute
    from runners import LocalRunner, RunnerSet
    from workdir import Workdir

    source = tmp_path / "capture"
    payloads = {"mesh.ply": b"opaque lidar snapshot"}
    rows: list[dict[str, Any]] = []
    for i in range(11):
        still = frame(i)
        del still["depth"]
        still.update(timestamp=i + 0.25, exposureDurationS=0.002)
        name = f"still_{i:08d}.jpg"
        rows.append({"file": name, "frame": still, "blurPixels": 1})
        photo = io.BytesIO()
        Image.new("RGB", (320, 240), (i * 20, 0, 0)).save(photo, format="JPEG")
        payloads[name] = photo.getvalue()
    if area:
        members = []
        for i, row in enumerate(rows):
            original = f"area_{i:08d}.bin"
            payloads[original] = b"heic"
            members.append({"file": original, "bytes": 4, "path": f"images/{i}.HEIC"})
            row.pop("blurPixels")
            row["frame"].pop("exposureDurationS")
            row["frame"]["timestamp"] = i
            row["original"] = original
        payloads["area_00000011.bin"] = b"state"
        members.append({"file": "area_00000011.bin", "bytes": 5, "path": "checkpoints/run/a"})
        payloads["area.json"] = json.dumps({"version": 1, "members": members}).encode()
        payloads["session.jsonl"] = b"{}\n"
        payloads["session.bin"] = b""
    payloads["stills.json"] = json.dumps(rows).encode()
    manifest = make_bundle(source, payloads=payloads)
    (source / "rgb.mov").unlink()
    del manifest["video"]
    manifest.update(version=2, mode="model", stillLog="stills.json")
    if area:
        for name in ("depth_0.f16", "depth_0.u8"):
            (source / name).unlink()
        (source / "frames.jsonl").write_text("".join(json.dumps(r["frame"]) + "\n" for r in rows))
        manifest.update(engine="area", frameCount=len(rows), depthFrameCount=0)
        manifest["files"] = [
            {"path": p.name, "bytes": p.stat().st_size}
            for p in source.iterdir()
            if p.name != "manifest.json"
        ]
    manifest["files"] = [f for f in manifest["files"] if f["path"] != "rgb.mov"]
    (source / "manifest.json").write_text(json.dumps(manifest))
    if area:
        area_index = source / "area.json"
        for bad in (b"images/../abc", b"images/0.HEIC"):
            area_index.write_bytes(payloads["area.json"].replace(b"images/1.HEIC", bad))
            with pytest.raises(ValueError, match="area path"):
                bundle.read_bundle(source)
        area_index.write_bytes(payloads["area.json"])
        still_log = source / "stills.json"
        still_log.write_bytes(payloads["stills.json"].replace(b"area_00000001", b"area_00000000"))
        with pytest.raises(ValueError, match="area derivative"):
            bundle.read_bundle(source)
        still_log.write_bytes(payloads["stills.json"])
    work = Workdir.create(tmp_path / "run")
    upload = work.input_path("upload")
    upload.mkdir()
    archive(source, upload / "capture.hexcap")
    recipe = make_recipe([{"id": "normalize", "impl": "model_stills"}], inputs=["upload"])
    execute(recipe, work, RunnerSet(cpu=LocalRunner()))
    out = work.stage_dir("normalize") / "out"
    assert (out / "holdout/still_00000005.jpg").read_bytes() == payloads["still_00000005.jpg"]
    assert (out / "frames/frame_00000005.jpg").read_bytes() == payloads["still_00000006.jpg"]
    meta = json.loads((out / "frames_meta.json").read_text())
    assert meta["format"] == "hex-capture-v2"
    assert len(meta["arkit"]) == 10
    previous = -1.0
    for index, record in enumerate(meta["arkit"]):
        previous = bundle.validate_frame(record, index, previous)


def test_session_journal_is_a_bounded_pair(tmp_path: Path) -> None:
    root = tmp_path / "journal"
    make_bundle(root, payloads={"session.jsonl": b'{"version":1}\n', "session.bin": b""})
    assert bundle.read_bundle(root).frames
    half = tmp_path / "half"
    make_bundle(half, payloads={"session.bin": b"x"})
    with pytest.raises(ValueError, match="session journal"):
        bundle.read_bundle(half)


@pytest.mark.parametrize("suffix", ["f16", "f32", "f32z"])
def test_depth_formats_in_inventory_and_photo_reader(tmp_path: Path, suffix: str) -> None:
    import fullres_photo
    from scripts import bench_depth

    row = frame()
    ref = row["depth"]
    ref.update(width=3, height=3, file=f"depth.{suffix}", confidence="depth.u8")
    if suffix == "f32z":
        ref["confidence"] += "z"
        payloads = bench_depth.golden()
        for name, data in payloads.items():
            assert (bench_depth.GOLDEN / name).read_bytes() == data
    else:
        raw = np.array(bench_depth.BITS, dtype="<u4")
        data = np.arange(9, dtype="<f2").tobytes() if suffix == "f16" else raw.tobytes()
        payloads = {ref["file"]: data, ref["confidence"]: bench_depth.MASK}
    directory = tmp_path / "capture"
    make_bundle(directory, [row], payloads=payloads)
    parsed = bundle.read_bundle(directory)
    z, c = fullres_photo.read_depth(directory, parsed.frames[0]["depth"])
    assert z.dtype == np.float32 and z.shape == c.shape == (3, 3)
    assert c.tobytes() == bench_depth.MASK
    if suffix == "f16":
        assert z.ravel().tolist() == list(range(9))
    else:
        assert tuple(z.view("<u4").ravel()) == bench_depth.BITS


@pytest.mark.parametrize(
    "bad", ["magic", "version", "type", "shuffle", "shape", "short", "trailing", "large", "mask"]
)
def test_bad_depth_rejected_even_if_inventory_size_matches(tmp_path: Path, bad: str) -> None:
    from scripts import bench_depth

    row = frame()
    row["depth"].update(width=3, height=3, file="depth.f32z", confidence="depth.u8z")
    files = bench_depth.golden()
    data = bytearray(files["depth.f32z"])
    if bad == "short":
        data.pop()
    elif bad == "trailing":
        data.append(0)
    elif bad == "large":
        data[:] = bench_depth.encode(bytes(10000), 3, 3)
    elif bad == "mask":
        files["depth.u8z"] = files["depth.u8z"][:-1]
    else:
        data[{"magic": 0, "version": 4, "type": 5, "shuffle": 6, "shape": 8}[bad]] ^= 1
    files["depth.f32z"] = bytes(data)
    directory = tmp_path / "capture"
    make_bundle(directory, [row], payloads=files)
    with pytest.raises(ValueError, match="depth"):
        bundle.read_bundle(directory)


def said(observations: int, off: float | None, error: float = 1.2, status: str = "accepted") -> Any:
    return {"observations": observations, "off": off, "error": error, "status": status}


@pytest.mark.parametrize(
    ("true", "phone", "corrected"),
    [
        (said(294_861, 0.01, 1.17), said(308_523, 0.12, 1.20), True),  # a real doubled room
        (said(100, 0.40), said(100, 0.01), False),  # a moving wall stretched the path
        (said(60, 0.01), said(100, 0.02), False),  # shaken cameras lose their matches
        (said(100, 0.01, 1.5), said(100, 0.02), False),  # or keep them less sharply
        (said(90, None), said(100, None), True),
        (said(23_568, 0.03, 1.17), said(42_957, 0.23, 1.13), True),  # the phone's size is wrong
        (said(23_568, 0.11, 1.17), said(42_957, 0.23, 1.13), False),  # neither is right
        (said(23_568, 0.03, 1.17), said(42_957, 0.06, 1.13), False),  # both nearly are
        (said(3_000, 0.03, 1.17), said(42_957, 0.23, 1.13), False),  # hardly anything matched
        (said(100, 0.01, status="fallback"), said(100, 0.12), False),
        (said(100, 0.01), {"status": "failed"}, True),
        ({"status": "failed"}, said(100, 0.12), False),
    ],
)
def test_the_photos_can_refuse_a_corrected_path(true: Any, phone: Any, corrected: bool) -> None:
    assert arkit_ingest._borne_out(true, phone) is corrected


@pytest.mark.parametrize(
    ("true", "phone", "again"),
    [
        (said(100, 0.01), said(100, 0.26), False),  # it won and is right: nothing more to do
        (said(100, 0.15), said(100, 0.31), True),  # it won, still 15% off
        (said(60, 0.11), said(100, 0.25), True),  # it lost to a path of the wrong size
        (said(60, 0.11), said(100, 0.03), False),  # the phone's own path is good
        (said(100, 0.40, status="fallback"), said(100, 0.03), True),
        (said(100, None), said(100, None), False),
        ({"status": "failed"}, said(100, 0.25), False),
        (said(100, 0.15, status="disabled"), said(100, 0.31), False),
    ],
)
def test_the_corrected_path_is_held_when_it_may_help(true: Any, phone: Any, again: bool) -> None:
    assert arkit_ingest._worth_holding(true, phone) is again


def test_a_failed_path_correction_leaves_the_phones_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import true_path

    def broken(*_: Any) -> Any:
        raise np.linalg.LinAlgError("singular")

    monkeypatch.setattr(true_path, "find", broken)
    records = [moving(i, 0.1 * i) for i in range(16)]
    out = normalized_bundle(
        tmp_path, records, impl="phone_frames", true_path=True, lidar_between=True, max_frames=10
    )
    meta = json.loads((out / "frames_meta.json").read_text())
    assert len(meta["arkit"]) == 10 and "phoneTransform" not in meta["arkit"][0]


@pytest.mark.parametrize(
    "wrong", [None, "matches", "crash", "refused", "refused twice", "size", "won"]
)
def test_the_pose_step_refines_both_paths_and_keeps_the_one_the_photos_bear_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wrong: str | None
) -> None:
    from types import SimpleNamespace

    import arkit_refine

    records = [
        {**moving(i, 0.2 * i), "phoneTransform": moving(i, 0.1 * i)["transform"]} for i in range(12)
    ]
    for record in records:
        record["trackingState"] = "normal"
    ctx = pose_context(tmp_path, records)
    with (tmp_path / "lidar.npz").open("wb") as handle:
        np.savez(handle, none=np.zeros(1))
    ctx.has_input = lambda name: (tmp_path / name).exists()
    ctx.log = lambda _: None

    def run(argv: Any) -> None:
        (tmp_path / "arkit.db").touch()

    tries: list[tuple[bool, bool]] = []

    def refined(ctx: Any, rows: Any, out: Path, *_: Any, held: bool = False) -> Any:
        last = rows[-1]["transform"][3]
        tries.append((last > 2, held))
        if held:
            (out / "held").touch()
        if wrong == "crash" and last > 2:
            raise ValueError("no usable points")
        (out / "points3D.bin").write_text(str(last))
        model = SimpleNamespace(
            registered=12, points3d=1, mean_reprojection_error=1.0, cameras=[], images=[]
        )
        if wrong in ("size", "won"):
            return model, arkit_refine.empty_report("accepted")
        refused = last > 2 and (wrong == "refused twice" or (wrong == "refused" and not held))
        return model, arkit_refine.empty_report("fallback" if refused else "disabled")

    # By the path, whether the phone's has the wrong size, and whether the headings were held.
    off = {(True, False, held): 0.01 for held in (False, True)}
    off |= {(False, False, False): 0.1, (False, True, False): 0.25}
    off |= {(True, True, False): 0.11, (True, True, True): 0.03}

    def against(poses: Path, lidar: Any) -> Any:
        # Which path these cameras stand on; before they are refined, nothing is asked.
        true = float((poses / "points3D.bin").read_text()) > 2
        return {
            "observations": 60 if true and wrong in ("matches", "size") else 100,
            "off": off[true, wrong in ("size", "won"), poses.parent.name == "path-held"],
        }

    ctx.run = run
    monkeypatch.setattr("sfm.colmap_exe", lambda: "colmap-stand-in")
    monkeypatch.setattr(arkit_ingest, "_against_lidar", against)
    monkeypatch.setattr(arkit_ingest, "_refined", refined)
    monkeypatch.setattr(arkit_ingest, "seed_model", lambda *_: None)
    monkeypatch.setattr("sfm.vocab_tree_path", lambda: None)
    outcome = arkit_ingest.pose(ctx)
    path = json.loads(str(outcome.metrics["truePath"]))
    corrected = wrong in (None, "refused", "size", "won")
    assert path["corrected"] is corrected
    # Refused, beaten by a path of the wrong size, or off itself: once more, headings held.
    again = [(True, True)] if wrong in ("refused", "refused twice", "size", "won") else []
    assert sorted(tries[:2]) == [(False, False), (True, False)] and tries[2:] == again
    kept = float((tmp_path / "poses" / "points3D.bin").read_text())
    assert kept == pytest.approx(11 * (0.2 if corrected else 0.1))
    held = wrong in ("refused", "size", "won")
    assert (tmp_path / "poses" / "held").exists() is held
