"""Quality Fast: the full-resolution Photo layer replaces a scan's live photos.

The archive is synthetic (tools/pipeline/tests/fullres_scene.py): HEVC with the app's
90-degree display matrix, full-range colour, LiDAR depth of a wall 2 m away. The live
keyframes are what the phone would have streamed: the same ARKit poses times an
alignment into the place, stamped with a wall clock offset from the archive's start.
"""

from __future__ import annotations

import base64
import gzip
import io
import json
import shutil
import struct
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import numpy as np
import pytest
from PIL import Image
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

import app.worker.pipeline_bridge  # noqa: F401 - puts tools/pipeline on sys.path
from app.api.v1.scenes import append, revise
from app.config import get_settings
from app.models import Capture, CaptureFile, Job, JobStep
from app.models.enums import CaptureKind, RunStatus, UploadStatus
from app.models.scene import Revision, Scene, ScenePreview, SceneScan, Sensor
from app.schemas import scene as s
from app.services.errors import ConflictError
from app.services.relocalize import matrix, pose_of
from app.services.scene_history import visible_elements
from app.storage import S3Storage
from app.worker import photo
from app.worker.runner import JobSupervisor
from tests.test_worker import config
from tests.test_worker_stops import claimed

PIPELINE = Path(__file__).resolve().parents[3] / "tools" / "pipeline"
sys.path.insert(0, str(PIPELINE / "tests"))
import capture_bundle  # noqa: E402
import fullres_photo  # noqa: E402
from fullres_scene import archive, make_scan  # type: ignore[import-not-found]  # noqa: E402

STARTED = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
#: The first archived frame 1.7 s after the bundle's startedAt, and 12 ms of processing
#: before the phone stamped each live frame.
OFFSET_S = 1.712
#: The scan's alignment into the place: 30 degrees of yaw and a shift.
PLACE = np.eye(4)
PLACE[:3, :3] = Rotation.from_euler("y", 30, degrees=True).as_matrix()
PLACE[:3, 3] = [1.0, 0.2, 2.0]


@pytest.fixture(scope="module")
def scan_files(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path, list[dict[str, Any]]]:
    root = tmp_path_factory.mktemp("scan")
    bundle_dir = root / "bundle"
    frames = make_scan(bundle_dir, frames=40, yaw_deg=1.5)
    out = root / "photo"
    out.mkdir()
    fullres_photo.build(capture_bundle.read_bundle(bundle_dir), out, fullres_photo.Settings())
    return bundle_dir, out, frames


def arkit(frame: dict[str, Any]) -> np.ndarray:
    return np.asarray(frame["transform"], dtype=float).reshape(4, 4)


def element(key: str, cls: str, pose: list[float], refs: list[str]) -> s.ElementCreate:
    return s.ElementCreate.model_validate(
        {
            "id": key,
            "class": cls,
            "layer": "mesh" if cls == "chunk" else "photo",
            "pose": pose,
            "bounds": [0, 0, 0, 1, 1, 1],
            "provenance": "observed",
            "evidenceRefs": refs,
        }
    )


