from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.models import Capture, CaptureKind, Report, ScanRequest, Site
from app.models.account import Account, DeletionReceipt, Membership, Person
from app.models.base import utcnow
from app.models.privacy import AccountErasure, Notice
from app.models.scene import Scene
from app.services import full_delete, place_retention
from app.storage import S3Storage
from tests.test_organizations import V, login, profile, team
from tests.test_privacy import P, fresh, home
from tests.test_privacy import rights as rights
from tests.test_privacy import settings as settings
from tests.test_rights_records import EMAIL, submission
from tests.test_scan_lockdown import bearer, token


def test_freshness(rights: TestClient) -> None:
    api = rights
    # The normal login fixture supplies auth_time. Exercise an issuer that omits it.
    missing = bearer(
        token(
            str(uuid4()),
            iss="https://example.com",
            aud="https://example.com",
            email="missing@example.com",
            emailVerified=True,
        )
    )
    assert api.post(V + "/me/age", headers=missing, json={"confirmed": True}).is_success
    for h in (missing, fresh(api, "old", 301), fresh(api, "future", -90)):
        assert api.post(P, headers=h, json={"type": "delete"}).status_code == 403
        assert api.delete(V + "/me", headers=h).status_code == 403


def test_delete_permission(rights: TestClient, db: Session, settings: Settings) -> None:
    api = rights
    owner = fresh(api)
    org = home(api, owner)
    place = Scene(owner_id=org, name="Room")
    gone = Scene(owner_id=org, name="Gone", deleted_at=utcnow() - timedelta(days=1))
    db.add_all([place, gone])
    db.commit()
    info = api.get(P, headers=owner).json()["deletion"]
    assert info["items"] and info["eraseAt"]
    t = team(api, owner)
    guest = fresh(api, "remaining")
    db.add(
        Membership(
            account_id=UUID(t["X-Organization"]),
            person_id=UUID(profile(api, guest)["id"]),
            role="viewer",
        )
    )
    db.commit()
    assert api.get(P, headers=t).json()["deletion"]["items"]
    assert api.post(P, headers=owner, json={"type": "delete"}).status_code == 409
    assert api.delete(V + "/me", headers=owner | {"X-Organization": str(org)}).status_code == 409
    assert api.delete(V + "/organization", headers=t).is_success
    assert api.post(P, headers=owner, json={"type": "delete"}).status_code == 204
    assert full_delete.finish_accounts(db, utcnow() + timedelta(days=6)) == 0
    db.rollback()
    assert db.get_one(Scene, place.id).deleted_at
    settings.legal_live = True
    pending = api.get(P + "/pending", headers=owner)
    assert api.get(P + "/pending", headers=t).status_code == 404
    assert pending.json()["deletionAt"] and pending.json()["terms"] == []
    for path in ("/me", "/scenes", "/organizations", "/privacy"):
        assert api.get(V + path, headers=owner).status_code == 401
    assert api.post(V + "/organization/cancel-deletion", headers=t).status_code == 401
    assert api.post(P + "/cancel", headers=owner, json={}).status_code == 204
    db.expire_all()
    assert not place.deleted_at and gone.deleted_at
    assert list(
        db.scalars(
            select(Notice.event).where(Notice.email == "one@example.com").order_by(Notice.id)
        )
    ) == ["requested", "cancelled"]
    assert api.get(V + "/me", headers=owner).is_success
    assert not api.post(P + "/cancel", headers=owner, json={}).is_success


