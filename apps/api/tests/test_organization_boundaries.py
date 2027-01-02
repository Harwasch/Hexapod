"""Exercise each boundary with similar-looking rows on both sides."""

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import gate
from app.models.account import (
    FOUNDER_ACCOUNT_ID,
    Account,
    AuditEvent,
    InviteDelivery,
    Membership,
    OrganizationInvite,
    Person,
    PlaceKey,
    PlaceShare,
)
from app.models.base import utcnow
from app.models.scene import SceneScan
from app.services import full_delete, organizations, place_keys, usage
from app.services.errors import ConflictError, NotFoundError
from app.services.ratelimit import RateLimited, RateLimits
from tests.test_organization_rules import place, signed
from tests.test_organizations import Headers, V, accept, issue, login, profile, team
from tests.test_organizations import api as api
from tests.test_organizations import sent as sent
from tests.test_scan_lockdown import bearer
from tests.test_team_exit import join, state


def authorize(api: TestClient, h: Headers, path: str, **params: UUID) -> gate.Caller:
    from types import SimpleNamespace

    template = path
    for key, value in params.items():
        template = template.replace(str(value), "{" + key + "}")
    req = Request(
        {
            "type": "http",
            "app": api.app,
            "route": SimpleNamespace(path_format=template),
            "method": "GET",
            "path": V + path,
            "path_params": params,
            "headers": [(k.lower().encode(), v.encode()) for k, v in h.items()],
        }
    )
    gate.gate(req, state(api).settings, gate.LazyDb(req))
    return gate.caller_of(req)


def test_nested_place(api: TestClient, db: Session) -> None:
    a = login(api, "a")
    org = profile(api, a)["organization"]["id"]
    p = place(db, org)
    q = place(db, p.owner_id)
    scan = SceneScan(scene_id=q.id, stopped_at=utcnow())
    db.add(scan)
    db.commit()

    def check(scene: UUID, h: Headers) -> None:
        authorize(
            api, h, f"/scenes/{scene}/scans/{scan.id}/progress", scene_id=scene, scan_id=scan.id
        )

    # Naming the team skips the lookup by object, so both paths must refuse.
    for h in (a, a | {"X-Organization": org}):
        check(q.id, h)
        with pytest.raises(NotFoundError):
            check(p.id, h)


def test_address_and_target(api: TestClient, db: Session) -> None:
    a, b, x = login(api, "a"), login(api, "b"), login(api, "x")
    p = place(db, profile(api, a)["organization"]["id"])
    q = place(db, p.owner_id)
    assert api.post(
        V + f"/places/{p.id}/shares", headers=a, json={"email": "b@example.com", "role": "viewer"}
    ).is_success
    assert api.get(V + f"/places/{q.id}/shares", headers=a).json() == []
    path = V + f"/scenes/{p.id}"
    assert api.get(path, headers=x).status_code == 404
    assert (
        api.get(
            path, headers=b | {"X-Organization": profile(api, b)["organization"]["id"]}
        ).status_code
        == 404
    )
    assert api.get(path, headers=b).is_success
    p.deleted_at = utcnow()
    db.commit()
    with pytest.raises(NotFoundError):
        authorize(api, b, f"/scenes/{p.id}", scene_id=p.id)
    p.deleted_at = None
    db.get_one(Account, p.owner_id).deleted_at = utcnow()
    db.commit()
    assert api.get(path, headers=b).status_code == 404


def test_link_ownership(api: TestClient, db: Session) -> None:
    a = login(api, "a")
    p = place(db, profile(api, a)["organization"]["id"])
    org = db.get_one(Account, p.owner_id)
    link = api.post(V + f"/places/{p.id}/links", headers=a, json={}).json()

    def redeem() -> Any:
        return api.post(V + "/shares/open", json={"token": link["token"]})

    h = bearer(redeem().json()["bearer"])
    org.suspended_at = utcnow()
    db.commit()
    assert redeem().status_code == 404
    org.suspended_at = None
    db.commit()
    p.owner_id = UUID(team(api, a)["X-Organization"])
    db.commit()
    assert redeem().status_code == 404
    assert api.get(V + f"/scenes/{p.id}", headers=h).status_code == 401


