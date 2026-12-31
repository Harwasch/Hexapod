"""Activity belongs to the same transaction as the action it describes."""

from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Capture, CaptureFile, Report
from app.models.account import AuditEvent
from app.models.base import utcnow
from app.models.enums import CaptureKind, CaptureStatus, UploadStatus
from app.services import data_export, full_delete
from app.storage import S3Storage, get_storage
from tests.test_privacy import P, fresh, home
from tests.test_privacy import rights as rights
from tests.test_privacy import settings as settings
from tests.test_rights_deletion import Fake
from tests.test_rights_records import EMAIL, submission
from tests.test_scan_lockdown import bearer


def test_staff_activity(
    rights: TestClient, db: Session, settings: Settings, storage: S3Storage
) -> None:
    rights.app.dependency_overrides[get_storage] = lambda: storage  # type: ignore[attr-defined]
    op = bearer(settings.api_write_token or "")
    row = submission(db, storage)
    report = Report(email=EMAIL, reason="content")
    db.add(report)
    db.commit()
    start = db.scalar(select(func.max(AuditEvent.id))) or 0
    url = P + "/records"
    for action in ("find", "export", "delete") * 2:
        assert rights.post(
            url, headers=op, json={"action": action, "email": EMAIL, "reason": "Customer request"}
        ).is_success
    events = db.scalars(
        select(AuditEvent).where(AuditEvent.actor_kind == "staff", AuditEvent.id > start)
    ).all()
    for action in ("find", "export", "delete", "purged"):
        assert any(e.action == "request." + action and e.target_id == row.id for e in events)
        assert any(e.action == "report." + action and e.target_id == report.id for e in events)
    assert {e.action for e in events if e.target_id is None} == {
        "records.find",
        "records.export",
        "records.delete",
    }
    assert all(e.detail == {} for e in events)


def test_lifecycle_activity(
    rights: TestClient, db: Session, settings: Settings, storage: S3Storage
) -> None:
    from app.models.account import Account

    h = fresh(rights, "person")
    org = home(rights, h)
    for enabled in [True, False]:
        assert rights.post(
            P, headers=h, json={"type": "recording", "version": "1", "enabled": enabled}
        ).is_success
    assert rights.post(P, headers=h, json={"type": "export"}).is_success
    account = db.get_one(Account, org)
    account.kind = "team"
    db.commit()
    assert data_export.work(db, settings, [storage])
    account.kind = "personal"
    db.commit()
    assert rights.post(P, headers=h, json={"type": "delete"}).is_success
    assert rights.post(P + "/cancel", headers=h, json={}).is_success
    old = utcnow() - timedelta(days=32)
    capture = Capture(
        owner_id=org,
        kind=CaptureKind.VIDEO,
        name="Clip",
        slug=uuid4().hex,
        status=CaptureStatus.COMPLETE,
        created_at=old,
    )
    db.add(capture)
    db.flush()
    key = f"captures/{capture.id}/raw.mov"
    db.add(
        CaptureFile(
            capture_id=capture.id,
            filename="raw.mov",
            storage_key=key,
            status=UploadStatus.COMPLETE,
            created_at=old,
        )
    )
    account.settings = {"rawDays": 30}
    storage.put_object(key, b"clip", "video/mp4")
    db.commit()
    full_delete.expire_raw(db, settings, [storage], utcnow())
    db.commit()
    assert rights.post(P, headers=h, json={"type": "delete"}).is_success
    assert (
        full_delete.finish_accounts(
            db, utcnow() + timedelta(days=8), stores=[storage], settings=settings, eraser=Fake()
        )
        == 1
    )
    db.commit()
    actions = set(db.scalars(select(AuditEvent.action).where(AuditEvent.account_id == org)))
    assert {
        "consent.given",
        "consent.withdrawn",
        "export.failed",
        "account.deleted",
        "person.deleted",
        "account.restored",
        "person.restored",
        "recording.expired",
        "person.purged",
        "account.purged",
    } <= actions


def test_archive_subject(
    rights: TestClient, db: Session, settings: Settings, storage: S3Storage
) -> None:
    import io
    import json
    from zipfile import ZipFile

    from app.models.account import Person
    from app.models.privacy import DataExport

    h = fresh(rights, "first")
    other = fresh(rights, "second")
    people = {person.email: person for person in db.scalars(select(Person))}
    one = people["first@example.com"]
    two = people["second@example.com"]
    org = home(rights, h)
    one.photo_key = f"people/{one.id}/profile"
    storage.put_object(one.photo_key, b"portrait", "image/jpeg")
    for who, action, kind in [
        (one, "first.action", "person"),
        (two, "other.action", "person"),
        (one, "key.action", "key"),
    ]:
        db.add(
            AuditEvent(actor_id=who.id, account_id=org, action=action, actor_kind=kind, detail={})
        )
    db.commit()
    assert rights.post(
        P,
        headers=h,
        json={"type": "recording", "version": "1", "enabled": True, "surface": "phone"},
    ).is_success
    assert rights.post(
        P, headers=other, json={"type": "provider", "version": "2", "enabled": True}
    ).is_success
    assert rights.post(P, headers=h, json={"type": "export"}).is_success
    assert data_export.work(db, settings, [storage])
    job = db.scalars(select(DataExport)).one()
    with ZipFile(
        io.BytesIO(storage.get_object(data_export.prefix(job) + str(job.parts[0]) + ".zip"))
    ) as z:
        assert z.read(one.photo_key) == b"portrait"
        assert json.loads(z.read("profile.json"))["id"] == str(one.id)
        (choice,) = json.loads(z.read("consents.json"))
        assert choice["document"] == "Recording" and choice["surface"] == "phone"
        actions = {event["action"] for event in json.loads(z.read("activity.json"))}
        assert (
            "first.action" in actions
            and "other.action" not in actions
            and "key.action" not in actions
        )
