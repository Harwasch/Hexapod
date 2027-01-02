"""Storage and wire format checks for the accounts rule inventory."""

from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient
from sqlalchemy import Engine, inspect, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

import app
from app.models.account import (
    Account,
    AuditEvent,
    Membership,
    OrganizationInvite,
    Person,
    PlaceShare,
    ShareSession,
)
from app.services import place_keys
from tests.test_organization_rules import place
from tests.test_organizations import V, login, profile
from tests.test_organizations import api as api
from tests.test_organizations import sent as sent
from tests.test_place_migration import load


def test_tenant_upgrade(engine: Engine) -> None:
    migration = load(
        str(Path(app.__file__).resolve().parents[1] / "alembic/versions/0077_organizations.py")
    )
    with engine.connect() as db, Operations.context(MigrationContext.configure(db)):
        load("alembic/versions/0083_shared_guard.py").downgrade()
        load("alembic/versions/0081_staff.py").downgrade()
        rights = load(
            str(Path(app.__file__).resolve().parents[1] / "alembic/versions/0079_data_rights.py")
        )
        rights.downgrade()
        migration.downgrade()
        schemas = inspect(db)
        preexisting = {
            table: schemas.get_columns(table)
            for table in ("scenes", "sites", "uploads", "workspaces")
            if schemas.has_table(table)
        }
        org, scene = uuid4(), uuid4()
        db.execute(
            text(
                "INSERT INTO accounts (id,principal_id,created_at) VALUES (:id,repeat('c',64),now())"
            ),
            {"id": org},
        )
        db.execute(
            text("""INSERT INTO scenes (id,owner_id,name,created_at,version,phone_owned,keep_improving)
          VALUES (:id,:owner,'Sample',now(),0,false,false)"""),
            {"id": scene, "owner": org},
        )
        migration.upgrade()
        rights.upgrade()
        after = inspect(db)
        for table, columns in preexisting.items():
            assert [c["name"] for c in after.get_columns(table)] == [c["name"] for c in columns]
        assert db.scalar(text("SELECT owner_id FROM scenes WHERE id=:id"), {"id": scene}) == org

        def fields(table: str) -> set[str]:
            return {str(c["name"]) for c in after.get_columns(table)}

        assert {
            "principal_id",
            "email",
            "name",
            "photo_key",
            "age_confirmed_at",
            "age_minimum",
            "created_at",
            "deleted_at",
            "id",
        } <= fields("people")
        assert {"account_id", "person_id", "role", "joined_at"} <= fields("memberships")
        assert {"kind", "plan", "settings", "suspended_at", "suspension_reason", "name"} <= fields(
            "accounts"
        )
        assert any(
            c["column_names"] == ["principal_id"] for c in after.get_unique_constraints("people")
        )
        assert (
            db.scalar(
                text("""SELECT count(*) FROM memberships m JOIN people p ON p.id=m.person_id
            JOIN accounts a ON a.id=m.account_id WHERE a.id=:id AND m.role='owner'
            AND p.principal_id=a.principal_id AND a.kind='personal' AND a.plan='default'"""),
                {"id": org},
            )
            == 1
        )
        db.execute(
            text(
                "INSERT INTO audit_events(account_id,actor_kind,action) VALUES (:id,'system','sample')"
            ),
            {"id": org},
        )
        for stmt in (
            "UPDATE audit_events SET action='changed'",
            "DELETE FROM audit_events",
            "TRUNCATE audit_events",
        ):
            with pytest.raises(DBAPIError, match="append-only"), db.begin_nested():
                db.execute(text(stmt))
        with pytest.raises(DBAPIError), db.begin_nested():
            db.execute(
                text("""INSERT INTO audit_events(account_id,actor_kind,action,detail)
                VALUES (:id,'system','sample',jsonb_build_object('role',repeat('a',513)))"""),
                {"id": org},
            )


def test_identity_membership(api: TestClient, db: Session) -> None:
    h = login(api, "a")
    me = profile(api, h)
    person = db.get_one(Person, UUID(me["id"]))
    home = db.get_one(Account, person.legacy_account_id)
    assert person.email == "a@example.com" and person.principal_id == home.principal_id
    assert person.created_at == home.created_at and person.age_confirmed_at
    assert person.last_account_id == home.id == UUID(me["organization"]["id"])
    person.photo_key = "sample"
    db.commit()
    assert profile(api, h)["photoKey"] == "sample"
    assert db.get_one(Membership, (home.id, person.id)).role == "owner"
    assert db.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "person.created", AuditEvent.target_id == person.id
        )
    )


def test_invite_privacy_and_hashes(api: TestClient, db: Session, sent: list[str]) -> None:
    h = login(api, "a")
    login(api, "b")
    p = place(db, profile(api, h)["organization"]["id"])
    for name in ("b", "c"):
        email = name + "@example.com"
        r = api.post(V + "/invites", headers=h, json={"email": email, "role": "viewer"})
        assert r.status_code == 200 and set(r.json()) == {"email", "role", "id", "expiresAt"}
        assert r.json()["email"] == email
        invite = db.get_one(OrganizationInvite, UUID(r.json()["id"]))
        assert len(sent[-1]) == 43 and invite.token_hash == place_keys.digest(sent[-1])
    link = api.post(V + f"/places/{p.id}/links", headers=h, json={}).json()
    row = db.get_one(PlaceShare, UUID(link["id"]))
    assert (
        row.role == "viewer"
        and len(link["token"]) == 43
        and row.token_hash == place_keys.digest(link["token"])
    )
    opened = api.post(V + "/shares/open", json={"token": link["token"]}).json()
    assert db.get_one(ShareSession, place_keys.digest(opened["bearer"])).share_id == row.id