def test_members_and_invites(api: TestClient, db: Session, sent: list[str]) -> None:
    a = team(api, login(api, "a"))
    b = join(api, sent, a, "b", "admin")
    other = login(api, "other")
    issue(api, other, "fourth")
    invitation = issue(api, a, "fifth")
    assert [v["id"] for v in api.get(V + "/invites", headers=a).json()] == [invitation]
    assert len(api.get(V + "/memberships", headers=a).json()) == 2
    assert api.post(V + f"/invites/{invitation}/resend", headers=b).is_success
    sender = UUID(profile(api, b)["id"])
    assert db.get_one(OrganizationInvite, UUID(invitation)).invited_by == sender
    db.get_one(Person, sender).deleted_at = utcnow()
    db.commit()
    state(api).rate_limits = RateLimits()
    assert accept(api, login(api, "fifth"), sent[-1]).status_code == 404


def test_transfer_cleanup(api: TestClient, db: Session, sent: list[str]) -> None:
    h = login(api, "a")
    home = h | {"X-Organization": profile(api, h)["organization"]["id"]}
    a = team(api, h)
    b = join(api, sent, a, "b", "admin")
    target = profile(api, b)["id"]
    assert api.delete(V + "/organization", headers=home).status_code == 409
    transfer = V + "/organization/transfer"
    assert api.post(transfer, headers=home, json={"personId": target}).status_code == 409
    assert (
        api.post(transfer, headers=a, json={"personId": profile(api, a)["id"]}).status_code == 409
    )
    p = place(db, a["X-Organization"])
    key = api.post(
        V + f"/places/{p.id}/keys", headers=a, json={"label": "unit", "scopes": ["place:read"]}
    ).json()
    i = issue(api, a, "third")
    assert api.post(transfer, headers=a, json={"personId": target}).is_success
    assert db.get_one(PlaceKey, UUID(key["id"])).revoked_at
    assert not db.get(OrganizationInvite, UUID(i))


def test_cancel_boundary(api: TestClient, db: Session, sent: list[str]) -> None:
    a = team(api, login(api, "a"))
    b = join(api, sent, a, "b", "admin")
    p = place(db, a["X-Organization"])
    org = db.get_one(Account, p.owner_id)
    q = place(db, p.owner_id)
    q.deleted_at = utcnow() - timedelta(days=1)
    db.commit()
    assert api.delete(V + "/organization", headers=a).is_success
    assert str(org.id) not in {
        v["id"]
        for v in api.get(V + "/organizations", headers={"Authorization": b["Authorization"]}).json()
    }
    path = V + "/organization/cancel-deletion"
    org.suspended_at = utcnow()
    db.commit()
    assert api.post(path, headers=a).status_code in (403, 404)
    org.suspended_at = None
    db.commit()
    assert api.post(path, headers=a).is_success
    db.expire_all()
    assert not p.deleted_at and q.deleted_at


def test_explicit_link_shutdown(api: TestClient, db: Session) -> None:
    a = team(api, login(api, "a"))
    p = place(db, a["X-Organization"])
    base = V + f"/places/{p.id}"
    key = api.post(
        base + "/keys", headers=a, json={"label": "unit", "scopes": ["place:view"]}
    ).json()
    link = api.post(base + "/links", headers=a, json={}).json()
    share = api.post(
        base + "/shares", headers=a, json={"email": "b@example.com", "role": "viewer"}
    ).json()
    assert api.patch(V + "/organization", headers=a, json={"linksAllowed": False}).is_success
    assert db.get_one(PlaceKey, UUID(key["id"])).revoked_at
    assert not db.get(PlaceShare, UUID(link["id"]))
    assert db.get(PlaceShare, UUID(share["id"]))


def test_activity_query(api: TestClient, db: Session) -> None:
    state(api).settings.api_client_ip_header = "test-client"
    a = login(api, "a") | {"test-client": "192.0.2.80", "User-Agent": "Firefox/1 sample"}
    p = place(db, profile(api, a)["organization"]["id"])
    path = V + f"/places/{p.id}/keys"
    issued = api.post(path, headers=a, json={"label": "unit", "scopes": ["place:view"]}).json()
    ev = db.scalars(select(AuditEvent).where(AuditEvent.target_id == UUID(issued["id"]))).one()
    assert ev.actor_kind == "person" and ev.actor_id == UUID(profile(api, a)["id"])
    assert ev.ip == "192.0.2.80" and ev.user_agent == "Firefox"
    result = api.get(V + "/me", headers=a)
    assert "no-store" in result.headers["cache-control"]
    for params in (
        {"actor_id": str(uuid4())},
        {"target_id": str(uuid4())},
        {"since": (utcnow() + timedelta(days=1)).isoformat()},
        {"until": (utcnow() - timedelta(days=1)).isoformat()},
        {"before": 1},
    ):
        assert api.get(V + "/activity", headers=a, params=params).json() == []
    assert (
        api.get(V + "/activity", headers=a, params={"target_id": issued["id"]}).json()[0]["id"]
        == ev.id
    )


