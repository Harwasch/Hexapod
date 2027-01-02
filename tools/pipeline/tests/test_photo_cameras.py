"""The optional solve must earn the right to replace the metric cameras."""

from __future__ import annotations

import copy
import json
import shutil
import sqlite3
import struct
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

import arkit_ingest
import arkit_refine
import capture_bundle as bundle
import distortion
import photo_cameras
import photo_poses
import sfm
import true_scale
from experiments.bench.scene import prepare_pool
from global_sfm import KEEP


def test_matching_snapshot_keeps_calibration_but_neither_kind_of_prior(tmp_path: Path) -> None:
    source, copy = tmp_path / "original.db", tmp_path / "clean.db"
    with sqlite3.connect(source) as db:
        db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE images(camera_id, prior_qw, prior_tx);
            INSERT INTO images VALUES(5,1,12);
            CREATE TABLE cameras(camera_id, prior_focal_length);
            INSERT INTO cameras VALUES(5,1);
            CREATE TABLE pose_priors(position);
            INSERT INTO pose_priors VALUES(10);
        """)
        photo_cameras.strip_priors(source, copy)
        assert db.execute("SELECT * FROM images").fetchall() == [(5, 1, 12)]
        assert db.execute("SELECT * FROM pose_priors").fetchall() == [(10,)]
    with sqlite3.connect(copy) as db:
        assert db.execute("SELECT * FROM images").fetchall() == [(5, None, None)]
        assert db.execute("SELECT * FROM pose_priors").fetchall() == []
        assert db.execute("SELECT * FROM cameras").fetchall() == [(5, 1)]


LENS = sfm.Camera(1, "OPENCV", 640, 480, (500, 500, 320, 240, 0, 0, 0, 0), sfm.CAMERA_MODELS[4][1])


def evidence(lidar: bool = False) -> dict[str, Any]:
    before: dict[str, Any] = dict(registered=20, moves=19, medianMm=2.7, p90Mm=5.9)
    after = dict(registered=19, moves=18, medianMm=2.7, p90Mm=5.8, largest=19, lens=LENS.to_dict())
    if lidar:
        before["surfaces"] = dict(pairs=31, within2cm=0.65)
        after["surfaces"] = dict(pairs=30, within2cm=0.63)
    return dict(
        baseline=before, candidate=after, shared=19, lidar=lidar, limits=photo_cameras.LIMITS
    )


@pytest.mark.parametrize("lidar", [False, True])
def test_good_motion_in_one_piece(lidar: bool) -> None:
    assert photo_cameras.check(evidence(lidar)) is None


@pytest.mark.parametrize(
    "change",
    [
        dict(medianMm=4.3),
        dict(p90Mm=10.1),
        dict(largest=18),
        dict(moves=0),
        dict(medianMm=float("nan")),
        dict(surfaces=dict(pairs=29, within2cm=0.8)),
        dict(surfaces=dict(pairs=30, within2cm=0.62)),
        dict(surfaces=None),
    ],
)
def test_lost_check_keeps_original(change: dict[str, Any]) -> None:
    report = evidence(True)
    report["candidate"].update(change)
    assert photo_cameras.check(report)


def test_coverage_is_by_shared_name_and_lens_must_be_finite() -> None:
    report = evidence()
    report["shared"] = 18
    assert "shared" in str(photo_cameras.check(report))
    report["shared"] = 19
    report["candidate"]["lens"]["params"]["p2"] = float("inf")
    assert "lens" in str(photo_cameras.check(report))


def test_a_small_loss_must_not_trip_the_mesh_refusal() -> None:
    report = evidence(True)
    report["baseline"]["surfaces"]["within2cm"] = 0.605
    report["candidate"]["surfaces"]["within2cm"] = 0.595
    assert "surface" in str(photo_cameras.check(report))


def records() -> list[dict[str, Any]]:
    result = []
    for i in range(20):
        pose = np.eye(4)
        pose[:3, 3] = [np.cos(i), np.sin(i), 0.01 * i]
        result.append(
            dict(
                index=i,
                timestamp=i / 2,
                trackingState="normal",
                transform=pose.ravel().tolist(),
                imageWidth=640,
                imageHeight=480,
                intrinsics=[500, 0, 320, 0, 500, 240, 0, 0, 1],
            )
        )
    return result


def test_motion_uses_one_similarity_and_only_short_raw_moves(tmp_path: Path) -> None:
    frames = records()
    arkit_ingest.tracked_model(frames, tmp_path, ".png")
    model = sfm.read_model(tmp_path)
    rows = {}
    for i, (row, image) in enumerate(zip(frames, model.images, strict=True)):
        transform = np.eye(4)
        transform[:3, 3] = 3 * np.array([-image.centre[1], image.centre[0], image.centre[2]]) + 7
        rows[image.name] = dict(
            row, phoneTransform=transform.ravel().tolist(), timestamp=2 * i + (i >= 10)
        )
    rows[model.images[2].name]["transform"] = np.eye(4).ravel().tolist()
    moves = photo_cameras.motion(model, rows)
    assert moves["moves"] == 18
    np.testing.assert_allclose([moves["medianMm"], moves["p90Mm"]], 0, atol=1e-8)
    rows = {image.name: frame for image, frame in zip(model.images, frames, strict=True)}
    assert photo_cameras.motion(model, rows)["p90Mm"] < 1e-8


def context(
    root: Path, monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, Any]], enabled: bool = True
) -> Any:
    (root / "poses").mkdir()
    (root / "frames_meta.json").write_text(json.dumps(dict(format="hex-capture-v1", arkit=rows)))
    monkeypatch.setattr(sfm, "colmap_exe", lambda: "colmap")
    monkeypatch.setattr(sfm, "vocab_tree_path", lambda: None)
    params = dict(photo_cameras=enabled, threads=2)
    lines: list[str] = []
    return SimpleNamespace(
        work_dir=root,
        input=lambda key: root / key,
        output=lambda key: root / key,
        has_input=lambda key: (root / key).exists(),
        param=params.get,
        log=lines.append,
        lines=lines,
    )


def stage(root: Path, monkeypatch: pytest.MonkeyPatch, enabled: bool = True) -> Any:
    rows = records()
    ctx = context(root, monkeypatch, rows, enabled)

    def matched(argv: list[str]) -> None:
        with sqlite3.connect(root / "arkit.db") as db:
            if argv[1] == "feature_extractor":
                db.executescript("""
                    CREATE TABLE images(image_id, name, camera_id, prior_tx);
                    CREATE TABLE cameras(camera_id,model,width,height,params,prior_focal_length);
                """)
                db.executemany(
                    "INSERT INTO images VALUES(?,?,1,5)",
                    [(i + 1, bundle.frame_name(i, ".png")) for i in range(len(rows))],
                )
            else:
                assert argv[1] == "sequential_matcher"
                db.execute("CREATE TABLE matched(done)")

    ctx.run = matched

    def baseline(*args: Any) -> Any:
        out = root / "poses"
        arkit_ingest.tracked_model(rows, out, ".png")
        ctx.original = {p.name: p.read_bytes() for p in out.iterdir()}
        return sfm.read_model(out), dict(
            arkit_refine.empty_report("disabled"), truePath={"corrected": True}
        )

    monkeypatch.setattr(arkit_ingest, "_refined", baseline)
    return ctx


@pytest.mark.parametrize("mode", ["off", "error", "timeout", "start"])
def test_original_survives_child_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    ctx = stage(tmp_path, monkeypatch, mode != "off")
    calls = []

    def start(work: Path, step: str, *args: str) -> subprocess.Popen[bytes]:
        calls.append(step)
        assert not hasattr(ctx, "original")
        assert args == (str(tmp_path / "frames"),)
        with sqlite3.connect(work / "clean.db") as db:
            db.execute("SELECT * FROM matched")
            assert db.execute("SELECT prior_tx FROM images").fetchall() == [(None,)] * 20
        if mode == "start":
            raise OSError
        script = "import time; time.sleep(30)" if mode == "timeout" else "raise SystemExit(9)"
        (work / "solve.log").write_text("first\nran out of memory\n\n")
        return subprocess.Popen([sys.executable, "-c", script], start_new_session=True)

    monkeypatch.setattr(photo_cameras, "_start", start)
    if mode == "timeout":
        monkeypatch.setattr(photo_cameras, "TIMEOUT_S", 0.1)
    result = arkit_ingest.pose(ctx)
    assert calls == ([] if mode == "off" else ["solve"])
    for filename, data in ctx.original.items():
        assert (tmp_path / "poses" / filename).read_bytes() == data
    report = json.loads(str(result.metrics["refinement"]))
    assert report["status"] == "disabled"
    if mode == "off":
        assert "photoCameras" not in report and not ctx.lines
    else:
        assert len(ctx.lines) == 1
        reason = report["photoCameras"]["reason"]
        assert {
            "start": "start failed",
            "timeout": "timed out",
            "error": "code 9: ran out of memory",
        }[mode] in reason


def test_baseline_exception_stops_the_solver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = stage(tmp_path, monkeypatch)
    children = []

    def start(*args: Any) -> subprocess.Popen[bytes]:
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True
        )
        children.append(child)
        return child

    def fail(*args: Any) -> None:
        raise ValueError("original failed")

    monkeypatch.setattr(photo_cameras, "_start", start)
    monkeypatch.setattr(arkit_ingest, "_refined", fail)
    with pytest.raises(ValueError, match="original failed"):
        arkit_ingest.pose(ctx)
    assert children[0].poll() == -9


def test_solve_from_matches_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pc = pytest.importorskip("pycolmap")
    from arkit_refine_scene import scene

    source, database, _, rows, truth = scene(tmp_path, pc, turn=True)
    for i, row in enumerate(rows):
        phone = np.eye(4)
        phone[:3, 3] = truth[i]
        row.update(trackingState="normal", timestamp=i / 2, phoneTransform=phone.ravel().tolist())
    ctx = context(tmp_path, monkeypatch, rows)

    def run(argv: list[str]) -> None:
        if argv[1] == "feature_extractor":
            shutil.copyfile(database, tmp_path / "arkit.db")
        elif argv[1] == "point_triangulator":
            for filename in KEEP:
                shutil.copyfile(source / filename, tmp_path / "poses" / filename)
        elif argv[1] != "sequential_matcher":
            subprocess.run(argv, check=True, capture_output=True)

    ctx.run = run
    result = arkit_ingest.pose(ctx)
    (line,) = ctx.lines
    assert line.startswith("photo cameras: kept after") and "judge peak memory" in line
    out = tmp_path / "poses"
    model = sfm.read_model(out)
    assert model.registered == len(rows)
    assert model.points3d
    assert [c.model for c in model.cameras] == ["OPENCV"]
    assert json.loads(str(result.metrics["refinement"]))["status"] == "photos"
    summary = json.loads((out / "poses.json").read_text())
    assert arkit_refine.verified_summary(summary)
    assert set(p.name for p in out.iterdir()) == KEEP | {"poses.json"}
    np.testing.assert_allclose(model.centres(), truth, atol=0.01)
    # A smaller training pool still has the original solve's evidence.
    pool = tmp_path / "pool"
    prepare_pool(tmp_path, pool, {"pool": [i.name for i in model.images[:-2]]})
    subset = json.loads((pool / "poses/poses.json").read_text())
    assert len(subset["refinement"]["heldOut"]) == 2
    assert arkit_refine.verified_summary(subset)


def candidate(work: Path, pieces: int = 1) -> dict[str, Any]:
    """Nineteen cameras looking well beyond the phone refinement's turn bound."""
    ready = work / "ready"
    ready.mkdir()
    (ready / "cameras.bin").write_bytes(struct.pack("<QIiQQ8d", 1, 1, 4, 640, 480, *LENS.params))
    corrections = {}
    frames = records()[:-1]
    with (ready / "images.bin").open("wb") as out:
        out.write(struct.pack("<Q", len(frames)))
        for i, row in enumerate(frames):
            name = bundle.frame_name(i, ".png")
            centre = bundle.matrix(row["transform"], 4)[:3, 3]
            corrections[name] = dict(
                rawCentre=(centre / 2).tolist(), rawRotation=np.eye(3).tolist()
            )
            out.write(struct.pack("<I7dI", i + 1, 1, 0, 0, 0, *(-centre), 1))
            out.write(name.encode() + b"\0" + struct.pack("<QddQ", 1, 10, 12, i % pieces + 1))
    with (ready / "points3D.bin").open("wb") as out:
        out.write(struct.pack("<Q", pieces))
        for j in range(pieces):
            ids = range(j + 1, len(frames) + 1, pieces)
            out.write(struct.pack("<Q3d3BdQ", j + 1, 0, 0, 3, 0, 0, 0, 0, len(ids)))
            for image in ids:
                out.write(struct.pack("<II", image, 0))
    proof = evidence()
    proof["candidate"]["largest"] = photo_cameras.largest(ready)
    return dict(
        status="photos",
        lensEnabled=True,
        photoCameras=proof,
        sim3=dict(scale=2, rotation=np.eye(3).tolist(), translation=[0, 0, 0]),
        corrections=corrections,
        dropped=[bundle.frame_name(19, ".png")],
    )


