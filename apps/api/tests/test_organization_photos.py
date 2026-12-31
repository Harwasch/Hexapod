"""Automatic photo repair and operator runs follow the current place and scan."""

from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import CaptureFile
from app.models.account import GUEST_ACCOUNT_ID, Account, AuditEvent
from app.models.base import utcnow
from app.models.enums import UploadStatus
from app.scripts import fill_photos, fullres_photo
from app.services import scan_build
from app.services.errors import NotFoundError
from app.worker import mesh_publish, photo
from tests.test_scan_mesh import levels, mesh_place
from tests.test_worker_photo import lost, place
from tests.test_worker_photo import scan_files as scan_files


@pytest.fixture(autouse=True)
def organizations(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "organizations", True)


@pytest.mark.parametrize("state", ["place", "suspended", "owner", "scan", "mismatch"])
def test_photo_repair_requires_active_owner(db: Session, state: str) -> None:
    head, scan, capture = mesh_place(db)
    owner = db.get_one(Account, head.owner_id)
    if state == "place":
        head.deleted_at = utcnow()
    elif state == "scan":
        scan.deleted_at = utcnow()
    elif state == "mismatch":
        capture.owner_id = GUEST_ACCOUNT_ID
    elif state == "owner":
        owner.deleted_at = utcnow()
    else:
        owner.suspended_at = utcnow()
    db.flush()
    assert not scan_build.needs_photos(db, scan)
    with pytest.raises(NotFoundError):
        fullres_photo.scans(db, head.id, scan.id)


def test_photo_repair_audited(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    head, scan, capture = mesh_place(db)
    capture.files = [
        CaptureFile(
            filename="capture.hexcap",
            content_type="application/x-hex-capture",
            storage_key=f"captures/{capture.id}/capture.hexcap",
            status=UploadStatus.COMPLETE,
        )
    ]
    capture.metadata_ = {"bundleFormat": "hex-capture-v1"}
    db.commit()
    monkeypatch.setattr(fill_photos, "get_session_factory", lambda: lambda: db)
    monkeypatch.setattr("app.services.worker_wake.after_enqueue", lambda: None)
    fill_photos.main(["--scan", str(scan.id), "--apply"])
    assert (
        db.scalar(
            select(AuditEvent.actor_kind).where(
                AuditEvent.target_id == scan.id,
                AuditEvent.account_id == head.owner_id,
                AuditEvent.action == "scan.photos.queued",
            )
        )
        == "staff"
    )


def test_photo_publish(db: Session, scan_files: tuple[Path, Path, list[dict[str, Any]]]) -> None:
    _, out, frames = scan_files
    head, scan = place(db, frames)
    lost(db, head, scan, keep=1)
    assert scan.capture_id
    account = db.get_one(Account, head.owner_id)
    account.suspended_at = utcnow()
    db.flush()
    with pytest.raises(photo.PhotoRefusedError):
        photo.publish(db, scan.capture_id, out)
    account.suspended_at = None
    db.flush()
    photo.publish(db, scan.capture_id, out)
    db.flush()
    assert (
        db.scalar(
            select(AuditEvent.actor_kind).where(
                AuditEvent.target_id == scan.id,
                AuditEvent.account_id == head.owner_id,
                AuditEvent.action == "scan.photos.published",
            )
        )
        == "system"
    )


def test_mesh_publish(db: Session, tmp_path: Path) -> None:
    head, scan, capture = mesh_place(db)
    output = levels(tmp_path / "levels", [0, 1])
    account = db.get_one(Account, head.owner_id)
    account.suspended_at = utcnow()
    db.flush()
    with pytest.raises(mesh_publish.MeshRefusedError):
        mesh_publish.publish(db, capture.id, uuid4(), output)
    account.suspended_at = None
    db.flush()
    mesh_publish.publish(db, capture.id, uuid4(), output)
    db.flush()
    assert (
        db.scalar(
            select(AuditEvent.actor_kind).where(
                AuditEvent.target_id == scan.id,
                AuditEvent.account_id == head.owner_id,
                AuditEvent.action == "scan.mesh.published",
            )
        )
        == "system"
    )


def test_operator_restores_photos(
    db: Session, scan_files: tuple[Path, Path, list[dict[str, Any]]]
) -> None:
    _, out, frames = scan_files
    head, scan = place(db, frames)
    assert scan.capture_id
    photo.publish(db, scan.capture_id, out)
    db.commit()
    restored = select(AuditEvent.actor_kind).where(
        AuditEvent.target_id == scan.id,
        AuditEvent.account_id == head.owner_id,
        AuditEvent.action == "scan.photos.restored",
    )
    assert fullres_photo.undo(db, scan, apply=False) > 0
    assert not db.scalar(restored)
    assert fullres_photo.undo(db, scan, apply=True) > 0
    assert db.scalar(restored) == "staff"