def test_team_retention(api: TestClient, db: Session, sent: list[str]) -> None:
    h = login(api, "a")
    a = team(api, h)
    p = place(db, a["X-Organization"])
    b = team(api, h)
    i = issue(api, b, "test")
    other = UUID(b["X-Organization"])
    assert api.patch(V + "/organization", headers=b, json={"linksAllowed": False}).is_success
    for t in (a, b):
        assert api.delete(V + "/organization", headers=t).is_success
    assert full_delete.finish_accounts(db, utcnow() + timedelta(days=6)) == 0
    assert full_delete.finish_accounts(db, utcnow() + timedelta(days=8)) == 1
    db.commit()
    db.expire_all()
    assert not db.get(OrganizationInvite, UUID(i))
    org = db.get_one(Account, other)
    assert org.name == "Deleted" and org.settings == {}
    assert db.get_one(Account, p.owner_id).name == "Team"


def test_delivery_erase(api: TestClient, db: Session, sent: list[str]) -> None:
    a, b = login(api, "a"), login(api, "b")
    issue(api, b, "a")
    assert api.delete(V + "/me", headers=a).is_success
    full_delete.finish_accounts(db, utcnow() + timedelta(days=8))
    db.commit()
    assert not db.scalar(
        select(InviteDelivery).where(
            InviteDelivery.address_hash == place_keys.digest("a@example.com")
        )
    )


def test_signup_budgets(api: TestClient) -> None:
    for name in ("a", "b", "c"):
        login(api, name)
    assert api.get(V + "/me", headers=signed("d")).status_code == 429
    state(api).rate_limits = RateLimits()
    state(api).settings.customer_new_accounts_per_day = 1
    assert api.get(V + "/me", headers=signed("e")).status_code == 429


def test_plan_place_and_team_bucket(api: TestClient, db: Session) -> None:
    settings = state(api).settings
    a = login(api, "a")
    b = login(api, "b")
    settings.organization_plans = {"none": {"places": 0}}
    for _ in range(3):
        t = team(api, a)
    assert api.post(V + "/organizations", headers=b, json={"name": "fourth"}).status_code == 429
    org = db.get_one(Account, UUID(t["X-Organization"]))
    org.plan = "none"
    db.commit()
    with pytest.raises(RateLimited):
        usage.admit_new_place(db, settings, org.id)


def test_founder_binding(api: TestClient, db: Session, sent: list[str]) -> None:
    a = login(api, "a")
    b = login(api, "b")
    target = V + "/me/founder"
    assert api.post(target, headers=a, json={"operatorToken": uuid4().hex}).status_code == 403
    proof = {"operatorToken": state(api).settings.api_write_token}
    assert api.post(target, headers=a, json=proof).is_success
    old = UUID(profile(api, a)["id"])
    i = issue(api, a, "test")
    assert api.post(target, headers=b, json=proof).is_success
    assert not db.get(OrganizationInvite, UUID(i))
    assert db.get_one(Person, old).legacy_account_id not in (None, FOUNDER_ACCOUNT_ID)
    assert api.delete(V + "/me", headers=b).status_code == 403


def test_personal_binding(api: TestClient, db: Session, sent: list[str]) -> None:
    a = login(api, "a")
    org = db.get_one(Account, UUID(profile(api, a)["organization"]["id"]))
    person = db.get_one(Person, UUID(profile(api, a)["id"]))
    for attr, new in (("kind", "team"), ("principal_id", None)):
        with db.begin_nested() as rollback:
            setattr(org, attr, new)
            with pytest.raises(ConflictError):
                organizations.sole_personal(db, org, person)
            rollback.rollback()
    join(api, sent, a, "b", "viewer")
    proof = {"operatorToken": state(api).settings.api_write_token}
    assert api.post(V + "/me/founder", headers=a, json=proof).status_code == 409


def test_legacy_founder_departure(api: TestClient, db: Session, sent: list[str]) -> None:
    settings = state(api).settings
    a, b = login(api, "a"), login(api, "b")
    old = UUID(profile(api, a)["id"])
    proof = {"operatorToken": settings.api_write_token}
    path = V + "/me/founder"
    assert api.post(path, headers=a, json=proof).is_success
    invite = issue(api, a, "next")
    settings.organizations = False
    assert api.post(path, headers=b, json=proof).is_success
    settings.organizations = True
    organizations.sync(db, settings, write=True)
    db.commit()
    assert db.get_one(Person, old).legacy_account_id not in (FOUNDER_ACCOUNT_ID, None)
    assert not db.get(OrganizationInvite, UUID(invite))


