from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.main import create_app
from app.models import BundleSegment, Capture, CaptureDevice
from app.models.account import FOUNDER_ACCOUNT_ID, Account, AuditEvent, Membership
from app.models.privacy import Consent
from app.models.scene import Scene, SceneScan
from app.services import phone_key
from tests.test_organizations import V, profile, team
from tests.test_phone_app_access import BUNDLE, KEY, PHONE
from tests.test_privacy import P, fresh, home
from tests.test_privacy import rights as rights
from tests.test_privacy import settings as settings

PATH = V + "/guest-scans/import"
INSTANCE = "X-Hex-Phone-Instance"


def register(api: TestClient, settings: Settings) -> tuple[UUID, str, str]:
    settings.api_phone_key_hash = phone_key.hash_key(KEY, salt=b"test-app-key", iterations=1000)
    settings.api_phone_daily_captures = 100
    device = str(uuid4())
    path = V + "/captures/bundles/" + str(uuid4())
    h = {**PHONE, INSTANCE: device, "X-Recording-Consent": "1"}
    result = api.put(path, headers=h, json=BUNDLE)
    assert result.is_success, result.status_code
    return UUID(result.json()["id"]), device, path


def agree(api: TestClient, h: dict[str, str]) -> None:
    assert api.post(
        P,
        headers=h,
        json={"type": "recording", "surface": "phone", "version": "1", "enabled": True},
    ).is_success


def test_import(rights: TestClient, settings: Settings, db: Session) -> None:
    assert (
        PATH
        not in create_app(settings.model_copy(update={"data_export": False})).openapi()["paths"]
    )
    capture, device, path = register(rights, settings)
    receipt = db.scalars(select(Consent).where(Consent.guest_capture_id == capture)).one()
    assert (receipt.surface, receipt.document, receipt.version) == ("phone", "Recording", "1")
    h = fresh(rights)
    own = home(rights, h)
    who = UUID(profile(rights, h)["id"])
    destination = team(rights, h)
    org = UUID(destination["X-Organization"])
    body = {"captureId": str(capture), "organizationId": str(org), "confirmed": True}
    bound = {**destination, INSTANCE: device}

    def move(headers: dict[str, str]) -> int:
        return rights.post(PATH, headers=headers, json=body).status_code

    assert move(bound) == 403
    assert move({**bound, "X-Recording-Consent": "1"}) == 403
    agree(rights, h)
    assert move(destination) == 404
    assert move({**destination, INSTANCE: str(uuid4())}) == 404
    assert move({**h, INSTANCE: device, "X-Organization": str(own)}) == 403
    assert move({**PHONE, INSTANCE: device}) in (401, 403)
    assert rights.post(PATH, headers=bound, json={**body, "confirmed": False}).status_code == 422
    assert rights.post(PATH, headers=bound, json={**body, "confirmed": 1}).status_code == 422
    member = db.get_one(Membership, (org, who))
    member.role = "viewer"
    db.commit()
    assert move(bound) == 403
    member.role = "owner"
    db.commit()
    assert db.get_one(Capture, capture).owner_id == FOUNDER_ACCOUNT_ID
    db.rollback()
    assert move(bound) == 200
    assert move(bound) == 404
    assert db.get_one(Capture, capture).owner_id == org != own
    events = list(
        db.scalars(
            select(AuditEvent).where(
                AuditEvent.target_id == capture, AuditEvent.action == "recording.imported"
            )
        )
    )
    assert len(events) == 1 and events[0].account_id == org and events[0].actor_id == who
    assert db.get_one(CaptureDevice, capture).device_hash != device
    assert not rights.put(
        path, headers={**PHONE, INSTANCE: device, "X-Recording-Consent": "1"}, json=BUNDLE
    ).is_success
    assert rights.put(path, headers=bound, json=BUNDLE).is_success


def test_source(rights: TestClient, settings: Settings, db: Session) -> None:
    h = fresh(rights)
    org = home(rights, h)
    agree(rights, h)
    for failure in (
        "unbound",
        "foreign",
        "site",
        "other_origin",
        "expired",
        "linked",
        "segment",
        "legacy",
        "format",
        "live",
        "other_site",
        "read_only",
    ):
        check_source(rights, settings, db, failure, h, org)