def preview(width: int = 640) -> str:
    image = io.BytesIO()
    Image.new("RGB", (width, width * 9 // 16)).save(image, "JPEG", quality=88)
    header = struct.pack("<4sHH4fH", b"T2KF", 1, 1, 0.78, 1.39, 0.5, 0.5, 2000)
    return base64.b64encode(header + image.getvalue()).decode()


def place(
    db: Session,
    frames: list[dict[str, Any]],
    *,
    live: bool = True,
    noise: float = 0.0,
    capture: Capture | None = None,
) -> tuple[Scene, SceneScan]:
    head = Scene(id=uuid4(), name="Office", phone_owned=True)
    phone = Sensor(id=uuid4(), scene_id=head.id, name="iPhone", kind="phone", simulated=False)
    capture = capture or Capture(slug=f"hex-{uuid4()}", name="Office", kind=CaptureKind.VIDEO)
    scan = SceneScan(
        id=uuid4(),
        scene_id=head.id,
        sensor_id=phone.id,
        started_at=STARTED,
        stopped_at=STARTED + timedelta(minutes=1),
        quality="fast",
        pose=pose_of(PLACE),
    )
    db.add_all([head, capture])
    db.flush()
    db.add(phone)
    db.flush()
    scan.capture_id = capture.id
    db.add(scan)
    db.flush()
    sid = str(phone.id)
    at = STARTED + timedelta(seconds=30)
    blob = preview()
    rng = np.random.default_rng(7)

    def write(value: s.ElementCreate) -> None:
        append(
            db,
            head,
            s.RevisionCreate(op="upsert", element=value, expected_version=0, preview_base64=blob),
            at,
        )
        db.flush()

    write(element(f"kf:{sid}:start0", "keyframe", pose_of(PLACE), [sid, str(scan.id)]))
    write(element(f"mesh:{sid}:1", "chunk", [0, 0, 0, 0, 0, 0, 1], [sid]))
    write(element("tile:place", "spz", [0, 0, 0, 0, 0, 0, 1], [f"kf:{sid}:start0"]))
    if live:
        stamps = []
        for frame in frames[::6]:
            ms = round(STARTED.timestamp() * 1000 + 1000 * (OFFSET_S + frame["timestamp"]))
            pose = PLACE @ arkit(frame)
            pose[:3, 3] += rng.normal(0, noise, 3) if noise else 0
            write(element(f"kf:{sid}:{ms}", "keyframe", pose_of(pose), [sid]))
            stamps.append(ms)
        refs = [f"kf:{sid}:{ms}" for ms in stamps[:3]]
        write(element(f"tile:kf:{sid}:{stamps[0]}", "spz", [0, 0, 0, 0, 0, 0, 1], refs))
    db.commit()
    return head, scan


def current(db: Session, head: Scene) -> dict[str, s.ElementRead]:
    now = datetime.now(tz=UTC)
    return {e.id: e for e in visible_elements(db, head.id, now, now, include_unregistered=True)}


def spz_positions(blob: bytes) -> np.ndarray:
    raw = gzip.decompress(blob)
    _, _, n, _, bits = struct.unpack_from("<4sIIBB", raw)
    packed = np.frombuffer(raw, np.uint8, count=n * 9, offset=16).reshape(-1, 3, 3)
    fixed = (packed @ [1, 256, 65536]).astype(np.int64)
    fixed[fixed >= 1 << 23] -= 1 << 24
    return np.asarray(fixed / (1 << bits))


def test_publish_replaces_live_photos_in_the_place_frame(
    db: Session, scan_files: tuple[Path, Path, list[dict[str, Any]]]
) -> None:
    _, out, frames = scan_files
    head, scan = place(db, frames)
    sid = str(scan.sensor_id)
    before = current(db, head)
    live = {k for k, e in before.items() if e.class_name == "keyframe" and ":start" not in k}
    assert len(live) == 7

    summary = photo.publish(db, scan.capture_id, out)  # type: ignore[arg-type]
    db.commit()

    assert summary["alignment"] == "live" and summary["inliers"] == 7
    assert summary["offsetS"] == pytest.approx(OFFSET_S, abs=0.01)
    assert summary["medianM"] < 0.005 and summary["medianDeg"] < 0.2
    after = current(db, head)
    # The live video keyframes and their tile are gone; startup view, mesh, place stay.
    assert not live & after.keys()
    assert {f"kf:{sid}:start0", f"mesh:{sid}:1", "tile:place"} <= after.keys()
    assert not [k for k in after if k.startswith(f"tile:kf:{sid}:") and "full" not in k]
    document = json.loads((out / "photo.json").read_text())
    full = {k: e for k, e in after.items() if e.source == "capture"}
    assert (
        len(full)
        == len(document["keyframes"]) + len(document["tiles"])
        == summary["keyframes"] + summary["tiles"]
    )
    by_index = {int(f["index"]): f for f in frames}
    started_ms = STARTED.timestamp() * 1000
    for entry in document["keyframes"]:
        kf = after[f"kf:{sid}:full{entry['index']:05d}"]
        assert kf.class_name == "keyframe" and kf.provenance == "observed"
        assert kf.evidence_refs == [sid, str(scan.id)]
        expected = PLACE @ arkit(by_index[entry["index"]])
        # The offset search steps 5 ms; at 0.9 m/s that is a few millimetres.
        assert np.allclose(matrix(kf.pose), expected, atol=5e-3)
        assert kf.device_ms == pytest.approx(started_ms + 1000 * (OFFSET_S + entry["t"]), abs=10)
        stored = db.get(ScenePreview, (head.id, kf.version))
        assert stored is not None
        assert stored.content == (out / entry["file"]).read_bytes()
    (tile_entry,) = document["tiles"]
    tile = after[f"tile:kf:{sid}:full{tile_entry['first']:05d}"]
    assert tile.evidence_refs == [f"kf:{sid}:full{i:05d}" for i in tile_entry["frames"]]
    stored_tile = db.get(ScenePreview, (head.id, tile.version))
    assert stored_tile is not None
    moved = spz_positions(stored_tile.content)
    original = spz_positions((out / tile_entry["file"]).read_bytes())
    expected = original @ PLACE[:3, :3].T + PLACE[:3, 3]
    assert np.abs(moved - expected).max() < 1e-2
    assert np.all(moved.min(0) >= np.array(tile.bounds[:3]) - 1e-2)
    # One belief instant; the live layer is still the history before it.
    revisions = db.scalars(
        select(Revision).where(
            Revision.scene_id == head.id, Revision.version > max(e.version for e in before.values())
        )
    ).all()
    assert len({r.created_at for r in revisions}) == 1
    earlier = STARTED + timedelta(seconds=40)
    past = {
        e.id for e in visible_elements(db, head.id, earlier, earlier, include_unregistered=True)
    }
    assert live <= past


def test_a_rerun_leaves_the_previous_full_layer_unchanged(
    db: Session, scan_files: tuple[Path, Path, list[dict[str, Any]]]
) -> None:
    _, out, frames = scan_files
    head, scan = place(db, frames)
    photo.publish(db, scan.capture_id, out)  # type: ignore[arg-type]
    db.commit()
    first = current(db, head)
    again = photo.publish(db, scan.capture_id, out)  # type: ignore[arg-type]
    db.commit()
    assert again["alignment"] == "previous" and again["removed"] == 0
    second = current(db, head)
    assert first.keys() == second.keys()
    for key, e in second.items():
        if e.source == "capture":
            assert e == first[key]
            assert np.allclose(e.pose, first[key].pose, atol=1e-6)


def test_inconsistent_live_poses_refuse_and_write_nothing(
    db: Session, scan_files: tuple[Path, Path, list[dict[str, Any]]]
) -> None:
    _, out, frames = scan_files
    head, scan = place(db, frames, noise=0.3)
    version = head.version
    with pytest.raises(photo.PhotoRefusedError, match="live alignment failed"):
        photo.publish(db, scan.capture_id, out)  # type: ignore[arg-type]
    db.rollback()
    db.expire_all()
    stored = db.get(Scene, head.id)
    assert stored is not None and stored.version == version


def test_a_scan_with_no_live_photos_uses_its_pose(
    db: Session, scan_files: tuple[Path, Path, list[dict[str, Any]]]
) -> None:
    _, out, frames = scan_files
    head, scan = place(db, frames, live=False)
    summary = photo.publish(db, scan.capture_id, out)  # type: ignore[arg-type]
    db.commit()
    assert summary["alignment"] == "scan-pose" and summary["removed"] == 0
    kf = next(e for e in current(db, head).values() if e.source == "capture")
    assert kf.device_ms is None


def lost(db: Session, head: Scene, scan: SceneScan, keep: int) -> None:
    """An automatic scan whose live photos stopped after the first `keep`."""
    live = sorted(k for k in current(db, head) if k.startswith(f"kf:{scan.sensor_id}:1"))
    for key in live[keep:]:
        version = current(db, head)[key].version
        gone = s.RevisionCreate(op="remove", id=key, expected_version=version)
        append(db, head, gone, STARTED + timedelta(seconds=40))
        db.flush()
    scan.quality = "auto"
    db.commit()


def test_an_automatic_scan_only_gains_the_photos_it_lacks(
    db: Session, scan_files: tuple[Path, Path, list[dict[str, Any]]]
) -> None:
    _, out, frames = scan_files
    head, scan = place(db, frames)
    lost(db, head, scan, keep=1)
    before = current(db, head)
    summary = photo.publish(db, scan.capture_id, out)  # type: ignore[arg-type]
    db.commit()
    assert summary["alignment"] == "scan-pose"
    assert summary["removed"] == summary["tiles"] == 0
    after = current(db, head)
    assert before.items() <= after.items()  # what the live scan saved stays
    added = [after[k] for k in after.keys() - before.keys()]
    assert len(added) == summary["keyframes"] >= 5
    assert {e.class_name for e in added} == {"keyframe"}
    # In the place frame, where the phone was.
    by_index = {int(f["index"]): f for f in frames}
    for e in added:
        truth = PLACE @ arkit(by_index[int(e.id[-5:])])
        assert np.allclose(matrix(e.pose), truth, atol=1e-6)
    again = photo.publish(db, scan.capture_id, out)  # type: ignore[arg-type]
    assert again["alignment"] == "previous"


def test_photos_on_a_corrected_path_replace_the_live_ones(
    db: Session, scan_files: tuple[Path, Path, list[dict[str, Any]]], tmp_path: Path
) -> None:
    _, out, frames = scan_files
    corrected = tmp_path / "corrected"
    shutil.copytree(out, corrected)
    document = json.loads((corrected / "photo.json").read_text())
    document["truePath"] = {"corrected": True}
    (corrected / "photo.json").write_text(json.dumps(document))
    head, scan = place(db, frames)
    scan.quality = "auto"
    db.commit()
    sensor = str(scan.sensor_id)
    summary = photo.publish(db, scan.capture_id, corrected)  # type: ignore[arg-type]
    after = current(db, head)
    assert summary["removed"] >= 4 and summary["tiles"] == 0
    assert not [k for k in after if k.startswith(f"kf:{sensor}:1")]
    assert f"kf:{sensor}:start0" in after  # where the scan began, right on either path
    assert f"mesh:{sensor}:1" in after


@pytest.mark.parametrize(
    ("reports", "queued"),
    [([True], True), ([False], False), ([True, False], False), ([True, True], True)],
)
def test_a_corrected_path_asks_for_photos_of_its_own(
    db: Session,
    scan_files: tuple[Path, Path, list[dict[str, Any]]],
    reports: list[bool],
    queued: bool,
) -> None:
    from app.services import jobs, scan_build

    _, _, frames = scan_files
    _, scan = place(db, frames)
    scan.quality = "auto"
    scan.stopped_at = STARTED + timedelta(seconds=20)
    assert scan.capture_id and not scan_build.lacks_photos(db, scan)
    job = Job(
        id=uuid4(),
        capture_id=scan.capture_id,
        recipe="photo-mesh",
        recipe_version="1",
        params={},
        status=RunStatus.COMPLETE,
    )
    db.add(job)
    db.flush()
    for ordinal, corrected in enumerate(reports):
        db.add(
            JobStep(
                job_id=job.id,
                stage_id=f"step{ordinal}",
                impl="any",
                ordinal=ordinal,
                metrics={"truePath": json.dumps({"corrected": corrected})},
            )
        )
    db.commit()
    assert scan_build.needs_photos(db, scan) is queued
    # Until the photos have followed, a link made on them is unsure by the path's error.
    assert scan_build.path_pending(db, scan) is queued
    job.status = jobs.ACTIVE_STATUSES[0]
    db.commit()
    assert scan_build.path_pending(db, scan)
    job.status = RunStatus.COMPLETE
    db.add(
        Job(
            id=uuid4(),
            capture_id=scan.capture_id,
            recipe="photo-fullres",
            recipe_version="1",
            params={},
            status=RunStatus.COMPLETE,
        )
    )
    db.commit()
    assert not scan_build.path_pending(db, scan)


def test_only_a_scan_that_lacks_photos_queues_them(
    db: Session,
    scan_files: tuple[Path, Path, list[dict[str, Any]]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from app.scripts import fill_photos as script
    from app.services import scan_build

    _, _, frames = scan_files
    capture = Capture(slug=f"hex-{uuid4()}", name="Office", kind=CaptureKind.VIDEO)
    capture.files = [
        CaptureFile(
            filename="capture.hexcap",
            content_type="application/x-hex-capture",
            storage_key=f"captures/{uuid4()}/capture.hexcap",
            status=UploadStatus.COMPLETE,
        )
    ]
    capture.metadata_ = {"bundleFormat": "hex-capture-v2"}
    head, scan = place(db, frames, capture=capture)
    assert scan.capture_id
    assert not scan_build.fill_photos(db, scan.capture_id)  # a Fast scan has its own pass
    scan.quality = "auto"
    scan.stopped_at = STARTED + timedelta(seconds=20)
    db.commit()
    assert not scan_build.fill_photos(db, scan.capture_id)
    lost(db, head, scan, keep=1)
    assert not scan_build.fill_photos(db, scan.capture_id)  # photos only, no video to read
    capture.metadata_ = {"bundleFormat": "hex-capture-v1"}
    db.commit()
    monkeypatch.setattr(script, "get_session_factory", lambda: lambda: db)
    monkeypatch.setattr("app.services.worker_wake.after_enqueue", lambda: None)
    key, upload = str(scan.id), str(scan.capture_id)
    script.main(["--scan", key])  # a dry run queues nothing
    assert not db.scalars(select(Job).where(Job.capture_id == scan.capture_id)).all()
    script.main(["--scan", key, "--apply"])
    out = capsys.readouterr().out
    assert out.endswith(f"{key}: queued\n{script.DONE}\n")
    assert upload not in out  # the log is public
    jobs = db.scalars(select(Job).where(Job.capture_id == capture.id)).all()
    assert [j.recipe for j in jobs] == ["photo-fullres"]
    assert not scan_build.fill_photos(db, scan.capture_id)  # once


def test_the_worker_runs_the_recipe_and_publishes(
    db: Session,
    sessions: sessionmaker[Session],
    storage: S3Storage,
    tmp_path: Path,
    scan_files: tuple[Path, Path, list[dict[str, Any]]],
) -> None:
    """End to end on the worker: the real recipe, its child process and the publish."""
    bundle_dir, _, frames = scan_files
    hexcap = tmp_path / "capture.hexcap"
    archive(bundle_dir, hexcap)
    capture = Capture(
        slug=f"hex-{uuid4()}",
        name="Office",
        kind=CaptureKind.VIDEO,
        metadata_={"bundleFormat": "hex-capture-v1"},
    )
    key = f"captures/{uuid4()}/capture.hexcap"
    storage.upload_file(key, hexcap, "application/x-hex-capture")
    capture.files = [
        CaptureFile(
            filename="capture.hexcap",
            content_type="application/x-hex-capture",
            bytes=hexcap.stat().st_size,
            storage_key=key,
            status=UploadStatus.COMPLETE,
        )
    ]
    head, scan = place(db, frames, capture=capture)
    job = Job(
        id=uuid4(), capture_id=capture.id, recipe="photo-fullres", recipe_version="1", params={}
    )
    db.add(job)
    db.commit()
    claimed(sessions, job)
    cfg = config(tmp_path, recipe_dir=PIPELINE / "recipes", impl_modules=())
    assert JobSupervisor(sessions, storage, cfg).run(job.id) == "complete"
    db.expire_all()
    done = db.get(Job, job.id)
    assert done is not None and done.status is RunStatus.COMPLETE, done.error if done else None
    layer = current(db, head)
    full = [e for e in layer.values() if e.source == "capture"]
    assert len([e for e in full if e.class_name == "keyframe"]) >= 5
    assert not [k for k in layer if k.startswith(f"kf:{scan.sensor_id}:1")]
    finished = db.get(Capture, capture.id)
    assert finished is not None and finished.status.value == "complete"


@pytest.mark.parametrize(
    ("params", "shown", "again"),
    [
        ({}, None, False),
        ({"photo": {"true_path": False}}, None, False),
        ({"photo": {"true_path": True}}, None, True),
        # A build that shows its finished model has better cameras; a quick one has not.
        ({}, "finished", True),
        ({}, "quick", False),
        ({}, "another", False),
    ],
)
def test_photos_on_a_corrected_path_measure_the_links_again(
    sessions: Any,
    storage: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    params: dict[str, Any],
    shown: str | None,
    again: bool,
) -> None:
    from app.services import place_graph, scan_build

    asked: list[bool] = []

    def realign_capture(*_: Any, again: bool) -> None:
        asked.append(again)

    monkeypatch.setattr(place_graph, "realign_capture", realign_capture)
    cfg = config(tmp_path, recipe_dir=PIPELINE / "recipes", impl_modules=())
    job = Job(
        id=uuid4(), capture_id=uuid4(), recipe="photo-fullres", recipe_version="1", params=params
    )
    surface = scan_build.Surface(uuid4() if shown == "another" else job.id, shown == "quick")
    monkeypatch.setattr(scan_build, "shown_build", lambda *_: surface if shown else None)
    with sessions() as db:
        JobSupervisor(sessions, storage, cfg)._realign(db, job)
    assert asked == [again]


def test_a_refusal_dead_letters_the_job_and_keeps_the_live_layer(
    db: Session,
    sessions: sessionmaker[Session],
    storage: S3Storage,
    tmp_path: Path,
    scan_files: tuple[Path, Path, list[dict[str, Any]]],
) -> None:
    bundle_dir, _, frames = scan_files
    hexcap = tmp_path / "capture.hexcap"
    archive(bundle_dir, hexcap)
    key = f"captures/{uuid4()}/capture.hexcap"
    storage.upload_file(key, hexcap, "application/x-hex-capture")
    capture = Capture(slug=f"hex-{uuid4()}", name="Office", kind=CaptureKind.VIDEO)
    capture.files = [
        CaptureFile(
            filename="capture.hexcap",
            content_type="application/x-hex-capture",
            bytes=hexcap.stat().st_size,
            storage_key=key,
            status=UploadStatus.COMPLETE,
        )
    ]
    head, _ = place(db, frames, noise=0.3, capture=capture)
    before = current(db, head).keys()
    job = Job(
        id=uuid4(), capture_id=capture.id, recipe="photo-fullres", recipe_version="1", params={}
    )
    db.add(job)
    db.commit()
    claimed(sessions, job)
    cfg = config(tmp_path, recipe_dir=PIPELINE / "recipes", impl_modules=())
    assert JobSupervisor(sessions, storage, cfg).run(job.id) == "error"
    db.expire_all()
    failed = db.get(Job, job.id)
    assert failed is not None and "photo layer refused" in (failed.error or "")
    assert current(db, head).keys() == before


def test_full_ids_belong_to_the_scan_sensor() -> None:
    # The ids the publisher writes parse back to the scan's sensor (scene_history.publisher).
    from app.services.scene_history import publisher

    sid = str(UUID(int=7))
    assert publisher(f"kf:{sid}:full00012") == sid
    assert publisher(f"tile:kf:{sid}:full00012") == sid


def test_a_retired_sensor_refuses(
    db: Session, scan_files: tuple[Path, Path, list[dict[str, Any]]]
) -> None:
    _, out, frames = scan_files
    _, scan = place(db, frames)
    phone = db.get(Sensor, scan.sensor_id)
    assert phone is not None
    phone.retired = True
    db.commit()
    with pytest.raises(photo.PhotoRefusedError, match="retired"):
        photo.publish(db, scan.capture_id, out)  # type: ignore[arg-type]
    db.rollback()


@pytest.mark.parametrize(
    "problem", ["running", "high", "empty", "sparse", "wrong_pose", "collision"]
)
def test_unsafe_replacements_leave_the_scene_alone(
    db: Session, scan_files: tuple[Path, Path, list[dict[str, Any]]], tmp_path: Path, problem: str
) -> None:
    _, out, frames = scan_files
    head, scan = place(db, frames[:6] if problem == "sparse" else frames)
    assert scan.capture_id is not None
    if problem == "running":
        scan.stopped_at = None
    elif problem == "high":
        scan.quality = "high"
    elif problem == "empty":
        document = json.loads((out / photo.DOCUMENT).read_text())
        document.update(keyframes=[], tiles=[])
        (tmp_path / photo.DOCUMENT).write_text(json.dumps(document))
        out = tmp_path
    elif problem == "wrong_pose":
        scan.pose = pose_of(np.eye(4))
    elif problem == "collision":
        entry = json.loads((out / photo.DOCUMENT).read_text())["keyframes"][0]
        key = f"kf:{scan.sensor_id}:full{entry['index']:05d}"
        revise(
            head.id,
            s.RevisionCreate(
                op="upsert", element=element(key, "keyframe", pose_of(PLACE), ["other"])
            ),
            db,
            get_settings(),
        )
    db.commit()
    before = current(db, head)
    with pytest.raises(photo.PhotoRefusedError):
        photo.publish(db, scan.capture_id, out)
    db.rollback()
    assert current(db, head) == before


def test_only_video_and_its_own_tiles_are_replaced(
    db: Session, scan_files: tuple[Path, Path, list[dict[str, Any]]]
) -> None:
    _, out, frames = scan_files
    head, scan = place(db, frames)
    assert scan.capture_id is not None
    sid, other = str(scan.sensor_id), str(uuid4())
    db.add(Sensor(id=UUID(other), scene_id=head.id, name="next", kind="phone", simulated=False))
    db.flush()
    db.add(SceneScan(scene_id=head.id, sensor_id=UUID(other)))
    db.commit()
    video = sorted(k for k in current(db, head) if k.startswith(f"kf:{sid}:1"))
    still = f"kf:{sid}:123"
    extra = [
        element(still, "keyframe", pose_of(PLACE), [sid]),
        element(f"kf:{sid}:custom", "keyframe", pose_of(PLACE), [sid]),
        element(f"kf:{other}:123", "keyframe", pose_of(PLACE), [other]),
        element(f"tile:{video[1]}", "spz", pose_of(PLACE), [video[1], still]),
        element(f"tile:{video[2]}", "spz", pose_of(PLACE), [video[2], f"kf:{other}:123"]),
        element(f"tile:kf:{sid}:custom", "spz", pose_of(PLACE), [video[3]]),
    ]
    for item in extra:
        revise(
            head.id,
            s.RevisionCreate(
                op="upsert",
                element=item,
                expected_version=0,
                preview_base64=preview(320 if item.id == still else 640),
            ),
            db,
            get_settings(),
        )
    before = current(db, head)
    photo.publish(db, scan.capture_id, out)
    db.commit()
    after = current(db, head)
    assert before.keys() - after.keys() == {*video, f"tile:{video[0]}"}
    for item in extra:
        assert before[item.id] == after[item.id]


@pytest.mark.parametrize("tile", [True, False])
def test_delayed_buildup_cannot_resurrect_live_layer(
    db: Session, scan_files: tuple[Path, Path, list[dict[str, Any]]], tile: bool
) -> None:
    _, out, frames = scan_files
    head, scan = place(db, frames)
    assert scan.capture_id is not None
    sid = str(scan.sensor_id)
    first = next(k for k in current(db, head) if k.startswith(f"kf:{sid}:1"))
    photo.publish(db, scan.capture_id, out)
    db.commit()
    item = (
        element(f"tile:{first}", "spz", pose_of(PLACE), [first])
        if tile
        else element(f"kf:{sid}:999", "keyframe", pose_of(PLACE), [sid])
    )
    with pytest.raises(ConflictError, match="replaced"):
        revise(
            head.id,
            s.RevisionCreate(
                op="upsert", element=item, expected_version=0, preview_base64=preview()
            ),
            db,
            get_settings(),
        )


def test_constant_speed_does_not_turn_clock_offset_into_a_place_shift(
    db: Session, scan_files: tuple[Path, Path, list[dict[str, Any]]], tmp_path: Path
) -> None:
    _, out, frames = scan_files
    # Only the interior of a constant-speed trajectory reached the live worker.
    # A time shift is indistinguishable from a translation unless the grant is used.
    linear = [dict(frame, transform=frame["transform"].copy()) for frame in frames]
    for frame in linear:
        t = arkit(frame)
        t[:3, :3] = np.eye(3)
        frame["transform"] = t.ravel().tolist()
    head, scan = place(db, linear[6:32])
    assert scan.capture_id is not None
    document = json.loads((out / photo.DOCUMENT).read_text())
    for row in document["trajectory"]:
        row[5:] = [0, 0, 0, 1]
    for kf in document["keyframes"]:
        kf["pose"][3:] = [0, 0, 0, 1]
    for entry in document["keyframes"] + document["tiles"]:
        (tmp_path / entry["file"]).symlink_to(out / entry["file"])
    (tmp_path / photo.DOCUMENT).write_text(json.dumps(document))
    photo.publish(db, scan.capture_id, tmp_path)
    db.commit()
    entry = document["keyframes"][0]
    kf = current(db, head)[f"kf:{scan.sensor_id}:full{entry['index']:05d}"]
    assert np.allclose(matrix(kf.pose), PLACE @ matrix(entry["pose"]))


def test_late_conflict_rolls_back_the_entire_publish(
    db: Session, scan_files: tuple[Path, Path, list[dict[str, Any]]]
) -> None:
    _, out, frames = scan_files
    head, scan = place(db, frames)
    assert scan.capture_id is not None
    first = json.loads((out / photo.DOCUMENT).read_text())["tiles"][0]["first"]
    key = f"tile:kf:{scan.sensor_id}:full{first:05d}"
    revise(
        head.id,
        s.RevisionCreate(op="upsert", element=element(key, "spz", pose_of(PLACE), ["other"])),
        db,
        get_settings(),
    )
    before, version = current(db, head), head.version
    with pytest.raises(photo.PhotoRefusedError):
        photo.publish(db, scan.capture_id, out)
    assert head.version == version and current(db, head) == before


def test_undo_restores_only_the_replaced_layer_and_keeps_history(
    db: Session, scan_files: tuple[Path, Path, list[dict[str, Any]]]
) -> None:
    from app.scripts import fullres_photo as script

    _, out, frames = scan_files
    head, scan = place(db, frames)
    assert scan.capture_id is not None
    before = current(db, head)
    photo.publish(db, scan.capture_id, out)
    db.commit()
    full = current(db, head)
    assert script.undo(db, scan, apply=False) == 8
    assert current(db, head) == full
    assert script.undo(db, scan, apply=True) == 8
    after = current(db, head)
    assert before.keys() == after.keys()
    for key, old in before.items():
        if key in full:
            assert after[key] == old
        else:
            assert after[key].version > old.version
            restored = db.get(ScenePreview, (head.id, after[key].version))
            original = db.get(ScenePreview, (head.id, old.version))
            assert restored and original and restored.content == original.content
    for e in full.values():
        assert db.get(ScenePreview, (head.id, e.version))
    with pytest.raises(ConflictError):
        script.undo(db, scan, apply=True)


def test_undo_refuses_a_later_edit(
    db: Session, scan_files: tuple[Path, Path, list[dict[str, Any]]]
) -> None:
    from app.scripts import fullres_photo as script

    _, out, frames = scan_files
    head, scan = place(db, frames)
    assert scan.capture_id is not None
    photo.publish(db, scan.capture_id, out)
    db.commit()
    edited = next(e for e in current(db, head).values() if e.source == "capture")
    revise(head.id, s.RevisionCreate(op="remove", id=edited.id), db, get_settings())
    before = current(db, head)
    with pytest.raises(ConflictError):
        script.undo(db, scan, apply=True)
    assert current(db, head) == before