def test_founder_removal_sticks(api: TestClient, db: Session, sent: list[str]) -> None:
    settings = state(api).settings
    settings.founder_emails = "a@example.com"
    a = login(api, "a")
    who = UUID(profile(api, a)["id"])
    join(api, sent, a, "other", "owner")
    assert api.post(V + "/organization/leave", headers=a).is_success
    person = db.get_one(Person, who)
    organizations.reconcile(db, settings, person.principal_id, person.email, None)
    db.commit()
    assert not db.get(Membership, (FOUNDER_ACCOUNT_ID, who))
    assert person.legacy_account_id and person.legacy_account_id != FOUNDER_ACCOUNT_ID


def test_verified_change(api: TestClient, db: Session) -> None:
    sub = uuid4().hex
    user = login(api, "one", subject=sub)
    assert profile(api, user)["email"] == "one@example.com"
    assert profile(api, signed("two", sub))["email"] == "two@example.com"


def test_camera_actor(api: TestClient, db: Session) -> None:
    state(api).settings.browser_camera = "on"
    a = team(api, login(api, "a"))
    p = place(db, a["X-Organization"])
    base = V + f"/places/{p.id}"
    key = api.post(base + "/keys", headers=a, json={"label": "a", "scopes": ["camera:link"]}).json()
    child = base + "/browser-camera/link"
    h = bearer(key["key"])
    assert api.post(child, headers=h).is_success
    assert db.scalar(
        select(AuditEvent).where(
            AuditEvent.actor_kind == "key",
            AuditEvent.actor_id == UUID(key["id"]),
            AuditEvent.action == "key.issued",
        )
    )
    assert api.patch(V + "/organization", headers=a, json={"linksAllowed": False}).is_success
    assert api.post(child, headers=h).status_code == 403


def test_existing_member(api: TestClient, sent: list[str]) -> None:
    a = team(api, login(api, "a"))
    b = join(api, sent, a, "b", "viewer")
    issue(api, a, "b", "admin")
    assert accept(api, b, sent[-1]).status_code == 409
    assert profile(api, b)["organization"]["role"] == "viewer"


def test_plan_fields(api: TestClient, db: Session) -> None:
    settings = state(api).settings
    h = team(api, login(api, "a"))
    org = db.get_one(Account, UUID(h["X-Organization"]))
    values = {
        "seats": 8,
        "storageBytes": 500,
        "dailyScans": 3,
        "dailyBuilds": 4,
        "places": 10,
        "ownedTeams": 2,
    }
    settings.organization_plans = {"example": values}
    org.plan = "example"
    db.commit()
    assert api.get(V + "/entitlements", headers=h).json() == dict(
        plan="example", sso=False, activityLog=True, **values
    )
    from app.services.entitlements import limits

    settings.organizations = False
    base = limits(settings, "example")
    assert base.storage_bytes is None and base.seats is None and not base.activity_log
    assert (base.daily_builds, base.daily_scans, base.places) == (
        settings.customer_daily_builds,
        settings.customer_daily_scans,
        settings.customer_max_places,
    )


def test_member_lock(api: TestClient, db: Session, engine: Any) -> None:
    from sqlalchemy import select
    from sqlalchemy.exc import OperationalError

    a = team(api, login(api, "a"))
    org = UUID(a["X-Organization"])
    organizations.locked(db, org)
    with Session(engine) as tx, pytest.raises(OperationalError) as exc:
        tx.scalar(select(Account.id).where(Account.id == org).with_for_update(nowait=True))
    assert getattr(exc.value.orig, "sqlstate", None) == "55P03"


def test_shared_tenant(api: TestClient, db: Session) -> None:
    a, b = login(api, "a"), login(api, "b")
    p = place(db, profile(api, a)["organization"]["id"])
    assert api.post(
        V + f"/places/{p.id}/shares", headers=a, json={"email": "b@example.com", "role": "editor"}
    ).is_success
    caller = authorize(api, b, f"/scenes/{p.id}", scene_id=p.id)
    assert caller.shared_place == p.id and caller.owner_id == p.owner_id
    assert caller.person_id == UUID(profile(api, b)["id"])
