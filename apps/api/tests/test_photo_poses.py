"""Synthetic scan, solve, surface publication, live and replacement keyframes, Draw."""

from __future__ import annotations

import base64
import contextlib
import json
import logging
import tarfile
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import numpy as np
import pytest
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.draw import scan_snapshot
from app.api.v1.scenes import snapshot
from app.models import Capture, CaptureFile, Job, JobStep
from app.models.enums import RunStatus, UploadStatus
from app.models.scene import PhotoPose
from app.scripts import photo_poses as script
from app.scripts.photo_poses import backfill
from app.services.photo_poses import draw_snapshot
from app.services.relocalize import apply, matrix, pose_of
from app.storage import S3Storage
from app.worker import mesh_publish, photo, photo_poses
from tests.test_scan_mesh import levels
from tests.test_worker_photo import PLACE, STARTED, arkit, place, preview
from tests.test_worker_photo import scan_files as scan_files

# The worker bridge above puts the pipeline project on the import path.
# isort: split
import capture_bundle as bundle
import photo_poses as pipeline

SIZE = {"factor": 1.07, "centre": [0.4, 0.1, -0.3]}
SHIFT = matrix([0.02, -0.03, 0.05, *Rotation.from_euler("y", 2, degrees=True).as_quat()])
Files = tuple[Path, Path, list[dict[str, Any]]]


def build(db: Session, capture: UUID) -> Job:
    job = Job(
        id=uuid4(),
        capture_id=capture,
        recipe="photo-mesh",
        recipe_version="1",
        status=RunStatus.COMPLETE,
    )
    job.steps = [
        JobStep(stage_id="mesh", impl="x", ordinal=0, metrics={"trueScale": json.dumps(SIZE)})
    ]
    db.add(job)
    db.flush()
    return job


def inputs(frames: list[dict[str, Any]], root: Path) -> tuple[Path, Path]:
    metadata = root / "normalize/frames_meta.json"
    metadata.parent.mkdir(parents=True)
    poses = root / "pose/poses"
    poses.mkdir(parents=True)
    selected = [0, 12, 18, 24, 36, 39]
    meta: dict[str, Any] = dict(
        photoTrack=pipeline.track(frames, 0, STARTED.isoformat()), frames=[], arkit=[]
    )
    images = []
    for i in selected:
        name = f"{i}.jpg"
        meta["frames"].append(dict(name=name, original="rgb.mov"))
        row = frames[i]
        raw = arkit(row)
        normalized = raw.copy()
        normalized[1, 3] += 0.09
        meta["arkit"].append(
            dict(row, phoneTransform=row["transform"], transform=normalized.ravel().tolist())
        )
        if i != 18:
            # A poorly constrained camera should not displace itself or frame 6.
            r, t = bundle.world_to_camera(raw if i == 12 else SHIFT @ raw)
            images.append(
                dict(
                    name=name,
                    cameraId=1,
                    qvec=bundle.quaternion(r).tolist(),
                    tvec=t.tolist(),
                    points3D=19 if i == 12 else 20,
                )
            )
    lens = dict(
        id=1, model="PINHOLE", width=1280, height=720, params=dict(fx=1000, fy=1000, cx=640, cy=360)
    )
    solved = dict(
        images=images, cameras=[lens], refinement=dict(status="accepted", dropped=["18.jpg"])
    )
    metadata.write_text(json.dumps(meta))
    (poses / "poses.json").write_text(json.dumps(solved))
    return metadata, poses


def scaled(pose: np.ndarray) -> np.ndarray:
    c = np.array(SIZE["centre"])
    pose = pose.copy()
    pose[:3, 3] = c + 1.07 * (pose[:3, 3] - c)
    return pose


