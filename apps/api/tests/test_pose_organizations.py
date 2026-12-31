"""Organization boundaries for published cameras and the correction command."""

import gzip
import json
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.api.v1.draw import scan_snapshot
from app.config import get_settings
from app.models import Capture, Job
from app.models.account import GUEST_ACCOUNT_ID, Account, AuditEvent
from app.models.base import utcnow
from app.models.scene import PhotoPose, Scene, SceneScan, Sensor
from app.scripts import photo_poses as correction
from app.services.errors import NotFoundError
from app.worker import mesh_publish, photo_poses
from tests.test_photo_poses import build
from tests.test_scan_mesh import levels, mesh_place


@pytest.fixture(autouse=True)
def organizations(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "organizations", True)


def personal_scan(db: Session) -> tuple[Scene, SceneScan, Capture]:
    head, scan, capture = mesh_place(db)
    owner = Account()
    db.add(owner)
    db.flush()
    head.owner_id = capture.owner_id = owner.id
    db.commit()
    return head, scan, capture


def sidecar(root: Path, job_id: UUID | None = None) -> None:
    if job_id:
        root = root / "runs" / str(job_id) / "mesh/real"
    root.mkdir(parents=True, exist_ok=True)
    doc = {
        "schema": "photo-poses/1",
        "first": False,
        "trajectory": [[0, 1, 0, 0, 0, 0, 0, 0, 1]],
        "frames": [{"status": "rejected", "us": 1000000}],
    }
    (root / photo_poses.FILE).write_bytes(gzip.compress(json.dumps(doc).encode()))


def pose(job: UUID, capture: UUID) -> PhotoPose:
    return PhotoPose(
        job_id=job, capture_id=capture, frame_us=1, frame_index=0, first=False, status="rejected"
    )


@pytest.mark.parametrize("state", ["suspended", "owner", "place", "scan", "capture", "phone"])
def test_active_correction(db: Session, tmp_path: Path, state: str) -> None:
    head, scan, capture = personal_scan(db)
    job = build(db, capture.id)
    sidecar(tmp_path, job.id)
    owner = db.get_one(Account, head.owner_id)
    if state == "suspended":
        owner.suspended_at = utcnow()
    elif state == "owner":
        owner.deleted_at = utcnow()
    elif state == "place":
        head.deleted_at = utcnow()
    elif state == "scan":
        scan.deleted_at = utcnow()
    elif state == "capture":
        capture.owner_id = GUEST_ACCOUNT_ID
    else:
        db.get_one(Sensor, scan.sensor_id).retired = True
    db.flush()
    with pytest.raises(ValueError, match="unavailable"):
        correction.backfill(db, job.id, tmp_path, apply=True)
    assert db.scalar(select(PhotoPose)) is None


def test_correction_storage(db: Session, tmp_path: Path) -> None:
    _, scan, capture = personal_scan(db)
    job = build(db, capture.id)
    scan.deleted_at = utcnow()
    db.flush()
    store = Mock()
    store.head_object.return_value = None
    with pytest.raises(ValueError, match="unavailable"):
        correction.fetch(db, store, job.id, tmp_path)
    store.head_object.assert_not_called()