def test_empty_delete_cancel_race(
    rights: TestClient,
    db: Session,
    sessions: sessionmaker[Session],
    storage: S3Storage,
    settings: Settings,
) -> None:
    h = fresh(rights, "empty")
    org = home(rights, h)
    assert rights.delete(V + "/me", headers=h).status_code == 202
    assert full_delete.finish_accounts(db, stores=[storage]) == 0
    db.commit()
    person = db.get_one(AccountErasure, org).person_id
    db.commit()
    barrier = Barrier(2)

    def erase() -> int:
        with sessions() as tx:
            barrier.wait(timeout=30)
            result = full_delete.finish_accounts(
                tx, utcnow() + timedelta(days=8), stores=[storage], settings=settings, eraser=Fake()
            )
            tx.commit()
            return result

    def cancel() -> bool:
        barrier.wait(timeout=30)
        return rights.post(P + "/cancel", headers=h, json={}).is_success

    with ThreadPoolExecutor(2) as pool:
        purge, restore = pool.submit(erase), pool.submit(cancel)
        assert purge.result() + restore.result() == 1
    db.expire_all()
    assert bool(db.get(Person, person)) == restore.result()


class Fake:
    def erase(self, db: Session, subject: str) -> int:
        assert subject
        return 4


def test_erase(rights: TestClient, settings: Settings, db: Session, storage: S3Storage) -> None:
    h = fresh(rights, "visitor")
    other = fresh(rights, "other")
    org = home(rights, h)
    away = home(rights, other)
    person = UUID(profile(rights, h)["id"])
    other_id = UUID(profile(rights, other)["id"])
    team_org = Account(kind="team", name="Keep")
    db.add(team_org)
    db.flush()
    db.add_all(
        [Membership(account_id=team_org.id, person_id=p, role="owner") for p in [person, other_id]]
    )
    team_scene = Scene(owner_id=team_org.id, name="Keep")
    place = Scene(name="Erase", owner_id=org)
    upload = Capture(owner_id=org, slug=uuid4().hex, name="Recording", kind=CaptureKind.VIDEO)
    site = Site(
        owner_id=org,
        slug=uuid4().hex,
        name="Site",
        boundary="SRID=4326;MULTIPOLYGON(((0 0,0 1,1 1,1 0,0 0)))",
        centroid="SRID=4326;POINT(0.5 0.5)",
    )
    report = Report(email=EMAIL.upper(), reason="Erase")
    request = submission(db, storage)
    keep = ScanRequest(owner_id=away, requested_by=other_id, email=EMAIL, name="Keep")
    from copy import copy

    from app.services import data_export
    from tests.test_scan_lockdown import bearer

    public = copy(storage)
    public._bucket = "published-test"
    public._client.create_bucket(Bucket=public.bucket)
    profile_key = f"people/{person}/photo"
    db.get_one(Person, person).photo_key = profile_key
    db.add_all([keep, place, team_scene, site, upload, report])
    db.commit()
    public.put_object(f"sites/{site.id}/thumbnail.jpg", b"erase", "image/jpeg")
    assert rights.post(
        P, headers=h, json={"type": "recording", "version": "1", "enabled": True}
    ).is_success
    assert rights.post(
        P, headers=h, json={"type": "support", "place": str(place.id), "hours": 24}
    ).is_success
    assert rights.get(
        V + f"/scenes/{place.id}", headers=bearer(settings.api_write_token or "")
    ).is_success
    storage.put_object(profile_key, b"portrait", "image/jpeg")
    storage.put_object(f"people/{person}/previous", b"old", "image/jpeg")
    assert rights.post(P, headers=h, json={"type": "export"}).is_success
    assert data_export.work(db, settings, [storage, public])
    assert storage.list_objects("exports/").objects
    for key in [
        f"captures/{upload.id}/raw",
        f"places/{place.id}/photo",
        f"scenes/{place.id}/mesh",
        f"sites/{site.id}/file",
    ]:
        storage.put_object(key, b"erase", "image/jpeg")
    for key in (f"places/{place.id}/upload", f"captures/{upload.id}/file"):
        storage.create_multipart(key, "video/mp4")
    assert rights.post(P, headers=h, json={"type": "delete"}).status_code == 204
    deadline = db.get_one(AccountErasure, org).requested_at + timedelta(days=7)
    assert (
        full_delete.finish_accounts(
            db, deadline - timedelta(seconds=1), stores=[storage], settings=settings, eraser=Fake()
        )
        == 0
    )
    db.rollback()
    ids = [org, person, upload.id, site.id, place.id, request.id, report.id]
    counts = place_retention.purge(
        db,
        deadline + timedelta(seconds=1),
        write=True,
        stores=[storage, public],
        settings=settings,
        eraser=Fake(),
    )
    db.commit()
    assert counts["accounts"] == 1
    db.expire_all()
    assert db.get(Scene, team_scene.id) and db.get(ScanRequest, keep.id)
    assert not db.get(Person, person) and not db.get(Account, org)
    assert not db.scalar(select(Report))
    assert not storage.list_objects("").objects
    assert not storage._client.list_multipart_uploads(Bucket=storage.bucket).get("Uploads")
    receipt = db.scalars(
        select(DeletionReceipt).where(
            DeletionReceipt.subject == "account", DeletionReceipt.owner_id == org
        )
    ).one()
    assert {
        k: receipt.counts[k]
        for k in ("signInRows", "places", "sites", "uploads", "objectsRemaining")
    } == dict(signInRows=4, places=1, sites=1, uploads=1, objectsRemaining=0)
    assert db.scalar(select(Notice).where(Notice.email == EMAIL, Notice.event == "done"))
    assert rights.get(V + "/me", headers=h).status_code == 401
    from tests.test_data_inventory import assert_erased

    assert_erased(db, [storage, public], ids)