def test_room_projection_and_replacement(
    db: Session, scan_files: Files, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "tools/live"))
    from draw.scene import keyframe  # type: ignore[import-not-found]
    from test_true_scale import cast  # type: ignore[import-not-found]

    _, full, frames = scan_files
    head, scan = place(db, frames)
    assert scan.capture_id
    job = build(db, scan.capture_id)
    meta, poses = inputs(frames, tmp_path)
    out = levels(tmp_path / "out", [0])
    pipeline.write(out, meta, poses, SIZE)
    mesh_publish.publish(db, scan.capture_id, job.id, out)
    rows = {r.frame_index: r for r in db.scalars(select(PhotoPose))}
    assert rows[0].status == rows[24].status == "solved"
    assert rows[6].status == rows[12].status == "estimated"
    assert rows[18].status == "rejected"
    before = {e.id: e for e in snapshot(head.id, db).elements}
    after = {e["id"]: e for e in scan_snapshot(head.id, db)["elements"]}
    assert rows[18].element_id not in after
    jpeg = base64.b64decode(preview())
    # Intersect a regular pixel grid with the box and walls in test_true_scale.
    y, x = np.mgrid[40:340:20, 40:620:20]
    xy = np.column_stack((x.ravel(), y.ravel()))
    errors: list[list[float]] = [[], []]
    for i in (0, 6, 12, 24, 30):
        name = rows[i].element_id
        assert name
        truth = scaled(SHIFT @ arkit(frames[i]))
        rays = np.column_stack(((xy - [320, 180]) / 500, np.ones(len(xy)))) * [1, -1, -1]
        rays = rays @ truth[:3, :3].T
        origin = truth[:3, 3]
        points = apply(PLACE, origin + rays * cast(origin, rays)[:, None])
        for j, element in enumerate(
            [before[name].model_dump(by_alias=True, mode="json"), after[name]]
        ):
            camera = keyframe(element, jpeg).camera
            errors[j].extend(np.linalg.norm(camera.project(points)[:, :2] - xy, axis=1))
    scores = np.percentile(errors, [50, 90], axis=1)

    logging.info("room median and p90 pixels, raw and corrected: %s", scores)
    assert np.all(scores[:, 0] > 5) and np.all(scores[:, 1] < 1e-6), scores
    # The full-resolution pass replaces the numeric ids. Its recorded pose stays raw.
    photo.publish(db, scan.capture_id, full)
    replaced = scan_snapshot(head.id, db)["elements"]
    corrected = [e for e in replaced if e.get("frameUs") is not None]
    assert corrected and all("lens" in e for e in corrected)
    for e in corrected:
        i = int(e["id"].split("full")[-1])
        np.testing.assert_allclose(
            matrix(e["pose"]), PLACE @ scaled(SHIFT @ arkit(frames[i])), atol=1e-6
        )
    # An element id is just a hint. Even its old time can be occupied by a new id.
    prior = snapshot(head.id, db)
    replacement = next(e for e in prior.elements if e.frame_us is not None)
    replacement.id = f"kf:{scan.sensor_id}:replacement"
    assert any(
        e["id"] == replacement.id and "lens" in e for e in draw_snapshot(db, prior)["elements"]
    )
    replacement.frame_us = 99_000_000
    assert not any(
        e["id"] == replacement.id and "lens" in e for e in draw_snapshot(db, prior)["elements"]
    )
    # A new surface with no usable file cannot borrow this build's corrections.
    other = build(db, scan.capture_id)
    mesh_publish.publish(db, scan.capture_id, other.id, levels(tmp_path / "missing", [0]))
    assert not any("lens" in e for e in scan_snapshot(head.id, db)["elements"])
    assert set(db.scalars(select(PhotoPose.job_id))) == {job.id}
    newer = build(db, scan.capture_id)
    pipeline.write(out, meta, poses, None)
    mesh_publish.publish(db, scan.capture_id, newer.id, out)
    assert set(db.scalars(select(PhotoPose.job_id))) == {job.id, newer.id}
    assert not db.new and not db.dirty
    replacement.frame_us = corrected[0]["frameUs"]
    earlier = draw_snapshot(db, prior)["elements"]
    assert any(e["pose"] == corrected[0]["pose"] for e in earlier)
    assert not db.new and not db.dirty


@pytest.mark.parametrize("held", [False, True])
def test_surface_choice_and_failure(
    db: Session, scan_files: Files, tmp_path: Path, held: bool
) -> None:
    _, _, frames = scan_files
    head, scan = place(db, frames)
    assert scan.capture_id
    job = build(db, scan.capture_id)
    job.status = RunStatus.IN_PROGRESS
    meta, poses = inputs(frames, tmp_path)
    quick = levels(tmp_path / "quick", [0])
    pipeline.write(quick, meta, None, dict(factor=0.96, centre=[0, 0, 0]))
    mesh_publish.publish_quick(db, scan.capture_id, job.id, quick)

    def first_pose() -> list[float]:
        return next(e["pose"] for e in scan_snapshot(head.id, db)["elements"] if "lens" in e)

    # Quick cameras are the phone's, even for weak or dropped solve frames.
    quick_rows = {r.frame_index: r.status for r in db.scalars(select(PhotoPose))}
    assert quick_rows[12] == quick_rows[18] == "solved"
    expected = arkit(frames[0])
    expected[1, 3] = 0.09 * 0.96
    assert first_pose() == pytest.approx(pose_of(PLACE @ expected))
    final = levels(tmp_path / "real", [0])
    if held:
        mesh_publish.hold_back(db, job.id, "less coverage")
    else:
        pipeline.write(final, meta, poses, SIZE)
        mesh_publish.publish(db, scan.capture_id, job.id, final)
        expected = scaled(SHIFT @ arkit(frames[0]))
    job.status = RunStatus.COMPLETE
    db.flush()
    assert first_pose() == pytest.approx(pose_of(PLACE @ expected))
    assert set(db.scalars(select(PhotoPose.first))) == {held}
    other = build(db, scan.capture_id)
    (final / photo_poses.FILE).write_bytes(b"broken")
    mesh_publish.publish(db, scan.capture_id, other.id, final)
    assert not any("lens" in e for e in scan_snapshot(head.id, db)["elements"])