def test_parallel_surface_measurement_keeps_photo_order(tmp_path: Path) -> None:
    candidate(tmp_path)
    poses = tmp_path / "ready"
    planes: dict[str, Any] = {}
    for image in sfm.read_model(poses).images[::2]:
        stem = Path(image.name).stem
        planes[f"{stem}.depth"] = np.full((64, 80), 3, np.float16)
        planes[f"{stem}.confidence"] = np.full((64, 80), 2, np.uint8)
    serial = true_scale.measure(poses, planes)
    assert serial["pointCount"] > 0
    assert true_scale.measure(poses, planes, threads=2) == serial


@pytest.mark.parametrize("mode", ["publish", "two pieces", "rename", "invalid"])
def test_only_a_verified_complete_directory_replaces_the_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    ctx = stage(tmp_path, monkeypatch)

    def start(work: Path, step: str, *args: str) -> SimpleNamespace:
        if step == "judge":
            report = candidate(work, 2 if mode == "two pieces" else 1)
            if mode == "invalid":
                report["sim3"]["translation"][0] = 1
            (work / "report.json").write_text(json.dumps(report))
        return SimpleNamespace(wait=lambda timeout: 0, returncode=0)

    monkeypatch.setattr(photo_cameras, "_start", start)
    if mode == "rename":
        rename = Path.rename

        def fail(path: Path, target: Path) -> Path:
            if path.name == "ready":
                raise OSError("failed to move candidate")
            return rename(path, target)

        monkeypatch.setattr(Path, "rename", fail)
    outcome = arkit_ingest.pose(ctx)
    out = tmp_path / "poses"
    summary = json.loads((out / "poses.json").read_text())
    assert json.loads(str(outcome.metrics["truePath"])) == {"corrected": True}
    assert summary["scale"]["source"] == "arkit"
    refinement = summary["refinement"]
    proof = refinement["photoCameras"]
    assert json.loads(str(outcome.metrics["refinement"]))["photoCameras"] == proof
    if mode != "publish":
        assert proof["reason"]
        assert refinement["status"] == "disabled"
        assert len(ctx.lines) == 1
        for filename, data in ctx.original.items():
            assert (out / filename).read_bytes() == data
        return
    assert refinement["status"] == "photos"
    assert proof["seconds"] >= proof["solveSeconds"] >= 0
    assert outcome.metrics["registered"] == 19
    assert sfm.read_model(out).registered == 19
    assert arkit_refine.verified_summary(summary)
    assert distortion.enabled(out)
    for field in ("images", "corrections", "motion", "counts", "lens", "missing"):
        bad = copy.deepcopy(summary)
        report = bad["refinement"]
        first = bad["images"][0]
        if field == "images":
            first["tvec"][0] += 0.02
        elif field == "corrections":
            report["corrections"][first["name"]]["rawRotation"][0][0] = 0
        elif field == "motion":
            report["photoCameras"]["candidate"]["medianMm"] = 4.3
        elif field == "counts":
            bad["images"].pop()
        elif field == "lens":
            bad["cameras"][0]["params"]["fx"] += 1
        else:
            del report["photoCameras"]["lidar"]
        assert not arkit_refine.verified_summary(bad), field
    meta = dict(
        arkit=records(),
        frames=[{"name": bundle.frame_name(i, ".png")} for i in range(20)],
        photoTrack={"origin": 0},
    )
    assert photo_poses.document(meta, summary, None)["frames"] == [
        dict(us=9500000, status="rejected")
    ]
