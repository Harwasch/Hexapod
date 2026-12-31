"""Compatibility across sign-in, legacy reconciliation and worker boundaries."""

from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.account import FOUNDER_ACCOUNT_ID, Account, AuditEvent, Membership, Person
from app.models.base import utcnow
from app.services import full_delete, guest_scans, organizations, place_keys
from tests.test_organization_rules import place
from tests.test_organizations import V, login, profile
from tests.test_organizations import api as api
from tests.test_scan_lockdown import bearer
from tests.test_team_exit import state


def test_sync_report(
    api: TestClient,
    db: Session,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.scripts import sync_organizations as command

    settings = state(api).settings
    settings.organizations = False
    p = place(db, FOUNDER_ACCOUNT_ID)
    row, key = place_keys.issue(
        db, owner_id=p.owner_id, scene_id=p.id, label="camera", scopes=["place:view"]
    )
    db.commit()
    monkeypatch.setattr(command, "get_session_factory", lambda: lambda: Session(db.get_bind()))
    monkeypatch.setattr(command, "get_settings", lambda: settings)
    monkeypatch.setattr("sys.argv", ["sync_organizations", "--apply"])
    command.main()
    db.refresh(row)
    assert not row.revoked_at and not row.issued_by
    assert "Unbound keys: 1" in capsys.readouterr().out
    assert api.get(V + f"/scenes/{p.id}", headers=bearer(key)).is_success
    settings.organizations = True
    assert api.get(V + f"/scenes/{p.id}", headers=bearer(key)).status_code == 401


@pytest.mark.parametrize("mode", ["viewer", "deleted", "active"])
def test_bind_owner(api: TestClient, db: Session, mode: str) -> None:
    s = state(api).settings
    who = profile(api, login(api, "a"))
    person = UUID(who["id"])
    org = UUID(who["organization"]["id"])
    p = place(db, org)
    row, _ = place_keys.issue(db, owner_id=org, scene_id=p.id, label="test", scopes=["place:view"])
    if mode == "viewer":
        db.get_one(Membership, (org, person)).role = "viewer"
    elif mode == "deleted":
        db.get_one(Person, person).deleted_at = utcnow()
    db.commit()
    s.organizations = False
    organizations.sync(db, s, write=True)
    db.commit()
    assert not row.revoked_at
    assert row.issued_by == (person if mode == "active" else None)


@pytest.mark.parametrize("on", [False, True])
def test_purge_clock(api: TestClient, db: Session, on: bool) -> None:
    a = login(api, "a")
    who = profile(api, a)
    org = UUID(who["organization"]["id"])
    state(api).settings.organizations = on
    db.info["audit"] = {"actor_kind": "system"} if on else None
    assert api.delete(V + "/me", headers=a).status_code == 202
    assert full_delete.finish_accounts(db) == int(not on)
    if on:
        assert full_delete.finish_accounts(db, utcnow() + timedelta(days=7)) == 1
    assert db.get_one(Account, org).email is None
    assert db.get(Person, UUID(who["id"])) is None
    if on:
        assert db.scalar(
            select(AuditEvent).where(
                AuditEvent.action == "person.purged", AuditEvent.target_id == UUID(who["id"])
            )
        )


@pytest.mark.parametrize("method", ["sync", "login"])
def test_legacy_return(api: TestClient, db: Session, method: str) -> None:
    s = state(api).settings
    subject = uuid4().hex
    a = login(api, "first", subject=subject)
    before = profile(api, a)
    org = db.get_one(Account, UUID(before["organization"]["id"]))
    s.organizations = False
    assert api.delete(V + "/me", headers=a).is_success
    org.principal_id = org.email = None
    db.commit()
    b = login(api, "second", subject=subject)
    new_home = api.get(V + "/me", headers=b).json()["accountId"]
    s.organizations = True
    db.info["audit"] = {"actor_kind": "system"}
    if method == "sync":
        organizations.sync(db, s, write=True)
        organizations.check_sync(db, s)
        db.commit()
        assert organizations.sync(db, s, write=True) == 0
        assert (
            db.scalar(select(Person.email).where(Person.legacy_account_id == UUID(new_home)))
            == "second@example.com"
        )
    after = profile(api, b)
    assert after["id"] != before["id"]
    assert after["email"] == "second@example.com" and after["homeOrganizationId"] == new_home
    assert after["organization"]["role"] == "owner"
    assert not db.get(Person, UUID(before["id"]))
    assert db.scalar(
        select(AuditEvent).where(
            AuditEvent.account_id == org.id, AuditEvent.action == "person.purged"
        )
    )


def test_missing_address_keeps_founder(api: TestClient, db: Session) -> None:
    state(api).settings.founder_emails = "a@example.com"
    subject = uuid4().hex
    a = login(api, "a", subject=subject)
    who = UUID(profile(api, a)["id"])
    p = place(db, FOUNDER_ACCOUNT_ID)
    key = api.post(
        V + f"/places/{p.id}/keys", headers=a, json={"label": "camera", "scopes": ["place:view"]}
    ).json()["key"]
    login(api, "a", subject=subject, verified=False)
    assert db.get_one(Person, who).founder_granted
    assert db.get_one(Membership, (FOUNDER_ACCOUNT_ID, who)).role == "owner"
    assert api.get(V + f"/scenes/{p.id}", headers=bearer(key)).is_success


def test_service_claim(api: TestClient, db: Session) -> None:
    s = state(api).settings
    s.guest_scans = True
    db.info["audit"] = None
    scene, row, key = guest_scans.create(db, s)
    db.commit()
    assert not row.service_issued
    db.info["audit"] = {"actor_kind": "staff", "actor_id": None}
    guest_scans.claim(db, s, scene, FOUNDER_ACCOUNT_ID)
    db.commit()
    assert api.get(V + f"/scenes/{scene.id}", headers=bearer(key)).is_success
    assert row.service_issued and not row.issued_by and row.scopes == ["place:view"]


def test_config_to_explicit(api: TestClient, db: Session) -> None:
    s = state(api).settings
    a = login(api, "a")
    who = profile(api, a)
    s.founder_emails = "a@example.com"
    h = a | {"X-Organization": who["homeOrganizationId"]}
    assert api.get(V + "/me", headers=h).is_success
    assert db.get_one(Person, UUID(who["id"])).founder_granted
    assert api.post(
        V + "/me/founder", headers=h, json={"operatorToken": s.api_write_token}
    ).is_success
    assert not db.get_one(Person, UUID(who["id"]), populate_existing=True).founder_granted
    s.founder_emails = ""
    assert api.get(V + "/me", headers=a).json()["founder"]


def test_binding_only_sync(api: TestClient, db: Session) -> None:
    s = state(api).settings
    s.founder_emails = "a@example.com"
    a = login(api, "a")
    p = place(db, FOUNDER_ACCOUNT_ID)
    key = api.post(
        V + f"/places/{p.id}/keys", headers=a, json={"label": "camera", "scopes": ["place:view"]}
    ).json()["key"]
    s.organizations = False
    s.founder_emails = ""
    organizations.sync(db, s, write=True)
    db.commit()
    assert api.get(V + f"/scenes/{p.id}", headers=bearer(key)).is_success
    s.organizations = True
    assert api.get(V + f"/scenes/{p.id}", headers=bearer(key)).status_code == 401


def test_addressless_refresh(api: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    s = state(api).settings
    s.founder_emails = "a@example.com"
    subject = uuid4().hex
    who = UUID(profile(api, login(api, "a", subject=subject))["id"])
    person = db.get_one(Person, who)
    organizations.reconcile(db, s, person.principal_id, None, None)
    db.commit()
    assert person.founder_granted

    def unexpected(*args: object) -> None:
        pytest.fail("Unverified address triggered a configuration change")

    monkeypatch.setattr(organizations, "reconcile", unexpected)
    login(api, "a", subject=subject, verified=False)


def test_fresh_sign_in_boundaries(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api.gate import Caller
    from app.api.v1 import account
    from app.services.errors import ForbiddenError

    now = utcnow().replace(microsecond=0)
    monkeypatch.setattr(account, "utcnow", lambda: now)
    for age in (-10, -2, 0, 300):
        account.require_fresh_sign_in(
            Caller("customer", None, auth_time=int(now.timestamp()) - age)
        )
    for age in (-11, 301):
        with pytest.raises(ForbiddenError):
            account.require_fresh_sign_in(
                Caller("customer", None, auth_time=int(now.timestamp()) - age)
            )