def test_recover_saved_solve(db: Session, tmp_path: Path, scan_files: Files) -> None:
    archive, _, frames = scan_files
    _, scan = place(db, frames)
    assert scan.capture_id
    job = build(db, scan.capture_id)
    meta, _ = inputs(frames, tmp_path / "runs" / str(job.id))
    old = json.loads(meta.read_text())
    del old["photoTrack"]
    meta.write_text(json.dumps(old))
    with pytest.raises(ValueError, match="missing original frame times"):
        backfill(db, job.id, tmp_path)
    count = backfill(db, job.id, tmp_path, archive).total()
    assert count > 0 and not db.new and not db.scalars(select(PhotoPose)).all()
    assert backfill(db, job.id, tmp_path, archive, apply=True).total() == count
    assert backfill(db, job.id, tmp_path, archive, apply=True).total() == 0
    assert len(db.scalars(select(PhotoPose)).all()) == count


def phone_archive(source: Path, target: Path, omit: str) -> None:
    """The phone's layout: the index, then the members in its order, one already sent live."""
    manifest = json.loads((source / "manifest.json").read_text())
    next(f for f in manifest["files"] if f["path"] == omit)["sha256"] = "0" * 64
    index = source.parent / "index.json"
    index.write_text(json.dumps(manifest))
    with tarfile.open(target, "w", format=tarfile.USTAR_FORMAT) as tar:
        tar.add(index, "manifest.json")
        for item in manifest["files"]:
            if item["path"] != omit:
                tar.add(source / item["path"], item["path"])


