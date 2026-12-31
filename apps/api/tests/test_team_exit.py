"""Personal ownership, organization exits and rollback reconciliation."""

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from app.models.account import (
    FOUNDER_ACCOUNT_ID,
    Account,
    InviteDelivery,
    Membership,
    Person,
    PlaceKey,
    PlaceShare,
    ShareSession,
)
from app.models.base import utcnow
from app.services import organizations as orgs
from app.services import place_keys, place_retention
from app.services.ratelimit import RateLimits
from tests.test_organization_rules import place, signed
from tests.test_organizations import Headers, V, accept, issue, login, profile, team
from tests.test_organizations import api as api
from tests.test_organizations import sent as sent
from tests.test_scan_lockdown import bearer


def state(api: TestClient) -> Any:
    return api.app.state  # type: ignore[attr-defined]


def join(api: TestClient, sent: list[str], owner: Headers, name: str, role: str) -> Headers:
    other = login(api, name)
    issue(api, owner, name, role)
    assert accept(api, other, sent[-1]).is_success
    return other | {"X-Organization": profile(api, owner)["organization"]["id"]}


@pytest.mark.parametrize("remove", [True, False])
def test_departure_converts_personal(api: TestClient, sent: list[str], remove: bool) -> None:
    a = login(api, "a")
    original = profile(api, a)
    b = join(api, sent, a, "b", "owner")
    r = (
        api.delete(V + "/memberships/" + original["id"], headers=b)
        if remove
        else api.post(V + "/organization/leave", headers=a)
    )
    assert r.status_code == 204
    assert profile(api, b)["organization"]["kind"] == "team"
    assert profile(api, a)["organization"]["id"] != original["organization"]["id"]
    assert api.delete(V + "/organization", headers=b).status_code == 202


@pytest.mark.parametrize(
    "mode", ["transfer", "promotion", "invite", "personal", "personal_promotion"]
)
def test_owner_limit(api: TestClient, sent: list[str], mode: str) -> None:
    a = login(api, "a")
    if not mode.startswith("personal"):
        a = team(api, a)
    b = login(api, "b")
    who = profile(api, b)["id"]
    state(api).rate_limits = RateLimits()
    for _ in range(3):
        team(api, b)
    if mode in ("personal", "invite"):
        issue(api, a, "b", "owner")
        r = accept(api, b, sent[-1])
    else:
        issue(api, a, "b")
        assert accept(api, b, sent[-1]).is_success
        if mode == "transfer":
            r = api.post(V + "/organization/transfer", headers=a, json={"personId": who})
        else:
            r = api.patch(V + "/memberships/" + who, headers=a, json={"role": "owner"})
    assert r.status_code == 429
    assert [
        m["id"] for m in api.get(V + "/memberships", headers=a).json() if m["role"] == "owner"
    ] == [profile(api, a)["id"]]


def test_personal_coownership_counts(api: TestClient, sent: list[str]) -> None:
    b = login(api, "b")
    for i in range(4):
        state(api).rate_limits = RateLimits()
        a = login(api, f"a{i}")
        issue(api, a, "b", "owner")
        assert accept(api, b, sent[-1]).status_code == (200 if i < 3 else 429)


def test_create_proof(api: TestClient) -> None:
    sub = uuid4().hex
    login(api, "a", subject=sub)
    now = int(utcnow().timestamp())
    for claims in (
        {},
        {"auth_time": now - 301},
        {"auth_time": now + 60},
        {"auth_time": float(now)},
        {"auth_time": str(now)},
        {"auth_time": True},
    ):
        h = signed("a", sub, **claims)
        r = api.post(V + "/organizations", headers=h, json={"name": "Team"})
        assert r.status_code == 403 and "Sign in" in r.text
    team(api, signed("a", sub, auth_time=now + 2))


def test_suspended_leave(api: TestClient, db: Session, sent: list[str]) -> None:
    a = team(api, login(api, "owner"))
    b = join(api, sent, a, "b", "viewer")
    db.get_one(Account, UUID(a["X-Organization"])).suspended_at = utcnow()
    db.commit()
    assert api.post(V + "/organization/leave", headers=b).status_code == 204
    assert api.get(V + "/me", headers=b).status_code == 404


def test_read_no_lock(api: TestClient, db: Session) -> None:
    a, b = login(api, "a"), login(api, "b")
    p = place(db, profile(api, a)["organization"]["id"])
    assert api.post(
        V + f"/places/{p.id}/shares", headers=a, json={"email": "b@example.com", "role": "viewer"}
    ).is_success
    path = V + f"/scenes/{p.id}"
    assert api.get(path, headers=b).is_success
    stmt = text("SELECT xmax::text FROM place_shares WHERE scene_id=:p")
    before = db.scalar(stmt, {"p": p.id})
    assert api.get(path, headers=b).is_success
    assert db.scalar(stmt, {"p": p.id}) == before