@pytest.mark.parametrize("change", ["transfer", "deleted"])
def test_correction_binding(
    db: Session, engine: Engine, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    head, scan, capture = personal_scan(db)
    job_id = build(db, capture.id).id
    db.commit()

    def fetch(db: Session, storage: object, key: UUID, root: Path) -> None:
        sidecar(root, key)
        with Session(engine) as other, other.begin():
            if change == "deleted":
                other.get_one(SceneScan, scan.id).deleted_at = utcnow()
            else:
                other.get_one(Scene, head.id).owner_id = GUEST_ACCOUNT_ID
                other.get_one(Capture, capture.id).owner_id = GUEST_ACCOUNT_ID

    monkeypatch.setattr(correction, "fetch", fetch)
    with pytest.raises(ValueError, match="unavailable"):
        correction.recover(db, Mock(), job_id, apply=True)
    assert db.scalar(select(PhotoPose)) is None


def test_correction_events(db: Session, tmp_path: Path) -> None:
    head, scan, capture = personal_scan(db)
    job_id = build(db, capture.id).id
    sidecar(tmp_path, job_id)
    events = select(AuditEvent.action).where(
        AuditEvent.account_id == head.owner_id,
        AuditEvent.actor_kind == "staff",
        AuditEvent.target_id == scan.id,
    )
    assert correction.backfill(db, job_id, tmp_path).total() == 1
    assert not db.scalar(events)
    assert correction.backfill(db, job_id, tmp_path, apply=True).total() == 1
    assert not correction.backfill(db, job_id, tmp_path, apply=True)
    assert correction.undo(db, job_id) == 1
    assert list(db.scalars(events)) == ["scan.poses.corrected"]
    assert correction.undo(db, job_id, apply=True) == 1
    assert sorted(db.scalars(events)) == ["scan.poses.corrected", "scan.poses.removed"]


def test_correction_undo(db: Session) -> None:
    _, scan, capture = personal_scan(db)
    job_id = build(db, capture.id).id
    db.add(pose(job_id, capture.id))
    scan.deleted_at = utcnow()
    db.flush()
    with pytest.raises(ValueError, match="unavailable"):
        correction.undo(db, job_id, apply=True)
    assert db.scalar(select(PhotoPose))


def test_mixed_rows(db: Session, tmp_path: Path) -> None:
    _, _, capture = personal_scan(db)
    _, _, foreign = personal_scan(db)
    foreign.owner_id = GUEST_ACCOUNT_ID
    job_id = build(db, capture.id).id
    db.add(pose(job_id, foreign.id))
    db.flush()
    sidecar(tmp_path, job_id)
    assert correction.backfill(db, job_id, tmp_path, apply=True).total() == 1
    assert correction.undo(db, job_id, apply=True) == 1
    assert db.scalar(select(PhotoPose.capture_id)) == foreign.id


def test_legacy_correction(db: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "organizations", False)
    head, scan, capture = personal_scan(db)
    job_id = build(db, capture.id).id
    db.get_one(Account, head.owner_id).suspended_at = utcnow()
    sidecar(tmp_path, job_id)
    assert correction.backfill(db, job_id, tmp_path, apply=True).total() == 1
    assert correction.undo(db, job_id, apply=True) == 1
    assert not db.scalar(select(AuditEvent).where(AuditEvent.target_id == scan.id))


def test_published_job(db: Session, tmp_path: Path) -> None:
    _, _, capture = personal_scan(db)
    _, _, foreign = personal_scan(db)
    foreign.owner_id = GUEST_ACCOUNT_ID
    job = build(db, foreign.id)
    directory = levels(tmp_path / "levels", [0])
    sidecar(directory)
    with pytest.raises(mesh_publish.MeshRefusedError):
        mesh_publish.publish(db, capture.id, job.id, directory)
    assert db.scalar(select(PhotoPose)) is None


def test_draw_bound_capture(db: Session, tmp_path: Path) -> None:
    head, scan, capture = mesh_place(db)
    job = build(db, capture.id)
    directory = levels(tmp_path / "levels", [0])
    sidecar(directory)
    mesh_publish.publish(db, capture.id, job.id, directory)
    assert db.scalar(select(PhotoPose))
    assert scan_snapshot(head.id, db)["scans"]
    capture.owner_id = GUEST_ACCOUNT_ID
    db.flush()
    with pytest.raises(NotFoundError):
        scan_snapshot(head.id, db)
    scan.deleted_at = utcnow()
    db.flush()
    assert scan_snapshot(head.id, db) == {"scans": [], "elements": []}


def test_fullres_binding(db: Session) -> None:
    _, scan, capture = personal_scan(db)
    _, _, other = personal_scan(db)
    valid = build(db, capture.id).id
    foreign = build(db, other.id).id
    right, wrong = pose(valid, capture.id), pose(foreign, capture.id)
    db.add_all([right, wrong])
    db.flush()
    doc = {"keyframes": [{"t": 1e-6, "index": 0}], "trajectory": [[0, 1e-6]]}
    photo_poses.fullres(db, capture.id, str(scan.sensor_id), doc)
    assert right.element_id and not wrong.element_id
    right.element_id = None
    db.flush()
    photo_poses.fullres(db, capture.id, "different", doc)
    assert not right.element_id
    scan.deleted_at = utcnow()
    db.flush()
    photo_poses.fullres(db, capture.id, str(scan.sensor_id), doc)
    assert not right.element_id


def test_pose_cascade(db: Session) -> None:
    from sqlalchemy import delete

    _, _, capture = personal_scan(db)
    job = build(db, capture.id)
    db.add(pose(job.id, capture.id))
    db.flush()
    db.execute(delete(Job).where(Job.id == job.id))
    assert db.scalar(select(PhotoPose)) is None


@pytest.mark.parametrize("case", ["recipe", "focus", "sensor"])
def test_correction_job(db: Session, tmp_path: Path, case: str) -> None:
    _, scan, capture = personal_scan(db)
    other, _, _ = personal_scan(db)
    job = build(db, capture.id)
    if case == "recipe":
        job.recipe = "photo-fullres"
    elif case == "focus":
        job.params = {"mesh": {"focus": {"radius": 1}}}
    else:
        db.get_one(Sensor, scan.sensor_id).scene_id = other.id
    db.flush()
    store = Mock()
    store.head_object.return_value = None
    with pytest.raises(ValueError, match="unavailable"):
        correction.fetch(db, store, job.id, tmp_path)
    store.head_object.assert_not_called()


def test_correction_write_lock(
    db: Session, engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import OperationalError

    head, scan, capture = personal_scan(db)
    key = build(db, capture.id).id
    db.commit()
    sidecar(tmp_path, key)
    original = photo_poses.replace

    def replace(session: Session, job: UUID, cap: UUID, rows: list[PhotoPose]) -> None:
        with Session(engine) as other:
            for row in (
                head,
                scan,
                capture,
                db.get_one(Account, head.owner_id),
                db.get_one(Sensor, scan.sensor_id),
                db.get_one(Job, key),
            ):
                with pytest.raises(OperationalError) as caught:
                    other.get(type(row), row.id, with_for_update={"nowait": True})
                assert getattr(caught.value.orig, "sqlstate", None) == "55P03"
                other.rollback()
        original(session, job, cap, rows)

    monkeypatch.setattr(photo_poses, "replace", replace)
    assert correction.backfill(db, key, tmp_path, apply=True).total() == 1


@pytest.mark.parametrize("case", ["deleted", "mismatch"])
def test_publish_sidecar(db: Session, engine: Engine, tmp_path: Path, case: str) -> None:
    _, scan, capture = personal_scan(db)
    _, _, foreign = personal_scan(db)
    key = build(db, foreign.id if case == "mismatch" else capture.id).id
    if case == "deleted":
        scan.deleted_at = utcnow()
    db.add(pose(key, capture.id))
    db.commit()  # release the new job's foreign-key locks before testing publication
    sidecar(tmp_path)
    photo_poses.publish(db, scan, key, False, tmp_path)
    assert db.scalar(select(PhotoPose.frame_us)) == 1
    # Refusing a mismatched job should never lock the other tenant's capture.
    with Session(engine) as other:
        assert other.get_one(Capture, foreign.id, with_for_update={"nowait": True})


def test_old_publisher(db: Session, tmp_path: Path) -> None:
    from app.models.scene import SceneEvent

    head, scan, capture = personal_scan(db)
    _, moved, _ = personal_scan(db)
    moved.deleted_at = utcnow()
    db.add(
        SceneEvent(
            scene_id=head.id,
            time=utcnow(),
            version=1,
            kind="departed",
            element_refs=[],
            payload={"scan": {"id": str(moved.id), "sensorId": str(scan.sensor_id)}},
        )
    )
    key = build(db, capture.id).id
    sidecar(tmp_path, key)
    with pytest.raises(ValueError, match="unavailable"):
        correction.backfill(db, key, tmp_path)


def test_one_command_one_tenant(
    db: Session, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.orm import sessionmaker

    _, _, a = personal_scan(db)
    _, _, b = personal_scan(db)
    first = build(db, a.id).id
    second = build(db, b.id).id
    db.add_all([pose(first, a.id), pose(second, b.id)])
    db.commit()
    monkeypatch.setattr(correction.os, "nice", lambda _: 0)
    monkeypatch.setattr(correction, "die_first", lambda: None)
    monkeypatch.setattr(correction.logging, "disable", lambda: None)
    monkeypatch.setattr(correction, "get_session_factory", lambda: sessionmaker(engine))
    with pytest.raises(SystemExit) as result:
        correction.main(["--job", str(first), "--job", str(second), "--apply", "--undo"])
    assert result.value.code
    assert set(db.scalars(select(PhotoPose.job_id))) == {first, second}
    correction.main(["--job", str(first), "--apply", "--undo"])
    assert list(db.scalars(select(PhotoPose.job_id))) == [second]


@pytest.mark.parametrize("action", ["undo", "recover"])
def test_command_holds_selection(
    db: Session, engine: Engine, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    from sqlalchemy.orm import sessionmaker

    head, _, capture = personal_scan(db)
    job_id = build(db, capture.id).id
    db.add(pose(job_id, capture.id))
    db.commit()
    monkeypatch.setattr(correction.os, "nice", lambda _: 0)
    monkeypatch.setattr(correction, "die_first", lambda: None)
    monkeypatch.setattr(correction.logging, "disable", lambda: None)
    monkeypatch.setattr(correction, "get_session_factory", lambda: sessionmaker(engine))
    storage = Mock()
    storage.head_object.return_value = None
    monkeypatch.setattr(correction, "get_storage", lambda: storage)
    original = getattr(correction, action)

    def transfer(*args: object, **kwargs: object) -> object:
        head.owner_id = capture.owner_id = GUEST_ACCOUNT_ID
        db.commit()
        return original(*args, **kwargs)

    monkeypatch.setattr(correction, action, transfer)
    with pytest.raises(SystemExit) as result:
        correction.main(
            ["--job", str(job_id), "--apply"] + (["--undo"] if action == "undo" else [])
        )
    assert result.value.code
    assert db.scalar(select(PhotoPose))
    storage.head_object.assert_not_called()