def test_correct_a_build_from_storage(
    db: Session,
    storage: S3Storage,
    tmp_path: Path,
    scan_files: Files,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source, _, frames = scan_files
    _, scan = place(db, frames)
    assert scan.capture_id
    job = build(db, scan.capture_id)
    job_id = job.id
    mirror = tmp_path / "runs" / str(job_id)
    meta, _ = inputs(frames, mirror)
    old = json.loads(meta.read_text())
    del old["photoTrack"]
    meta.write_text(json.dumps(old))
    for path in mirror.rglob("*"):
        if path.is_file():
            storage.put_object(str(path.relative_to(tmp_path)), path.read_bytes(), "x/y")
    names = [f["path"] for f in json.loads((source / "manifest.json").read_text())["files"]]
    assert names.index("frames.jsonl") > 1
    target = tmp_path / "capture.hexcap"
    phone_archive(source, target, names[0])
    storage.put_object("captures/x/capture.hexcap", target.read_bytes(), "x/y")
    capture = db.get_one(Capture, scan.capture_id)
    capture.metadata_ = {"bundleFormat": "hex-capture-v1"}
    capture.files = [
        CaptureFile(
            filename="capture.hexcap",
            content_type="application/x-hex-capture",
            storage_key="captures/x/capture.hexcap",
            bytes=target.stat().st_size,
            status=UploadStatus.COMPLETE,
        )
    ]
    db.commit()
    expected = backfill(db, job_id, tmp_path, source)
    read: list[int] = []
    ranged = storage.get_object_range

    def counted(key: str, start: int, length: int) -> bytes:
        read.append(length)
        return ranged(key, start, length)

    monkeypatch.setattr(storage, "get_object_range", counted)
    monkeypatch.setattr(script, "get_storage", lambda: storage)
    monkeypatch.setattr(script, "get_session_factory", lambda: lambda: contextlib.nullcontext(db))
    monkeypatch.setattr(script, "die_first", lambda: None)
    monkeypatch.setattr("os.nice", lambda _: 0)
    monkeypatch.setattr(logging, "disable", lambda: None)

    def run(*flags: str) -> str:
        script.main(["--job", str(job_id), *flags])
        return capsys.readouterr().out

    def stored() -> int:
        return len(db.scalars(select(PhotoPose.frame_us)).all())

    total = expected.total()
    assert f"would write {total} ({expected['solved']} solved" in run()
    assert len(read) == 4 and not stored()  # two headers, the index and the frame log
    assert f": wrote {total} (" in run("--apply") and stored() == total
    assert "has its photo positions" in run("--apply")
    assert f"would remove {total}" in run("--undo") and stored() == total
    assert f": removed {total}" in run("--undo", "--apply") and not stored()

    # A failure neither writes nor quotes what it read.
    storage.put_object("captures/x/capture.hexcap", target.read_bytes()[512:], "x/y")
    with pytest.raises(SystemExit):
        run("--apply")
    out = capsys.readouterr().out
    assert "manifest.json is not where" in out and script.DONE not in out and not stored()

    def broken(*_: Any, **__: Any) -> None:
        raise RuntimeError("[1.25, 2.5]")

    monkeypatch.setattr(script, "recover", broken)
    with pytest.raises(SystemExit):
        run()
    assert capsys.readouterr().out == f"{job_id}: failed, RuntimeError\n"


def test_gap() -> None:
    a = PhotoPose(frame_us=0, delta=[1, 0, 0, 0, 0, 0, 0, 1])
    b = PhotoPose(frame_us=3_000_000, delta=[1, 2, 0, 0, 0, 0, 1, 0])
    raw = [1.0, 0, 0, 0, 0, 0, 1]
    mid = photo_poses.estimate([a, b], b.frame_us // 2, raw, 1)
    assert mid and mid.pose and mid.pose[:3] == pytest.approx([1, 1, 0])
    b.frame_us += 1
    assert photo_poses.estimate([a, b], b.frame_us // 2, raw, 1) is None


def test_hold_the_nearest_correction_at_ends_and_inside_long_gaps() -> None:
    a = PhotoPose(frame_us=2_000_000, delta=[2, 1, 0, 0, 0, 0, 0, 1], lens={"fx": 100})
    b = PhotoPose(frame_us=6_000_000, delta=[1, 0, 2, 0, 0, 0, 1, 0], lens={"fx": 200})
    raw = [1.0, 0, 0, 0, 0, 0, 1]
    for us in (1_000_000, 3_000_000, 5_000_000, 7_000_000):
        row = photo_poses.estimate([a, b], us, raw, 1)
        assert row and row.status == "estimated"
        if us < 4_000_000:
            assert row.lens == a.lens and row.pose == pytest.approx([3, 0, 0, 0, 0, 0, 1])
        else:
            assert row.lens == b.lens and row.pose == pytest.approx([-1, 2, 0, 0, 0, 1, 0])
    for us in (999_999, 3_000_001, 4_999_999, 7_000_001):
        assert photo_poses.estimate([a, b], us, raw, 1) is None
    assert photo_poses.estimate([a], 1_500_000, raw, 1)
    assert photo_poses.estimate([], 1_500_000, raw, 1) is None


def test_quick_keeps_its_original_interpolation_without_holds() -> None:
    a = PhotoPose(first=True, frame_us=500_000, delta=[1, 0, 0, 0, 0, 0, 0, 1])
    b = PhotoPose(first=True, frame_us=2_500_000, delta=a.delta)
    raw = [1.0, 0, 0, 0, 0, 0, 1]
    assert photo_poses.estimate([a, b], 1_000_000, raw, 1)
    assert photo_poses.estimate([a, b], 0, raw, 1) is None
    b.frame_us += 1
    assert photo_poses.estimate([a, b], 1_000_000, raw, 1) is None


def test_carry_the_path_on_synthetic_walks() -> None:
    import true_path
    from test_true_path import halves, walk  # type: ignore[import-not-found]

    # Independently check the LR1 limit on three walks sampled every 400 ms.
    width = photo_poses.MAX_GAP_US // 400_000
    samples: list[tuple[float, float]] = []
    for pair in [(1 / 1.42, 1 / 1.11), (0.94, 0.94), (1.05, 0.9)]:
        frames, lidar, _ = walk(halves(*pair))
        fixed, _ = true_path.correct(frames, lidar, [str(i) for i in range(len(frames))])
        anchors = [
            PhotoPose(
                frame_us=round(r["timestamp"] * 1e6),
                delta=[1, *pose_of(arkit(f) @ np.linalg.inv(arkit(r)))],
            )
            for r, f in zip(frames, fixed, strict=True)
        ]
        for i in range(len(frames) - width):
            j = i + width // 2
            raw = pose_of(arkit(frames[j]))
            expected = arkit(fixed[j])[:3, 3]
            guess = photo_poses.estimate(
                [anchors[i], anchors[i + width]], anchors[j].frame_us, raw, j
            )
            assert guess and guess.pose
            samples.append(
                (
                    float(np.linalg.norm(raw[:3] - expected)),
                    float(np.linalg.norm(guess.pose[:3] - expected)),
                )
            )
    raw_error, predicted = np.percentile(samples, [50, 90], axis=0).T
    assert np.all(predicted < 0.1 * raw_error)