def test_neon_adapter(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.sign_in_erasure import Neon

    db.execute(text("CREATE SCHEMA neon_auth"))
    db.execute(text('CREATE TABLE neon_auth."user" (id text PRIMARY KEY)'))
    db.execute(text('CREATE TABLE neon_auth.session ("userId" text)'))
    db.execute(
        text(
            'CREATE TABLE neon_auth.account ("userId" text, "providerId" text, "refreshToken" text, "accessToken" text)'
        )
    )
    for who in ["one", "other"]:
        for table in ['"user"', "session"]:
            db.execute(text(f"INSERT INTO neon_auth.{table} VALUES (:id)"), {"id": who})
        db.execute(
            text(
                "INSERT INTO neon_auth.account VALUES (:id,'apple',:sample,NULL),(:id,'google',NULL,NULL)"
            ),
            {"id": who, "sample": uuid4().hex},
        )
    calls = []
    with pytest.raises(RuntimeError):
        Neon(lambda value, hint: (_ for _ in ()).throw(RuntimeError())).erase(db, "one")
    assert Neon(lambda value, hint: calls.append(hint)).erase(db, "one") == 4
    assert calls == ["refresh_token"]
    for table in ['"user"', "session", "account"]:
        assert set(db.scalars(text(f"SELECT * FROM neon_auth.{table}"))) == {"other"}
    db.rollback()


def test_notices(db: Session, settings: Settings) -> None:
    from sqlalchemy import delete

    from app.services import account_deletion

    db.execute(delete(Notice))
    db.add_all(Notice(event=name, email=EMAIL) for name in ("requested", "cancelled", "done"))
    db.commit()
    calls: list[str] = []

    def fail(address: str, notice: str) -> None:
        from app.services.invite_mail import AddressRefusedError

        raise AddressRefusedError("refused")

    settings.data_export = False
    assert not account_deletion.deliver(db, settings, fail)
    settings.data_export = True
    assert account_deletion.deliver(db, settings, fail)
    row = db.scalars(select(Notice).order_by(Notice.id)).first()
    assert row and row.attempts == 1 and row.next_try and row.next_try > utcnow()
    assert not account_deletion.deliver(db, settings, fail)
    row.next_try = utcnow() - timedelta(seconds=1)
    db.commit()
    assert len(list(db.scalars(select(Notice)))) == 3
    for expected in ("requested", "cancelled", "done"):
        assert account_deletion.deliver(db, settings, lambda address, notice: calls.append(notice))
        assert expected in calls[-1]
    assert not db.scalar(select(Notice))


def test_expired_or_unverified(
    rights: TestClient, db: Session, storage: S3Storage, settings: Settings
) -> None:
    h = fresh(rights, "visitor", verified=False)
    org = home(rights, h)
    db.add(Report(email=EMAIL, reason="Keep"))
    row = submission(db, storage)
    db.commit()
    assert rights.post(P, headers=h, json={"type": "delete"}).status_code == 204
    assert full_delete.finish_accounts(db, stores=[storage], settings=settings, eraser=Fake()) == 0
    settings.data_export = False
    assert (
        full_delete.finish_accounts(
            db, utcnow() + timedelta(days=9), stores=[storage], settings=settings, eraser=Fake()
        )
        == 1
    )
    settings.data_export = True
    db.rollback()
    ticket = db.get_one(AccountErasure, org)
    account = db.get_one(Account, org)
    person = db.get_one(Person, ticket.person_id)
    ticket.requested_at = account.deleted_at = person.deleted_at = utcnow() - timedelta(days=8)
    db.commit()
    assert rights.post(P + "/cancel", headers=h, json={}).status_code == 410
    assert full_delete.finish_accounts(db, stores=[], settings=settings, eraser=Fake()) == 0
    assert full_delete.finish_accounts(db, stores=[storage], settings=settings, eraser=Fake()) == 1
    db.commit()
    assert db.get(ScanRequest, row.id) and db.scalar(select(Report))
    assert not db.scalar(select(Notice).where(Notice.email == EMAIL))


def test_last_owner(rights: TestClient, db: Session) -> None:
    primary = fresh(rights, "primary")
    other = fresh(rights, "other")
    org = team(rights, primary)
    team_id = UUID(org["X-Organization"])
    one = UUID(profile(rights, primary)["id"])
    two = UUID(profile(rights, other)["id"])
    db.add(Membership(person_id=two, account_id=team_id, role="owner"))
    db.commit()
    assert rights.post(P, headers=other, json={"type": "delete"}).status_code == 204
    db.expire_all()
    pending = db.get_one(Membership, (team_id, two))
    assert pending.role == "viewer"
    # Older writers can leave the role in place through the recovery window.
    pending.role = "owner"
    db.commit()
    assert rights.get(P, headers=primary).json()["deletion"]["items"]
    assert rights.delete(V + f"/memberships/{one}", headers=org).status_code == 409
    assert (
        rights.patch(V + f"/memberships/{two}", headers=org, json={"role": "admin"}).status_code
        == 404
    )
    assert rights.post(P, headers=primary, json={"type": "delete"}).status_code == 204
    db.expire_all()
    assert db.get_one(Account, team_id).deleted_at


def test_apple(db: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx
    from pydantic import SecretStr

    from app.services import sign_in_erasure

    settings.auth_self_hosted = True
    with pytest.raises(RuntimeError):
        sign_in_erasure.configured(settings)
    settings.auth_self_hosted = False
    eraser = sign_in_erasure.configured(settings)
    assert isinstance(eraser, sign_in_erasure.Neon)

    def offline(*args: object, **kwargs: object) -> httpx.Response:
        return httpx.Response(503)

    monkeypatch.setattr(httpx, "post", offline)
    with pytest.raises(RuntimeError, match="unavailable"):
        eraser.revoke(uuid4().hex, "refresh_token")
    settings.apple_client_id = uuid4().hex
    settings.apple_client_secret = SecretStr(uuid4().hex)
    with pytest.raises(RuntimeError, match="incomplete"):
        eraser.revoke(uuid4().hex, "refresh_token")


def test_incomplete_purge(
    rights: TestClient,
    settings: Settings,
    db: Session,
    storage: S3Storage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.models.scene import SceneScan

    h = fresh(rights, "cleanup")
    org = home(rights, h)
    who = db.scalars(select(Person).where(Person.email == "cleanup@example.com")).one()
    place = Scene(owner_id=org, name="Room")
    db.add(place)
    db.flush()
    scan = SceneScan(scene_id=place.id)
    db.add(scan)
    db.commit()
    assert rights.post(P, headers=h, json={"type": "delete"}).is_success
    end = utcnow() + timedelta(days=8)
    for enabled in (False, True):
        settings.data_export = enabled
        assert (
            place_retention.purge(db, end, write=True, stores=[], settings=settings, eraser=Fake())[
                "accounts"
            ]
            == 0
        )
        db.commit()
        db.expire_all()
        # A purged row is detached and keeps its old values, so ask the database.
        assert db.scalar(select(SceneScan.id).where(SceneScan.scene_id == place.id))
    for key in [f"places/{place.id}/left", f"people/{who.id}/left"]:
        storage.put_object(key, b"remain", "image/jpeg")
        with monkeypatch.context() as patch:
            patch.setattr(storage, "delete_object", lambda k: None)
            result = place_retention.purge(
                db, end, write=True, stores=[storage], settings=settings, eraser=Fake()
            )
            assert result["failedPlaces" if key.startswith("places/") else "failedAccounts"] == 1
        db.rollback()
        assert db.scalar(select(AccountErasure))
        assert not db.scalar(select(DeletionReceipt))
        storage.delete_object(key)

    class Offline:
        def erase(self, db: Session, subject: str) -> int:
            raise RuntimeError("offline")

    assert (
        place_retention.purge(
            db, end, write=True, stores=[storage], settings=settings, eraser=Offline()
        )["failedAccounts"]
        == 1
    )
    db.rollback()
    assert db.get(Account, org) and db.scalar(select(Person))
    assert not db.scalar(select(DeletionReceipt))


def test_place_storage(
    db: Session, settings: Settings, storage: S3Storage, monkeypatch: pytest.MonkeyPatch
) -> None:

    place = Scene(name="Place", deleted_at=utcnow() - timedelta(days=8))
    db.add(place)
    db.commit()
    storage.put_object(f"scenes/{place.id}/file", b"test", "image/jpeg")
    monkeypatch.setattr(storage, "delete_object", lambda key: None)
    assert (
        place_retention.purge(db, write=True, stores=[storage], settings=settings)["failedPlaces"]
        == 1
    )
    db.rollback()
    assert db.scalar(select(Scene)) and not db.scalar(select(DeletionReceipt))


def test_notice_order(db: Session, settings: Settings) -> None:
    from sqlalchemy import delete

    from app.services import account_deletion

    db.execute(delete(Notice))
    db.add_all([Notice(email=EMAIL, event="requested"), Notice(email=EMAIL, event="cancelled")])
    db.commit()
    db.scalar(select(Notice).order_by(Notice.id).limit(1).with_for_update())
    with Session(db.get_bind()) as sender:
        sender.execute(text("SET LOCAL lock_timeout='1s'"))
        assert not account_deletion.deliver(sender, settings, lambda *_: None)
    db.rollback()
    assert account_deletion.deliver(db, settings, lambda *_: None)


def test_erase_waits_for_export(
    rights: TestClient, db: Session, storage: S3Storage, settings: Settings
) -> None:
    from sqlalchemy.exc import OperationalError

    from app.models.privacy import DataExport
    from app.services import data_export

    h = fresh(rights, "parallel")
    assert rights.post(P, headers=h, json={"type": "export"}).is_success
    assert rights.post(P, headers=h, json={"type": "delete"}).is_success
    job = db.scalars(select(DataExport).with_for_update()).one()
    key = data_export.prefix(job) + "part"
    storage.put_object(key, b"unfinished", "application/zip")
    with Session(db.get_bind()) as erasing:
        erasing.execute(text("SET LOCAL lock_timeout='1s'"))
        with pytest.raises(OperationalError, match="lock timeout"):
            full_delete.finish_accounts(
                erasing,
                utcnow() + timedelta(days=8),
                stores=[storage],
                settings=settings,
                eraser=Fake(),
            )
    assert storage.head_object(key)
    db.rollback()
    assert (
        full_delete.finish_accounts(
            db, utcnow() + timedelta(days=8), stores=[storage], settings=settings, eraser=Fake()
        )
        == 1
    )
    db.commit()
    assert not storage.head_object(key)


def test_reconcile_stale(rights: TestClient, settings: Settings, db: Session) -> None:
    from app.models.privacy import ExpiredPrincipal
    from app.services import organizations
    from app.services.errors import UnauthorizedError

    h = login(rights, "closed")
    person = db.scalars(select(Person)).one()
    principal = person.principal_id
    db.add(ExpiredPrincipal(principal_id=principal, until_at=utcnow() + timedelta(minutes=15)))
    db.commit()
    assert rights.get(V + "/me", headers=h).status_code == 401
    with pytest.raises(UnauthorizedError):
        organizations.reconcile(db, settings, principal, None, None)
    db.rollback()
    assert full_delete.finish_accounts(db, utcnow() + timedelta(minutes=17), settings=settings) == 0
    assert not db.get(ExpiredPrincipal, principal)


def test_personal_only(rights: TestClient, settings: Settings, db: Session) -> None:
    from app.models.account import FOUNDER_ACCOUNT_ID

    h = fresh(rights, "owner")
    org = home(rights, h)
    other = fresh(rights, "second")
    second = UUID(profile(rights, other)["id"])
    user = UUID(profile(rights, h)["id"])
    member = Membership(account_id=org, person_id=second, role="editor")
    db.add(member)
    db.commit()
    assert "deletion" not in rights.get(P, headers=h).json()
    assert rights.post(P, headers=h, json={"type": "delete"}).status_code == 409
    db.delete(member)
    db.add(Membership(account_id=FOUNDER_ACCOUNT_ID, person_id=user, role="owner"))
    db.add(Membership(account_id=FOUNDER_ACCOUNT_ID, person_id=second, role="owner"))
    db.commit()
    assert "deletion" not in rights.get(P, headers=h).json()
    assert rights.post(P, headers=h, json={"type": "delete"}).status_code == 409


def test_suspended_deletion(rights: TestClient, db: Session) -> None:
    h = fresh(rights, "suspended")
    org = db.get_one(Account, home(rights, h))
    org.suspended_at = utcnow()
    db.commit()
    assert rights.get(P, headers=h).json()["deletion"]["items"]
    assert rights.post(P, headers=h, json={"type": "retention", "days": 30}).status_code == 403
    assert rights.post(P, headers=h, json={"type": "export"}).status_code == 204
    assert rights.post(P, headers=h, json={"type": "delete"}).status_code == 204
    assert db.get_one(AccountErasure, org.id).requested_at
    assert rights.post(P + "/cancel", headers=h, json={}).is_success
    db.expire_all()
    assert org.suspended_at and not org.deleted_at


def test_handover_and_erasure(rights: TestClient, db: Session) -> None:
    h = fresh(rights, "seller")
    org = home(rights, h)
    former = UUID(profile(rights, h)["id"])
    h["X-Organization"] = str(org)
    successor = UUID(profile(rights, fresh(rights, "successor"))["id"])
    company = UUID(team(rights, h)["X-Organization"])
    empty = UUID(team(rights, h)["X-Organization"])
    db.add(Membership(account_id=company, person_id=successor, role="editor"))
    db.commit()
    decision = rights.delete(V + "/me", headers=h)
    assert decision.status_code == 409
    assert [row["organizationId"] for row in decision.json()["teams"]] == [str(company)]
    assert not db.get(AccountErasure, org)
    choice = {"organizationId": str(company), "action": "transfer", "personId": str(successor)}
    assert (
        rights.request("DELETE", V + "/me", headers=h, json={"teams": [choice]}).status_code == 202
    )
    db.expire_all()
    ticket = db.get_one(AccountErasure, org)
    assert (
        ticket.requested_at
        == db.get_one(Person, former).deleted_at
        == db.get_one(Account, org).deleted_at
    )
    assert db.get_one(Account, empty).deleted_at
    assert rights.post(P + "/cancel", headers=h, json={}).is_success
    db.expire_all()
    assert rights.get(V + "/me", headers=h).is_success
    assert db.get_one(Person, former).deleted_at is None
    assert db.get_one(Membership, (company, successor)).role == "owner"
    assert db.get_one(Membership, (company, former)).role == "viewer"
    assert not db.get(AccountErasure, org)
    assert list(db.scalars(select(Notice.event).order_by(Notice.id))) == ["requested", "cancelled"]


def test_exact_deadline(rights: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import account_deletion

    h = fresh(rights)
    org = home(rights, h)
    assert rights.post(P, headers=h, json={"type": "delete"}).is_success
    ticket = db.get_one(AccountErasure, org)
    deadline = ticket.requested_at + timedelta(days=7)
    monkeypatch.setattr(account_deletion, "utcnow", lambda: deadline)
    assert rights.post(P + "/cancel", headers=h, json={}).status_code == 410
    assert db.get(AccountErasure, org) is not None


@pytest.mark.parametrize("field", ["account", "person", "home"])
def test_changed_ticket(rights: TestClient, db: Session, field: str) -> None:
    h = fresh(rights)
    org = home(rights, h)
    assert rights.post(P, headers=h, json={"type": "delete"}).is_success
    ticket = db.get_one(AccountErasure, org)
    person = db.get_one(Person, ticket.person_id)
    if field == "home":
        person.legacy_account_id = None
    elif field == "account":
        db.get_one(Account, org).deleted_at = ticket.requested_at + timedelta(seconds=1)
    else:
        person.deleted_at = ticket.requested_at + timedelta(seconds=1)
    db.commit()
    assert rights.post(P + "/cancel", headers=h, json={}).status_code == 410
    assert db.get(AccountErasure, org)


def test_impact_and_lock(rights: TestClient, db: Session, sessions: sessionmaker[Session]) -> None:
    from datetime import datetime

    from sqlalchemy.exc import OperationalError

    h = fresh(rights)
    org = home(rights, h)
    other = home(rights, fresh(rights, "other"))
    db.add_all([Scene(name="First", owner_id=org), Scene(name="Other", owner_id=other)])
    db.commit()
    before = utcnow()
    impact = rights.get(P, headers=h).json()["deletion"]
    assert (
        before + timedelta(days=7)
        <= datetime.fromisoformat(impact["eraseAt"])
        <= utcnow() + timedelta(days=7)
    )
    assert {
        "1 personal place",
        "0 personal uploads",
        "0 personal sites",
        "Team memberships",
        "Sessions and linked logins",
    } <= set(impact["items"])
    assert rights.post(P, headers=h, json={"type": "delete"}).is_success
    full_delete.lock_erasures(db)
    with sessions() as rival, pytest.raises(OperationalError) as exc:
        rival.scalar(
            select(AccountErasure)
            .where(AccountErasure.account_id == org)
            .with_for_update(nowait=True)
        )
    assert getattr(exc.value.orig, "sqlstate", None) == "55P03"
    db.rollback()


@pytest.mark.parametrize("field", ["account", "person", "person_id"])
def test_purge_state(
    rights: TestClient, db: Session, settings: Settings, storage: S3Storage, field: str
) -> None:
    from app.services.errors import ConflictError

    h = fresh(rights, "subject")
    org = home(rights, h)
    other = UUID(profile(rights, fresh(rights, "other"))["id"])
    assert rights.post(P, headers=h, json={"type": "delete"}).is_success
    ticket = db.get_one(AccountErasure, org)
    if field == "person_id":
        ticket.person_id = other
    elif field == "person":
        db.get_one(Person, ticket.person_id).deleted_at = ticket.requested_at + timedelta(seconds=2)
    else:
        db.get_one(Account, org).deleted_at = ticket.requested_at + timedelta(seconds=1)
    db.commit()
    with pytest.raises(ConflictError, match="Deletion state changed"):
        full_delete.finish_accounts(
            db, utcnow() + timedelta(days=8), stores=[storage], settings=settings, eraser=Fake()
        )
    db.rollback()
    assert db.get(AccountErasure, org)