def check_source(
    rights: TestClient, settings: Settings, db: Session, failure: str, h: dict[str, str], org: UUID
) -> None:
    capture, device, path = register(rights, settings)
    row = db.get_one(Capture, capture)
    bundle_id = UUID(path.split("/")[-1])
    if failure == "legacy":
        db.delete(db.scalars(select(Consent).where(Consent.guest_capture_id == capture)).one())
    if failure == "linked":
        place = Scene(owner_id=FOUNDER_ACCOUNT_ID, name="Other")
        db.add(place)
        db.flush()
        db.add(SceneScan(scene_id=place.id, capture_id=capture))
    if failure == "segment":
        db.add(
            BundleSegment(
                bundle_id=bundle_id, storage_key="segment", device_hash="other", bytes=3, members=[]
            )
        )
    if failure == "format":
        row.metadata_ = {**row.metadata_, "bundleFormat": "unknown"}
    if failure == "live":
        row.metadata_ = {**row.metadata_, "liveScan": str(uuid4())}
    if failure == "other_site":
        from app.models import Site

        site = Site(
            slug="sample",
            name="Example",
            boundary="SRID=4326;MULTIPOLYGON(((0 0,0 1,1 1,1 0,0 0)))",
            centroid="SRID=4326;POINT(0.5 0.5)",
        )
        db.add(site)
        db.flush()
        row.site_id = site.id
    if failure == "unbound":
        db.delete(db.get_one(CaptureDevice, capture))
    if failure == "foreign":
        row.owner_id = home(rights, fresh(rights, "another"))
    if failure == "site":
        row.metadata_ = {**row.metadata_, "siteId": str(uuid4())}
    if failure == "other_origin":
        row.metadata_ = {**row.metadata_, "origin": "web"}
    if failure == "read_only":
        settings.billing = "test"
        db.get_one(Account, org).billing_state = {"test": {"status": "Read only"}}
    if failure == "expired":
        from app.models.base import utcnow

        row.recording_expired_at = utcnow()
    old = row.owner_id
    db.commit()
    r = rights.post(
        PATH,
        headers={**h, INSTANCE: device},
        json={"organizationId": str(org), "confirmed": True, "captureId": str(capture)},
    )
    assert r.status_code == (403 if failure == "read_only" else 404)
    db.refresh(row)
    assert row.owner_id == old


def test_race(rights: TestClient, settings: Settings, db: Session) -> None:
    capture, device, _ = register(rights, settings)
    headers = [fresh(rights, name) for name in ["first", "second"]]
    ids = [home(rights, h) for h in headers]
    for h in headers:
        agree(rights, h)
    barrier = Barrier(2)

    def move(i: int) -> int:
        barrier.wait()
        return rights.post(
            PATH,
            headers={**headers[i], INSTANCE: device},
            json={"captureId": str(capture), "organizationId": str(ids[i]), "confirmed": True},
        ).status_code

    with ThreadPoolExecutor(2) as pool:
        outcomes = list(pool.map(move, range(2)))
    assert sorted(outcomes) == [200, 404]
    assert db.get_one(Capture, capture).owner_id == ids[outcomes.index(200)]


def test_late_binding(rights: TestClient, settings: Settings, db: Session) -> None:
    settings.api_phone_key_hash = phone_key.hash_key(KEY, salt=b"test-app-key", iterations=1000)
    settings.api_phone_daily_captures = 100
    path = V + "/captures/bundles/" + str(uuid4())
    h = {**PHONE, "X-Recording-Consent": "1"}
    first = rights.put(path, headers=h, json=BUNDLE)
    assert first.is_success
    later = str(uuid4())
    assert rights.put(path, headers={**h, INSTANCE: later}, json=BUNDLE).is_success
    customer = fresh(rights)
    agree(rights, customer)
    body = {
        "captureId": first.json()["id"],
        "organizationId": str(home(rights, customer)),
        "confirmed": True,
    }
    assert rights.post(PATH, headers={**customer, INSTANCE: later}, json=body).status_code == 404


def test_locked(
    rights: TestClient, settings: Settings, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import text
    from sqlalchemy.exc import OperationalError

    from app.services import usage

    capture, device, path = register(rights, settings)
    key = int.from_bytes(UUID(path.split("/")[-1]).bytes[:8], "big", signed=True)
    h = fresh(rights)
    org = home(rights, h)
    agree(rights, h)
    spent = usage.spend
    locked = False

    def check(*args: object, **kwargs: object) -> None:
        nonlocal locked
        with Session(db.get_bind()) as contender:
            assert not contender.scalar(
                text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": key}
            )
            with pytest.raises(OperationalError) as exc:
                contender.scalar(
                    select(Capture.id).where(Capture.id == capture).with_for_update(nowait=True)
                )
            assert getattr(exc.value.orig, "sqlstate", None) == "55P03"
        locked = True
        spent(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(usage, "spend", check)
    body = {"captureId": str(capture), "organizationId": str(org), "confirmed": True}
    assert rights.post(PATH, headers={**h, INSTANCE: device}, json=body).is_success
    assert locked


def test_import_storage(rights: TestClient, settings: Settings, db: Session) -> None:
    from app.models import CaptureFile
    from tests.test_billing_limits import options

    capture, device, _ = register(rights, settings)
    h = fresh(rights)
    org = home(rights, h)
    agree(rights, h)
    settings.billing = "test"
    settings.billing_plans = options().billing_plans
    db.get_one(Account, org).billing_state = {"test": {"status": "Active", "plan": "team"}}
    file = CaptureFile(capture_id=capture, filename="scan", storage_key="captures/scan", bytes=11)
    db.add(file)
    db.commit()
    body = {"captureId": str(capture), "organizationId": str(org), "confirmed": True}
    headers = {**h, INSTANCE: device}
    assert rights.post(PATH, headers=headers, json=body).status_code == 429
    assert db.get_one(Capture, capture).owner_id == FOUNDER_ACCOUNT_ID
    file.bytes = 10
    db.commit()
    assert rights.post(PATH, headers=headers, json=body).is_success
    db.expire_all()
    moved = db.get_one(Capture, capture)
    assert moved.owner_id == org
    assert "origin" not in moved.metadata_