def test_expiry_cleanup(api: TestClient, db: Session, sent: list[str]) -> None:
    a = login(api, "a")
    p = place(db, profile(api, a)["organization"]["id"])
    issue(api, a, "b")
    db.execute(update(InviteDelivery).values(sent_at=utcnow() - timedelta(days=90)))
    issue(api, a, "c")
    for days in (7, 30):
        k = api.post(V + f"/places/{p.id}/links", headers=a, json={"days": days}).json()
        assert api.post(V + "/shares/open", json={"token": k["token"]}).is_success
        if days == 7:
            db.get_one(PlaceShare, UUID(k["id"])).expires_at = utcnow() - timedelta(days=1)
    db.commit()
    for write in (False, True):
        place_retention.purge(db, write=write)
        db.commit()
        assert len(
            list(db.scalars(select(InviteDelivery).where(InviteDelivery.account_id == p.owner_id)))
        ) == (1 if write else 2)
        assert len(
            list(
                db.scalars(select(ShareSession).join(PlaceShare).where(PlaceShare.scene_id == p.id))
            )
        ) == (1 if write else 2)


def test_key_chain(api: TestClient, db: Session, sent: list[str]) -> None:
    state(api).settings.browser_camera = "on"
    a = team(api, login(api, "a"))
    b = join(api, sent, a, "b", "editor")
    who = profile(api, b)["id"]
    p = place(db, a["X-Organization"])
    path = V + f"/places/{p.id}"
    key = api.post(
        path + "/keys", headers=b, json={"label": "a", "scopes": ["camera:link"]}
    ).json()["key"]
    link = api.post(path + "/browser-camera/link", headers=bearer(key))
    child = next(x for x in link.json()["url"].split("#")[1].split("/") if x.startswith("wo_pk_"))
    row = db.scalars(select(PlaceKey).where(PlaceKey.key_hash == place_keys.digest(child))).one()
    assert row.issued_by == UUID(who)
    assert api.delete(V + "/memberships/" + who, headers=a).status_code == 204
    assert api.get(V + f"/scenes/{p.id}", headers=bearer(child)).status_code == 401


def test_old_keys(api: TestClient, db: Session, sent: list[str]) -> None:
    settings = state(api).settings
    a = login(api, "a")
    who = profile(api, a)
    p = place(db, who["organization"]["id"])
    settings.organizations = False
    k = api.post(
        V + f"/places/{p.id}/keys", headers=a, json={"label": "a", "scopes": ["place:view"]}
    ).json()["key"]
    h = bearer(k)
    scene = V + f"/scenes/{p.id}"
    assert api.get(scene, headers=h).is_success
    settings.organizations = True
    assert api.get(scene, headers=h).status_code == 401
    assert orgs.sync(db, settings, write=False) > 0
    orgs.sync(db, settings, write=True)
    db.commit()
    assert api.get(scene, headers=h).is_success
    b = join(api, sent, a, "b", "owner")
    assert api.delete(V + "/memberships/" + who["id"], headers=b).is_success
    assert api.get(scene, headers=h).status_code == 401
    assert (
        db.scalars(select(PlaceKey).where(PlaceKey.key_hash == place_keys.digest(k)))
        .one()
        .revoked_at
    )


def test_config_swap(api: TestClient, db: Session, sent: list[str]) -> None:
    s = state(api).settings
    s.founder_emails = "one@example.com"
    one = login(api, "one")
    two = login(api, "two")
    issue(api, one, "waiting")
    s.founder_emails = "two@example.com"
    orgs.check_sync(db, s)
    founder = {"X-Organization": str(FOUNDER_ACCOUNT_ID)}
    assert api.get(V + "/me", headers=two | founder).is_success
    orgs.sync(db, s, write=True)
    db.commit()
    assert orgs.sync(db, s, write=False) == 0
    assert api.get(V + "/me", headers=one | founder).status_code == 404
    assert not api.get(V + "/me", headers=one).json()["founder"]
    assert api.get(V + "/invites", headers=two | founder).json() == []


def test_config_depart(api: TestClient, db: Session, sent: list[str]) -> None:
    s = state(api).settings
    s.founder_emails = "one@example.com"
    one = login(api, "one")
    join(api, sent, one, "two", "owner")
    assert api.post(V + "/organization/leave", headers=one).status_code == 204
    assert not api.get(V + "/me", headers=one).json()["founder"]
    orgs.sync(db, s, write=True)
    db.commit()
    assert (
        api.get(V + "/me", headers=one | {"X-Organization": str(FOUNDER_ACCOUNT_ID)}).status_code
        == 404
    )


def test_config_deleted(api: TestClient, db: Session) -> None:
    s = state(api).settings
    s.organizations = False
    a = login(api, "one")
    assert api.delete(V + "/me", headers=a).is_success
    s.organizations = True
    s.founder_emails = "one@example.com"
    orgs.sync(db, s, write=True)
    db.commit()
    assert orgs.sync(db, s, write=False) == 0
    orgs.check_sync(db, s)
    assert not db.scalar(select(Membership).where(Membership.account_id == FOUNDER_ACCOUNT_ID))


@pytest.mark.parametrize("sync", [True, False])
def test_legacy_erase(api: TestClient, db: Session, sync: bool) -> None:
    s = state(api).settings
    h = login(api, "old")
    p = profile(api, h)
    account = UUID(p["organization"]["id"])
    s.organizations = False
    assert api.delete(V + "/me", headers=h).is_success
    db.execute(update(Account).where(Account.id == account).values(principal_id=None, email=None))
    db.commit()
    s.organizations = True
    if sync:
        orgs.sync(db, s, write=True)
        db.commit()
    else:
        assert api.get(V + "/me", headers=h).status_code == 401
    assert not db.scalar(select(Account).where(Account.email == "old@example.com"))
    assert not db.scalar(select(Person).where(Person.email == "old@example.com"))
    assert orgs.sync(db, s, write=False) == 0
