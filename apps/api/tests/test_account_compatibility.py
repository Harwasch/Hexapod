"""Legacy keys and identity selection while account writers are upgraded."""

from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.account import FOUNDER_ACCOUNT_ID, Membership, Person
from app.models.base import utcnow
from app.services import organizations, place_keys
from tests.test_organization_rules import place
from tests.test_organizations import V, login, profile, team
from tests.test_organizations import api as api
from tests.test_organizations import sent as sent
from tests.test_scan_lockdown import bearer
from tests.test_team_exit import join, state


def test_home_selection(api: TestClient, sent: list[str]) -> None:
    a = login(api, "a")
    home = profile(api, a)["organization"]["id"]
    t = team(api, a)
    assert profile(api, t)["homeOrganizationId"] == home
    other = join(api, sent, t, "b", "admin")
    assert profile(api, other)["homeOrganizationId"] not in (home, t["X-Organization"])


@pytest.mark.parametrize("transition", ["deleted", "removed", "viewer"])
def test_live_key_issuer(api: TestClient, db: Session, sent: list[str], transition: str) -> None:
    a = team(api, login(api, "a"))
    b = join(api, sent, a, "b", "editor")
    who = UUID(profile(api, b)["id"])
    p = place(db, a["X-Organization"])
    key = api.post(
        V + f"/places/{p.id}/keys", headers=b, json={"label": "test", "scopes": ["place:view"]}
    ).json()
    read = V + f"/scenes/{p.id}"
    h = bearer(key["key"])
    assert api.get(read, headers=h).is_success
    member = db.get_one(Membership, (p.owner_id, who))
    if transition == "deleted":
        db.get_one(Person, who).deleted_at = utcnow()
    elif transition == "removed":
        db.delete(member)
    else:
        member.role = "viewer"
    db.commit()
    assert api.get(read, headers=h).status_code == 401


def test_founder_key_binding(api: TestClient, db: Session) -> None:
    s = state(api).settings
    s.founder_emails = "a@example.com"
    a = login(api, "a")
    who = UUID(profile(api, a)["id"])
    p = place(db, FOUNDER_ACCOUNT_ID)
    row, k = place_keys.issue(
        db, owner_id=p.owner_id, scene_id=p.id, label="previous", scopes=["place:view"]
    )
    db.commit()
    organizations.sync(db, s, write=True)
    db.commit()
    assert row.issued_by == who
    assert api.get(V + f"/scenes/{p.id}", headers=bearer(k)).is_success


def test_automation_issued(api: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "organizations", True)
    p = place(db, FOUNDER_ACCOUNT_ID)
    row, k = place_keys.issue(
        db, owner_id=p.owner_id, scene_id=p.id, label="service", scopes=["place:read"]
    )
    db.commit()
    assert row.service_issued and not row.issued_by
    assert api.get(V + f"/scenes/{p.id}", headers=bearer(k)).is_success


@pytest.mark.parametrize("mode", ["legacy", "configured", "linked"])
def test_founder_departure_grants(api: TestClient, db: Session, sent: list[str], mode: str) -> None:
    from tests.test_organizations import accept, issue

    settings = state(api).settings
    if mode == "configured":
        settings.founder_emails = "a@example.com"
    a = login(api, "a")
    b = login(api, "b")
    proof = {"operatorToken": settings.api_write_token}
    if mode != "configured":
        assert api.post(V + "/me/founder", headers=a, json=proof).is_success
    p = place(db, FOUNDER_ACCOUNT_ID)
    assert api.post(
        V + f"/places/{p.id}/shares", headers=a, json={"role": "editor", "email": "a@example.com"}
    ).is_success
    issue(api, a, "a")
    if mode == "configured":
        settings.founder_emails = "b@example.com"
        organizations.sync(db, settings, write=True)
        db.commit()
    else:
        settings.organizations = mode == "linked"
        assert api.post(V + "/me/founder", headers=b, json=proof).is_success
        settings.organizations = True
    assert api.get(V + f"/scenes/{p.id}", headers=a).status_code == 404
    assert accept(api, a, sent[-1]).status_code == 404


@pytest.mark.parametrize("cause", ["staff", "sync"])
def test_absent_owner_deletion(api: TestClient, db: Session, sent: list[str], cause: str) -> None:
    from uuid import uuid4

    from app.models.account import Account
    from app.services import account_deletion
    from tests.test_ownership_choices import home

    s = state(api).settings
    a = home(api)
    t = team(api, a)
    b = join(api, sent, t, "b", "admin")
    who = UUID(profile(api, t)["id"])
    org = UUID(t["X-Organization"])
    if cause == "staff":
        account_deletion.request_involuntary(db, s, who, staff=uuid4(), reason="scim")
    else:
        s.organizations = False
        assert api.delete(V + "/me", headers=a).status_code == 202
        s.organizations = True
        organizations.sync(db, s, write=True)
    db.commit()
    assert db.get_one(Person, who).deleted_at
    assert db.get_one(Account, org).owner_required
    assert not db.get(Membership, (org, who))
    assert profile(api, b)["organization"]["role"] == "admin"
    assert api.get(V + "/me", headers=a).status_code == 401


def test_claim_issuer_is_personal(api: TestClient, db: Session) -> None:
    from sqlalchemy import select

    from app.models.account import PlaceKey

    settings = state(api).settings
    settings.guest_scans = True
    a = login(api, "a")
    guest = api.post(V + "/guest-scans").json()
    assert api.post(V + "/guest-scans/claim", headers=a, json={"key": guest["key"]}).is_success
    row = db.scalars(
        select(PlaceKey).where(PlaceKey.key_hash == place_keys.digest(guest["key"]))
    ).one()
    assert row.issued_by == UUID(profile(api, a)["id"])
    assert not row.service_issued


def test_staff_deletion_scope(api: TestClient, db: Session) -> None:
    from uuid import uuid4

    from app.services import account_deletion
    from app.services.errors import ConflictError, ForbiddenError

    a = login(api, "a")
    who = UUID(profile(api, a)["id"])
    s = state(api).settings
    with pytest.raises(ForbiddenError):
        account_deletion.request_involuntary(
            db, s.model_copy(update={"organizations": False}), who, staff=uuid4(), reason="scim"
        )
    assert api.post(
        V + "/me/founder", headers=a, json={"operatorToken": s.api_write_token}
    ).is_success
    with pytest.raises(ConflictError):
        account_deletion.request_involuntary(db, s, who, staff=uuid4(), reason="scim")
