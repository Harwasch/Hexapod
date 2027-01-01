import io
import json
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.account import Account, Person
from app.models.base import utcnow
from app.models.privacy import DataExport
from app.services import data_export
from app.storage import S3Storage, get_storage
from tests.test_privacy import P, fresh, home
from tests.test_privacy import rights as rights
from tests.test_privacy import settings as settings


@pytest.mark.parametrize("suspended", [True, False])
def test_read_only_export(
    rights: TestClient, db: Session, storage: S3Storage, settings: Settings, suspended: bool
) -> None:
    h = fresh(rights)
    org = db.get_one(Account, home(rights, h))
    settings.billing = "test"
    org.billing_state = {
        "test": {"plan": "company", "customer": "private", "status": "Past due", "grace_end": 1}
    }
    if suspended:
        org.suspended_at = utcnow()
        org.billing_state = {"test": {"plan": "company"}}
    db.commit()
    assert rights.post(P, headers=h, json={"type": "export"}).status_code == 204
    assert (
        rights.post(
            P, headers=h, json={"type": "recording", "version": "1", "enabled": True}
        ).status_code
        == 403
    )
    assert data_export.work(db, settings, [storage])
    assert db.scalars(select(DataExport)).one().state == "Ready"


def test_personal_archive(
    rights: TestClient, db: Session, storage: S3Storage, settings: Settings
) -> None:
    rights.app.dependency_overrides[get_storage] = lambda: storage  # type: ignore[attr-defined]
    h = fresh(rights)
    key = home(rights, h)
    person = db.scalar(select(Person).where(Person.legacy_account_id == key))
    assert person
    org = db.get_one(Account, key)
    settings.billing = "test"
    org.billing_state = {"test": {"plan": "team", "customer": "private", "status": "Active"}}
    db.execute(text("INSERT INTO staff VALUES(:p,'support')"), {"p": person.id})
    db.execute(
        text("INSERT INTO signin_links VALUES(:digest,:person,'private',true,false)"),
        {"digest": person.principal_id, "person": person.id},
    )
    db.commit()
    assert rights.post(P, headers=h, json={"type": "export"}).status_code == 204
    assert data_export.work(db, settings, [storage])
    part = rights.get(P, headers=h).json()["export"]["parts"][0]
    with ZipFile(io.BytesIO(rights.get(P + "/export/" + part, headers=h).content)) as z:
        profile = json.loads(z.read("profile.json"))
        assert profile["staffRole"] == "support"
        assert profile["billing"] == {"plan": "team", "status": "Active"}
        assert profile["signIn"]["hosted"]
        assert "private" not in json.dumps(profile)


def test_delete_during_export(
    rights: TestClient,
    db: Session,
    storage: S3Storage,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = fresh(rights)
    assert rights.post(P, headers=h, json={"type": "export"}).status_code == 204
    upload = storage.upload_file
    deleted: list[object] = []
    locked = []
    original = data_export.home

    def check_lock(current: Session, person: Person) -> Account:
        if deleted:
            # Another transaction cannot change the person between the final
            # authority check and publication. An unrelated lock is not enough.
            from sqlalchemy.exc import OperationalError

            with Session(db.get_bind()) as other:
                try:
                    other.execute(
                        select(Person).where(Person.id == person.id).with_for_update(nowait=True)
                    )
                except OperationalError as error:
                    locked.append(getattr(error.orig, "sqlstate", None))
        return original(current, person)

    monkeypatch.setattr(data_export, "home", check_lock)

    def during(*args: object, **kwargs: object) -> None:
        upload(*args, **kwargs)  # type: ignore[arg-type]
        deleted.append(rights.post(P, headers=h, json={"type": "delete"}).status_code)

    monkeypatch.setattr(storage, "upload_file", during)
    assert data_export.work(db, settings, [storage])
    assert deleted == [204]
    assert locked == ["55P03"]
    assert not storage.list_objects("exports/").objects
    assert db.scalars(select(DataExport)).one().state == "Failed"


def test_company_plan(rights: TestClient, db: Session) -> None:
    org = db.get_one(Account, home(rights, fresh(rights)))
    org.plan = "company"
    org.billing_state = {
        "test": {"plan": "company", "status": "Cancelled"},
        "live": {"plan": "company"},
    }
    db.execute(
        text("""INSERT INTO signin_policy(account_id,provider,directory,verified_domain,entitled_plan,require_company)
                   VALUES(:org,'company','sync','example.com','company',true)"""),
        {"org": org.id},
    )

    def decisions() -> tuple[bool, ...]:
        db.flush()
        return tuple(
            db.execute(
                text("""SELECT signin_provider('company','example.com'),
                        signin_directory('sync'),signin_allowed(:org,'viewer','sso:company','user@example.com')"""),
                {"org": org.id},
            ).one()
        )

    assert decisions() == (True, True, True)
    db.execute(text("SET LOCAL teloverse.billing = 'test'"))
    assert decisions() == (False, False, False)
    org.plan = "default"
    org.billing_state = {"test": {"plan": "company", "status": "Active"}}
    assert decisions() == (True, True, True)
    org.billing_state = {"test": {"plan": "company", "cancel_at": 1}}
    assert decisions() == (False, False, False)


def test_directory_during_export(
    rights: TestClient,
    db: Session,
    storage: S3Storage,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    h = fresh(rights)
    key = home(rights, h)
    person = db.scalars(select(Person).where(Person.legacy_account_id == key)).one()
    db.get_one(Account, key).plan = "company"
    db.execute(
        text("INSERT INTO signin_links VALUES(:d,:p,'managed',true,false)"),
        dict(d=person.principal_id, p=person.id),
    )
    db.execute(
        text("""INSERT INTO signin_policy(account_id,provider,directory,verified_domain,entitled_plan)
     VALUES(:org,'company','sync','example.com','company')"""),
        {"org": key},
    )
    db.commit()
    assert rights.post(P, headers=h, json={"type": "export"}).status_code == 204
    upload = storage.upload_file
    removed = []

    def during(*args: object, **kwargs: object) -> None:
        upload(*args, **kwargs)  # type: ignore[arg-type]
        with Session(db.get_bind()) as directory:
            directory.execute(text("SELECT signin_remove('sync','managed')"))
            directory.commit()
            removed.append(True)

    monkeypatch.setattr(storage, "upload_file", during)
    assert data_export.work(db, settings, [storage])
    assert removed == [True]
    assert not storage.list_objects("exports/").objects
    assert db.scalars(select(DataExport)).one().state == "Failed"


def test_company_scope(rights: TestClient, db: Session) -> None:
    key = home(rights, fresh(rights))
    org = db.get_one(Account, key)
    org.plan = "company"
    org.billing_state = {"test": {"plan": "company", "status": "Cancelled"}}
    db.execute(
        text("""INSERT INTO signin_policy(account_id,provider,directory,verified_domain,entitled_plan)
     VALUES(:org,'company','sync','example.com','company')"""),
        {"org": key},
    )
    db.flush()
    query = text(
        """SELECT signin_directory_scope('sync','new') IS NOT NULL,signin_company('new','company')"""
    )
    assert db.execute(query).one() == (True, True)
    db.execute(text("SET LOCAL teloverse.billing='test'"))
    assert db.execute(query).one() == (False, False)
