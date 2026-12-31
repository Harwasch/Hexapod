"""Organization lifecycle and request budgets exercised against the real API."""

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from app.models.account import (
    FOUNDER_ACCOUNT_ID,
    GUEST_ACCOUNT_ID,
    Account,
    AuditEvent,
    Membership,
    OrganizationInvite,
    Person,
    PlaceKey,
    PlaceShare,
)
from app.models.base import utcnow
from app.models.scene import Scene, SceneScan
from app.services import full_delete, place_keys, place_retention
from tests.rlson import read_scope_cost
from tests.test_organizations import Headers, V, accept, issue, login, profile, team
from tests.test_organizations import api as api
from tests.test_organizations import sent as sent
from tests.test_query_counts import counting
from tests.test_scan_lockdown import bearer, token


def signed(name: str, subject: str | None = None, **claims: Any) -> Headers:
    return bearer(
        token(
            subject or uuid4().hex,
            email=f"{name}@example.com",
            iss="https://example.com",
            aud="https://example.com",
            **claims,
        )
    )


def place(db: Session, org: str | UUID) -> Scene:
    p = Scene(name="Room", owner_id=UUID(str(org)))
    db.add(p)
    db.commit()
    return p


def actions(db: Session, org: UUID) -> set[str]:
    return set(db.scalars(select(AuditEvent.action).where(AuditEvent.account_id == org)))


def test_request_costs(api: TestClient, db: Session, engine: Engine) -> None:
    settings = api.app.state.settings  # type: ignore[attr-defined]
    settings.founder_emails = "chief@example.com"
    a, b, f = login(api, "one"), login(api, "two"), login(api, "chief")
    p = place(db, profile(api, a)["organization"]["id"])
    g = place(db, GUEST_ACCOUNT_ID)
    _, k = place_keys.issue(
        db, owner_id=g.owner_id, scene_id=g.id, label="visit", scopes=["place:view"]
    )
    db.commit()
    assert api.post(
        V + f"/places/{p.id}/shares", headers=a, json={"email": "two@example.com", "role": "viewer"}
    ).is_success
    # Measured with the previous release on the same additive schema.
    from app.main import create_app

    legacy = create_app(settings.model_copy(update={"organizations": False}))
    legacy.dependency_overrides.update(api.app.dependency_overrides)  # type: ignore[attr-defined]
    for enabled, client in [(False, TestClient(legacy)), (True, api)]:
        for name, h, path, off, on in [
            ("list", a, "/scenes", 8, 7),
            ("place", a, f"/scenes/{p.id}", 6, 5),
            ("team", a, "/memberships", 0, 2),
            ("shared", b, f"/scenes/{p.id}", 3, 6),
            ("founder", f, "/scenes", 4, 5),
            ("guest", bearer(k), f"/scenes/{g.id}", 6, 5),
        ]:
            client.get(V + path, headers=h)
            with counting(engine) as sql:
                result = client.get(V + path, headers=h)
            assert result.status_code == (
                404 if not enabled and name in ("team", "shared") else 200
            )
            if enabled:
                assert all(s.startswith("SELECT") for s in sql), name
                assert len(sql) <= on + read_scope_cost(sql), (name, len(sql))
                if name != "guest":
                    assert (
                        sum("people" in s and "memberships" in s and "accounts" in s for s in sql)
                        == 1
                    )
            else:
                assert len(sql) == off + read_scope_cost(sql), (name, len(sql))


def test_legacy_founder_sync(api: TestClient, db: Session) -> None:
    settings = api.app.state.settings  # type: ignore[attr-defined]
    old = login(api, "old")
    new = login(api, "new")
    payload = {"operatorToken": settings.api_write_token}
    assert api.post(V + "/me/founder", headers=old, json=payload).is_success
    settings.organizations = False
    assert api.post(V + "/me/founder", headers=new, json=payload).is_success
    settings.organizations = True
    assert (
        api.get(V + "/me", headers=old | {"X-Organization": str(FOUNDER_ACCOUNT_ID)}).status_code
        == 404
    )
    assert api.get(V + "/me", headers=new).json()["founder"]
    assert not api.get(V + "/me", headers=old).json()["founder"]
    assert (
        len(list(db.scalars(select(Membership).where(Membership.account_id == FOUNDER_ACCOUNT_ID))))
        == 1
    )


def test_config_and_age_reconcile(api: TestClient, db: Session) -> None:
    settings = api.app.state.settings  # type: ignore[attr-defined]
    f = login(api, "configured")
    h = signed("age")
    assert api.get(V + "/me", headers=h).is_success
    settings.organizations = False
    assert api.post(V + "/me/age", headers=h, json={"confirmed": True}).is_success
    settings.founder_emails = "configured@example.com"
    settings.organizations = True
    assert not api.get(V + "/me", headers=f).json()["founder"]
    assert api.get(V + "/me", headers=f | {"X-Organization": str(FOUNDER_ACCOUNT_ID)}).json()[
        "founder"
    ]
    assert api.get(V + "/me", headers=h).json()["ageConfirmed"]
    settings.organizations = False
    assert api.delete(V + "/me", headers=h).is_success
    settings.organizations = True
    assert api.get(V + "/me", headers=h).status_code == 401


def test_sync_preflight(api: TestClient, db: Session) -> None:
    from app.services import organizations

    settings = api.app.state.settings  # type: ignore[attr-defined]
    settings.organizations = False
    h = login(api, "legacy")
    home = UUID(api.get(V + "/me", headers=h).json()["accountId"])
    settings.organizations = True
    with pytest.raises(RuntimeError, match="sync"):
        organizations.check_sync(db, settings)
    from app.main import create_app

    candidate = create_app(settings)
    candidate.dependency_overrides.update(api.app.dependency_overrides)  # type: ignore[attr-defined]
    with pytest.raises(RuntimeError, match="sync"), TestClient(candidate):
        pytest.fail("Startup must check legacy state before serving requests")
    assert organizations.sync(db, settings, write=False) > 0
    assert not db.scalar(select(Membership).where(Membership.account_id == home))
    assert organizations.sync(db, settings, write=True) > 0
    db.commit()
    assert organizations.sync(db, settings, write=True) == 0
    organizations.check_sync(db, settings)
    assert profile(api, h)["organization"]["id"] == str(home)


@pytest.mark.parametrize("enabled", [False, True])
def test_final_erase(api: TestClient, db: Session, enabled: bool, sent: list[str]) -> None:
    name = uuid4().hex
    email = f"{name}@example.com"
    a = login(api, name)
    b = login(api, "other")
    p = place(db, profile(api, b)["organization"]["id"])
    user = db.get_one(Person, UUID(profile(api, a)["id"]))
    user.name = name
    user.photo_key = name + ".jpg"
    principal = user.principal_id
    home = user.last_account_id
    assert home
    db.commit()
    issue(api, b, name)
    assert api.post(
        V + f"/places/{p.id}/shares", headers=b, json={"email": email, "role": "viewer"}
    ).is_success
    settings = api.app.state.settings  # type: ignore[attr-defined]
    settings.organizations = enabled
    assert api.delete(V + "/me", headers=a).is_success
    db.expire_all()
    full_delete.finish_accounts(db, utcnow() + timedelta(days=8))
    db.commit()
    # to_jsonb(row) searches every column, including JSON and array values.
    for table in db.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname='public'")):
        ident = db.get_bind().dialect.identifier_preparer.quote(table)
        assert not db.scalar(
            text(
                f"SELECT EXISTS(SELECT FROM public.{ident} AS t "
                "WHERE strpos(lower(to_jsonb(t)::text),:name)>0 OR strpos(to_jsonb(t)::text,:principal)>0)"
            ),
            {"name": name, "principal": principal},
        ), table
    assert api.get(V + "/me", headers=a).status_code == 200
    settings.organizations = True
    assert not api.get(V + "/me", headers=a).json()["ageConfirmed"]
    assert api.post(V + "/me/age", headers=a, json={"confirmed": True}).is_success
    assert profile(api, a)["organization"]["id"] != str(home)


@pytest.mark.parametrize("remove", [False, True])
def test_issuer_authority(api: TestClient, db: Session, sent: list[str], remove: bool) -> None:
    a = team(api, login(api, "a"))
    p = place(db, a["X-Organization"])
    b = login(api, "b")
    issue(api, a, "b", "owner")
    assert accept(api, b, sent[-1]).is_success
    b["X-Organization"] = a["X-Organization"]
    person = profile(api, b)["id"]
    path = V + f"/places/{p.id}"
    r = api.post(path + "/keys", headers=b, json={"label": "k", "scopes": ["place:view"]}).json()
    issue(api, b, "other", "owner")
    share = api.post(
        path + "/shares", headers=a, json={"email": "b@example.com", "role": "editor"}
    ).json()
    member = V + "/memberships/" + person
    if remove:
        assert api.delete(member, headers=a).is_success
        assert not db.get(PlaceShare, UUID(share["id"]))
    else:
        assert api.patch(member, headers=a, json={"role": "viewer"}).is_success
    assert api.get(V + f"/scenes/{p.id}", headers=bearer(r["key"])).status_code == 401
    key = db.get_one(PlaceKey, UUID(r["id"]))
    assert key.revoked_at and str(key.issued_by) == person
    assert accept(api, login(api, "other"), sent[-1]).status_code == 404
    assert not db.scalar(
        select(OrganizationInvite).where(OrganizationInvite.account_id == p.owner_id)
    )
    assert {
        "key.revoked",
        "invite.revoked",
        "invite.accepted",
        "share.granted",
        "membership.removed" if remove else "membership.role",
    } <= actions(db, p.owner_id)


def test_no_links_and_suspension(api: TestClient, db: Session) -> None:
    a = team(api, login(api, "a"))
    p = place(db, a["X-Organization"])
    path = V + f"/places/{p.id}"
    read = V + f"/scenes/{p.id}"

    def make(scope: str) -> Any:
        return api.post(path + "/keys", headers=a, json={"label": "k", "scopes": [scope]})

    view = bearer(make("place:view").json()["key"])
    raw = bearer(make("place:read").json()["key"])
    assert api.patch(V + "/organization", headers=a, json={"linksAllowed": False}).is_success
    assert api.get(read, headers=view).status_code == 401
    assert make("place:view").status_code == 403
    api.app.state.settings.browser_camera = "on"  # type: ignore[attr-defined]
    assert api.post(path + "/browser-camera/link", headers=a).status_code == 403
    assert api.get(read, headers=raw).is_success
    org = db.get_one(Account, p.owner_id)
    org.suspended_at = utcnow()
    db.commit()
    assert api.get(read, headers=raw).status_code == 401
    org.deleted_at, org.suspended_at = utcnow(), None
    db.commit()
    assert api.get(read, headers=raw).status_code == 401


def test_inviter_rechecked(api: TestClient, db: Session, sent: list[str]) -> None:
    a = team(api, login(api, "a"))
    b = login(api, "b")
    issue(api, a, "b", "admin")
    assert accept(api, b, sent[-1]).is_success
    b["X-Organization"] = a["X-Organization"]
    issue(api, a, "c", "owner")
    assert (
        api.post(
            V + "/invites", headers=b, json={"email": "c@example.com", "role": "viewer"}
        ).status_code
        == 403
    )
    row = db.get_one(Membership, (UUID(a["X-Organization"]), UUID(profile(api, a)["id"])))
    row.role = "admin"
    db.commit()
    assert accept(api, login(api, "c"), sent[-1]).status_code == 404


def test_team_lifecycle(
    api: TestClient, db: Session, sent: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "organizations", True)
    sub = uuid4().hex
    personal = login(api, "one", subject=sub)
    a = team(api, personal)
    org = a["X-Organization"]
    p = place(db, org)
    other = uuid4().hex
    b = login(api, "two", subject=other)
    issue(api, a, "two", "admin")
    assert accept(api, b, sent[-1]).is_success
    b["X-Organization"] = a["X-Organization"]
    recipient = profile(api, b)["id"]
    path = V + "/organization"
    transfer = path + "/transfer"
    for claims in (
        {},
        {"auth_time": int(utcnow().timestamp()) - 301},
        {"auth_time": int(utcnow().timestamp()) + 60},
    ):
        stale = signed("one", sub, **claims) | {"X-Organization": org}
        assert api.delete(path, headers=stale).status_code == 403
        assert api.post(transfer, headers=stale, json={"personId": recipient}).status_code == 403

    def fresh(name: str, subject: str) -> Headers:
        return signed(name, subject, auth_time=int(utcnow().timestamp())) | {"X-Organization": org}

    owner = fresh("one", sub)
    new = fresh("two", other)
    assert api.delete(path, headers=new).status_code == 403
    assert api.post(transfer, headers=owner, json={"personId": str(uuid4())}).status_code == 404
    assert api.post(transfer, headers=owner, json={"personId": recipient}).is_success
    assert profile(api, a)["organization"]["role"] == "admin"
    assert profile(api, b)["organization"]["role"] == "owner"
    assert api.delete(path, headers=owner).status_code == 403
    assert api.delete(path, headers=new).status_code == 202
    assert api.get(V + "/scenes", headers=a).status_code == 404
    assert api.get(V + "/scenes", headers=new).status_code == 404
    assert api.post(path + "/cancel-deletion", headers=owner).status_code in (403, 404)
    assert api.post(path + "/cancel-deletion", headers=new).is_success
    assert api.get(V + f"/scenes/{p.id}", headers=a).is_success
    assert api.delete(path, headers=new).is_success
    place_retention.purge(db, utcnow() + timedelta(days=6), write=True)
    db.commit()
    db.expire_all()
    assert db.get(Scene, p.id) is not None
    db.execute(
        text("UPDATE accounts SET deleted_at=now()-interval '8 days' WHERE id=:id"), {"id": org}
    )
    db.commit()
    assert api.post(path + "/cancel-deletion", headers=new).status_code in (404, 409, 410)
    place_retention.purge(db, utcnow() + timedelta(days=8), write=True)
    db.commit()
    assert not db.scalar(select(Scene.id).where(Scene.owner_id == UUID(org)))
    assert not db.scalar(select(Membership).where(Membership.account_id == UUID(org)))
    assert {
        "organization.transferred",
        "organization.restored",
        "organization.purged",
        "place.purged",
    } <= actions(db, UUID(org))


def test_team_limits(api: TestClient, db: Session) -> None:
    settings = api.app.state.settings  # type: ignore[attr-defined]
    settings.customer_new_accounts_per_day = 5
    a = login(api, "a")
    for _ in range(3):
        team(api, a)
    assert api.post(V + "/organizations", headers=a, json={"name": "More"}).status_code == 429
    assert api.get(V + "/entitlements", headers=a).json()["ownedTeams"] == 3
    login(api, "b")


def test_build_budget(api: TestClient, db: Session) -> None:
    settings = api.app.state.settings  # type: ignore[attr-defined]
    settings.customer_daily_builds = 1
    a = login(api, "a")
    for i in range(2):
        h = team(api, a)
        p = place(db, h["X-Organization"])
        assert (
            api.post(V + f"/scenes/{p.id}/build", headers=h, json={}).status_code == 429
        ) == bool(i)


def test_founder_and_shared_editor(api: TestClient, db: Session) -> None:
    settings = api.app.state.settings  # type: ignore[attr-defined]
    settings.customer_daily_builds = 1
    p = place(db, FOUNDER_ACCOUNT_ID)
    b = login(api, "b")
    db.add(PlaceShare(scene_id=p.id, account_id=p.owner_id, email="b@example.com", role="editor"))
    db.commit()
    path = V + f"/scenes/{p.id}"
    assert api.post(path + "/build", headers=b, json={}).status_code != 429
    assert api.post(path + "/build", headers=b, json={}).status_code == 429
    for root in ("places", "scenes"):
        assert api.delete(V + f"/{root}/{p.id}", headers=b).status_code == 404


def test_link_policy(api: TestClient, db: Session) -> None:
    a = team(api, login(api, "a"))
    p = place(db, a["X-Organization"])
    path = V + f"/places/{p.id}"

    def make(**body: Any) -> Any:
        return api.post(path + "/links", headers=a, json=body)

    for days in (0, 1, 31, 365):
        assert make(days=days).status_code == 422
    for days in (7, 30, 90):
        assert make(days=days).is_success
    assert api.patch(V + "/organization", headers=a, json={"maxLinkDays": 365}).is_success
    long = make(days=365).json()
    assert api.patch(V + "/organization", headers=a, json={"maxLinkDays": 30}).is_success
    assert "link.shortened" in actions(db, p.owner_id)
    expires = db.get_one(PlaceShare, UUID(long["id"])).expires_at
    assert expires and timedelta(days=29) < expires - utcnow() <= timedelta(days=30)
    data = make().json()
    share = db.get_one(PlaceShare, UUID(data["id"]))
    assert share.expires_at and timedelta(days=6) < share.expires_at - utcnow() <= timedelta(days=7)

    def redeem() -> Any:
        return api.post(V + "/shares/open", json={"token": data["token"]})

    one = redeem().json()["bearer"]
    two = redeem().json()["bearer"]
    assert one != two
    logs = api.get(V + "/activity?action=link.opened", headers=a).json()
    assert len(logs) == 1
    assert "link.created" in actions(db, p.owner_id)
    assert api.delete(path + "/shares/" + data["id"], headers=a).is_success
    for session in (one, two):
        assert api.get(V + f"/scenes/{p.id}", headers=bearer(session)).status_code == 401
    assert redeem().status_code == 404


@pytest.mark.parametrize("reason", ["expired", "place", "org", "links"])
def test_open_session_checked(api: TestClient, db: Session, reason: str) -> None:
    a = team(api, login(api, "a"))
    p = place(db, a["X-Organization"])
    data = api.post(
        V + f"/places/{p.id}/links",
        headers=a,
        json={"days": 7},
    ).json()

    def redeem() -> Any:
        return api.post(V + "/shares/open", json={"token": data["token"]})

    h = bearer(redeem().json()["bearer"])
    org = db.get_one(Account, p.owner_id)
    if reason == "expired":
        db.get_one(PlaceShare, UUID(data["id"])).expires_at = utcnow()
    elif reason == "place":
        p.deleted_at = utcnow()
    elif reason == "org":
        org.deleted_at = utcnow()
    else:
        org.settings = {"linksAllowed": False}
    db.commit()
    assert api.get(V + f"/scenes/{p.id}", headers=h).status_code == 401
    assert redeem().status_code == 404


@pytest.mark.parametrize("scope", ["organization", "sender", "address"])
def test_mail_budget(api: TestClient, sent: list[str], scope: str) -> None:
    settings = api.app.state.settings  # type: ignore[attr-defined]
    setattr(settings, f"invite_{scope}_per_day", 1)
    a = login(api, "one")
    i = issue(api, a, "other")
    assert api.post(V + f"/invites/{i}/resend", headers=a).status_code == 429
    if scope == "sender":
        a = team(api, a)
    if scope == "address":
        a = login(api, "second")
    assert (
        api.post(
            V + "/invites",
            headers=a,
            json={
                "email": "other@example.com" if scope == "address" else "new@example.com",
                "role": "viewer",
            },
        ).status_code
        == 429
    )
    assert len(sent) == 1


def test_link_request_limits(api: TestClient) -> None:
    assert api.post(V + "/shares/open", json={"token": "x" * 4096}).status_code == 413
    assert 429 in {
        api.post(V + "/shares/open", json={"token": "x" * 43}).status_code for _ in range(60)
    }


def test_viewer_and_first_visit(
    api: TestClient, db: Session, sent: list[str], engine: Engine
) -> None:
    a = team(api, login(api, "a"))
    p = place(db, a["X-Organization"])
    path = V + f"/scenes/{p.id}"
    b = login(api, "b")
    issue(api, a, "b")
    assert accept(api, b, sent[-1]).is_success
    b["X-Organization"] = a["X-Organization"]
    assert api.get(V + "/scenes?deleted=true", headers=b).status_code == 403
    assert api.post(
        V + f"/places/{p.id}/shares", headers=a, json={"email": "c@example.com", "role": "viewer"}
    ).is_success
    h = signed("c")
    with counting(engine) as sql:
        assert api.get(path, headers=h).status_code == 403
    assert all("place_shares" not in query for query in sql)
    assert api.post(V + "/me/age", headers=h, json={"confirmed": True}).is_success
    assert api.get(path, headers=h).is_success
    other = place(db, p.owner_id)
    missing = api.get(V + f"/scenes/{uuid4()}", headers=h)
    forbidden = api.get(V + f"/scenes/{other.id}", headers=h)
    assert (
        forbidden.status_code == missing.status_code == 404 and forbidden.json() == missing.json()
    )


def test_filtered_grants_and_csv(api: TestClient, db: Session) -> None:
    a = team(api, login(api, "a"))
    p = place(db, a["X-Organization"])
    q = place(db, p.owner_id)
    b = login(api, "b")
    other = login(api, "b")
    path = V + f"/places/{p.id}/shares"
    key = api.post(path, headers=a, json={"email": "b@example.com", "role": "editor"}).json()["id"]
    assert api.delete(V + f"/places/{q.id}/shares/{key}", headers=a).status_code == 404
    read = V + f"/scenes/{p.id}"
    assert api.get(read, headers=b).is_success
    assert api.get(read, headers=other).status_code == 404
    db.get_one(Account, p.owner_id).suspended_at = utcnow()
    db.add(AuditEvent(account_id=p.owner_id, actor_kind="system", action="=test"))
    db.commit()
    assert api.patch(read, headers=b, json={"keepImproving": True}).status_code == 404
    assert "'=test" in api.get(V + "/activity.csv", headers=a).text
    assert (
        api.get(V + "/me", headers=[*a.items(), ("X-Organization", str(p.owner_id))]).status_code
        == 404
    )


def test_lock_checks_current_authority(api: TestClient, db: Session) -> None:
    from app.api.gate import Caller, lock_member
    from app.services.errors import NotFoundError

    a = team(api, login(api, "a"))
    person = UUID(profile(api, a)["id"])
    org = UUID(a["X-Organization"])
    before = Caller("customer", org, role="owner", person_id=person)
    db.get_one(Membership, (org, person)).role = "viewer"
    db.commit()
    with pytest.raises(NotFoundError):
        lock_member(db, before)


def test_first_login_serialized(api: TestClient, engine: Engine) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from sqlalchemy import event

    h = signed("new")
    wait = Barrier(2)
    seen: set[Any] = set()

    def meet(conn: Any, cursor: Any, stmt: str, *args: Any) -> None:
        if "FROM people" in stmt and conn not in seen and len(seen) < 2:
            seen.add(conn)
            wait.wait(timeout=15)

    event.listen(engine, "after_cursor_execute", meet)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(api.get, V + "/me", headers=h) for _ in range(2)]
            assert len({f.result().json()["accountId"] for f in futures}) == 1
        assert len(seen) == 2
    finally:
        event.remove(engine, "after_cursor_execute", meet)


def test_staff_and_final_actions(
    api: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "organizations", True)
    h = login(api, "a")
    p = place(db, profile(api, h)["organization"]["id"])
    org = p.owner_id
    assert api.post(V + f"/places/{p.id}/support", headers=h, json={"reason": "Test"}).is_success
    operator = bearer(api.app.state.settings.api_write_token)  # type: ignore[attr-defined]
    assert api.get(V + f"/scenes/{p.id}", headers=operator).is_success
    assert (
        db.scalar(
            select(AuditEvent.actor_kind).where(
                AuditEvent.account_id == org, AuditEvent.action == "support.visit"
            )
        )
        == "staff"
    )
    db.add(SceneScan(scene_id=p.id, stopped_at=utcnow(), deleted_at=utcnow() - timedelta(days=8)))
    db.commit()
    place_retention.purge(db, write=True)
    db.commit()
    assert "scan.purged" in actions(db, org)
    assert api.delete(V + "/me", headers=h).is_success
    place_retention.purge(db, utcnow() + timedelta(days=8), write=True)
    db.commit()
    assert {"account.purged", "place.purged"} <= actions(db, org)


def test_plan_applies_to_budget(api: TestClient, db: Session) -> None:
    settings = api.app.state.settings  # type: ignore[attr-defined]
    settings.organization_plans = {"test": {"dailyBuilds": 0, "places": 0}}
    a = team(api, login(api, "a"))
    org = db.get_one(Account, UUID(a["X-Organization"]))
    org.plan = "test"
    p = place(db, org.id)
    assert api.get(V + "/entitlements", headers=a).json()["dailyBuilds"] == 0
    assert api.post(V + f"/scenes/{p.id}/build", json={}, headers=a).status_code == 429


def test_team_daily_limit_is_separate(api: TestClient) -> None:
    settings = api.app.state.settings  # type: ignore[attr-defined]
    settings.new_teams_per_day = 1
    team(api, login(api, "a"))
    b = login(api, "b")
    assert api.post(V + "/organizations", headers=b, json={"name": "Second"}).status_code == 429


def test_visitor_days(api: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api.v1 import organizations

    a = team(api, login(api, "a"))
    p = place(db, a["X-Organization"])
    link = api.post(V + f"/places/{p.id}/links", headers=a, json={}).json()

    def visit(agent: str) -> None:
        assert api.post(
            V + "/shares/open", headers={"User-Agent": agent}, json={"token": link["token"]}
        ).is_success

    visit("Firefox")
    visit("Firefox")
    visit("Safari")
    assert len(api.get(V + "/activity?action=link.opened", headers=a).json()) == 2
    tomorrow = utcnow() + timedelta(days=1)
    monkeypatch.setattr(organizations, "utcnow", lambda: tomorrow)
    visit("Safari")
    assert len(api.get(V + "/activity?action=link.opened", headers=a).json()) == 3


def test_smtp_delivery_is_injectable(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from email.message import EmailMessage
    from smtplib import SMTPException
    from unittest.mock import MagicMock

    relay = MagicMock()
    monkeypatch.setattr("smtplib.SMTP_SSL", relay)
    settings = api.app.state.settings  # type: ignore[attr-defined]
    settings.invite_smtp_host = "smtp.example.com"
    settings.invite_from = "invites@example.com"
    settings.public_web_base = "https://example.com"
    a = login(api, "a")
    issue(api, a, "b")
    send = relay.return_value.__enter__.return_value.send_message
    message = send.call_args.args[0]
    assert isinstance(message, EmailMessage) and message["To"] == "b@example.com"
    assert "https://example.com/#invite=" in message.get_content()
    send.side_effect = SMTPException("internal detail")
    result = api.post(V + "/invites", headers=a, json={"email": "c@example.com", "role": "viewer"})
    assert result.status_code == 409 and "internal detail" not in result.text


@pytest.mark.parametrize("role", ["viewer", "editor", "admin", "owner"])
def test_signed_access_by_role(api: TestClient, db: Session, sent: list[str], role: str) -> None:
    a = team(api, login(api, "one"))
    p = place(db, a["X-Organization"])
    h = login(api, "two")
    issue(api, a, "two", role)
    assert accept(api, h, sent[-1]).is_success
    h["X-Organization"] = a["X-Organization"]
    assert api.get(V + f"/scenes/{p.id}", headers=h).is_success
    assert api.patch(V + f"/scenes/{p.id}", headers=h, json={"keepImproving": True}).is_success == (
        role != "viewer"
    )
    assert api.get(V + "/memberships", headers=h).is_success == (role in ("admin", "owner"))
    assert api.patch(V + "/organization", headers=h, json={"name": "Team"}).is_success == (
        role == "owner"
    )
    assert api.get(V + "/activity.csv", headers=h).is_success == (role in ("admin", "owner"))
    assert api.get(V + f"/places/{p.id}/keys", headers=h).is_success == (role != "viewer")
    assert api.get(V + f"/places/{p.id}/support", headers=h).is_success == (
        role in ("admin", "owner")
    )
    assert api.get(V + "/workspace", headers=h).status_code in (403, 404)


def test_replaced_founder_has_no_explicit_access(api: TestClient, db: Session) -> None:
    a = login(api, "one")
    b = login(api, "two")
    payload = {"operatorToken": api.app.state.settings.api_write_token}  # type: ignore[attr-defined]
    for h in (a, b):
        assert api.post(V + "/me/founder", headers=h, json=payload).is_success
    assert (
        api.get(V + "/me", headers=a | {"X-Organization": str(FOUNDER_ACCOUNT_ID)}).status_code
        == 404
    )


def test_bad_share_binding(api: TestClient, db: Session) -> None:
    a = team(api, login(api, "one"))
    p = place(db, a["X-Organization"])
    h = login(api, "two")
    db.add(
        PlaceShare(
            account_id=FOUNDER_ACCOUNT_ID, scene_id=p.id, role="viewer", email="two@example.com"
        )
    )
    db.commit()
    assert api.get(V + f"/scenes/{p.id}", headers=h).status_code == 404


def test_team_key_revocation_atomic(api: TestClient, db: Session, sent: list[str]) -> None:
    from sqlalchemy import event

    a = team(api, login(api, "one"))
    p = place(db, a["X-Organization"])
    b = login(api, "two")
    issue(api, a, "two", "editor")
    assert accept(api, b, sent[-1]).is_success
    b["X-Organization"] = a["X-Organization"]
    key = api.post(
        V + f"/places/{p.id}/keys", headers=b, json={"label": "work", "scopes": ["place:read"]}
    ).json()

    def fail(mapper: Any, conn: Any, row: AuditEvent) -> None:
        if row.action == "key.revoked":
            raise RuntimeError("audit unavailable")

    event.listen(AuditEvent, "before_insert", fail)
    try:
        with pytest.raises(RuntimeError, match="audit unavailable"):
            api.delete(V + "/memberships/" + profile(api, b)["id"], headers=a)
    finally:
        event.remove(AuditEvent, "before_insert", fail)
    assert profile(api, b)["organization"]["id"] == str(p.owner_id)
    assert api.get(V + f"/scenes/{p.id}", headers=bearer(key["key"])).is_success


def test_audit_lifecycle(api: TestClient, db: Session, sent: list[str]) -> None:
    subject = uuid4().hex
    a = login(api, "a", subject=subject)
    home = UUID(profile(api, a)["organization"]["id"])
    renamed = signed("renamed", subject, auth_time=int(utcnow().timestamp()))
    assert api.patch(V + "/people/me", headers=renamed, json={"name": "Test"}).is_success
    assert {"person.created", "person.age", "person.updated", "person.email"} <= actions(db, home)
    t = team(api, renamed)
    p = place(db, t["X-Organization"])
    assert api.patch(V + "/organization", headers=t, json={"name": "Second"}).is_success
    scan = SceneScan(scene_id=p.id, stopped_at=utcnow())
    db.add(scan)
    db.commit()
    path = V + f"/places/{p.id}"
    b = login(api, "b")
    grant = api.post(
        path + "/shares", headers=t, json={"role": "viewer", "email": "b@example.com"}
    ).json()
    assert api.get(V + f"/scenes/{p.id}", headers=b).is_success
    assert api.delete(path + "/shares/" + grant["id"], headers=t).is_success
    for target in (path + f"/scans/{scan.id}", path):
        assert api.delete(target, headers=t).is_success
        assert api.post(target + "/restore", headers=t).is_success
    assert api.get(V + "/activity.csv", headers=t).is_success
    assert {
        "organization.created",
        "membership.joined",
        "organization.updated",
        "share.granted",
        "share.claimed",
        "share.revoked",
        "scan.deleted",
        "scan.restored",
        "place.deleted",
        "place.restored",
        "activity.exported",
    } <= actions(db, p.owner_id)


def test_team_ownership_limit(api: TestClient) -> None:
    settings = api.app.state.settings  # type: ignore[attr-defined]
    settings.customer_owned_teams = 1
    h = login(api, "one")
    team(api, h)
    assert api.post(V + "/organizations", headers=h, json={"name": "Next"}).status_code == 429


def test_unverified_link_is_not_an_email_share(api: TestClient, db: Session) -> None:
    a = team(api, login(api, "owner"))
    p = place(db, a["X-Organization"])
    assert api.post(V + f"/places/{p.id}/links", headers=a, json={}).is_success
    assert api.get(V + f"/scenes/{p.id}", headers=login(api, "b", False)).status_code == 404


def test_personal_build_plan_follows_person(api: TestClient, db: Session) -> None:
    settings = api.app.state.settings  # type: ignore[attr-defined]
    settings.organization_plans = {"paused": {"dailyBuilds": 0}}
    a = login(api, "a")
    db.get_one(Account, UUID(profile(api, a)["organization"]["id"])).plan = "paused"
    db.commit()
    t = team(api, a)
    p = place(db, t["X-Organization"])
    assert api.post(V + f"/scenes/{p.id}/build", json={}, headers=t).status_code == 429


@pytest.mark.parametrize("via_key", [False, True])
def test_browser_build_budget(api: TestClient, db: Session, via_key: bool) -> None:
    from unittest.mock import Mock

    from app.models import Capture
    from app.models.scene import Sensor
    from app.services import browser_scan

    settings = api.app.state.settings  # type: ignore[attr-defined]
    settings.browser_camera = "on"
    settings.customer_daily_builds = 1
    h = login(api, "a")
    t = team(api, h)
    p = place(db, t["X-Organization"])
    sen = Sensor(scene_id=p.id, name="Camera", kind="browser", simulated=False)
    db.add(sen)
    db.commit()
    headers = t
    if via_key:
        key = api.post(
            V + f"/places/{p.id}/keys",
            headers=t,
            json={"label": "camera", "scopes": ["sensor:publish"]},
        )
        assert key.is_success
        headers = bearer(key.json()["key"])
    r = api.post(
        V + f"/places/{p.id}/browser-camera/{sen.id}/recordings",
        headers=headers,
        json={"startedAt": utcnow().isoformat(), "durationS": 1},
    )
    assert r.is_success, r.status_code
    cap = db.get_one(Capture, UUID(r.json()["captureId"]))
    scan = SceneScan(scene_id=p.id, sensor_id=sen.id, capture_id=cap.id, stopped_at=utcnow())
    db.add(scan)
    db.commit()
    other = team(api, h)
    q = place(db, other["X-Organization"])
    assert api.post(V + f"/scenes/{q.id}/build", json={}, headers=other).status_code != 429
    browser_scan.start_build(db, settings, p, scan, Mock())
    assert scan.build_job_id is None


def test_replacement_signs_in_first(api: TestClient, db: Session) -> None:
    from app.services import organizations

    settings = api.app.state.settings  # type: ignore[attr-defined]
    old = login(api, "old")
    previous = UUID(profile(api, old)["id"])
    new = login(api, "new")
    payload = {"operatorToken": settings.api_write_token}
    assert api.post(V + "/me/founder", headers=old, json=payload).is_success
    assert db.scalar(
        select(AuditEvent.id).where(
            AuditEvent.account_id == FOUNDER_ACCOUNT_ID,
            AuditEvent.action == "founder.linked",
            AuditEvent.target_id == previous,
            AuditEvent.actor_id == previous,
        )
    )
    settings.organizations = False
    assert api.post(V + "/me/founder", headers=new, json=payload).is_success
    settings.organizations = True
    assert api.get(V + "/me", headers=new).json()["founder"]
    assert db.get(Membership, (FOUNDER_ACCOUNT_ID, previous)) is None
    assert organizations.sync(db, settings, write=False) == 0
    assert not api.get(V + "/me", headers=old).json()["founder"]


def test_claimed_key_and_recording(api: TestClient, db: Session, sent: list[str]) -> None:
    from app.models.scene import Sensor
    from tests.test_browser_scan import recording

    settings = api.app.state.settings  # type: ignore[attr-defined]
    settings.guest_scans = True
    a = team(api, login(api, "a"))
    b = login(api, "b")
    issue(api, a, "b", "editor")
    assert accept(api, b, sent[-1]).is_success
    b["X-Organization"] = a["X-Organization"]
    who = UUID(profile(api, b)["id"])
    guest = api.post(V + "/guest-scans").json()
    p = db.get_one(Scene, UUID(guest["placeId"]))
    sensor = Sensor(scene_id=p.id, kind="browser", name="Camera", simulated=False)
    db.add(sensor)
    db.flush()
    cap, _ = recording(db, p, sensor)
    key = guest["key"]
    assert api.post(V + "/guest-scans/claim", json={"key": key}, headers=b).is_success
    db.expire_all()
    assert cap.build_person_id == who
    assert "key.changed" in actions(db, p.owner_id)
    assert api.get(V + f"/scenes/{p.id}", headers=bearer(key)).is_success
    assert api.delete(V + f"/memberships/{who}", headers=a).is_success
    assert api.get(V + f"/scenes/{p.id}", headers=bearer(key)).status_code == 401


def test_missing_resource_wording(api: TestClient) -> None:
    h = login(api, "member")
    missing = api.get(V + f"/scenes/{uuid4()}", headers=h)
    assert missing.status_code == 404
    for response in (
        api.get(V + "/me", headers=h | {"X-Organization": str(uuid4())}),
        api.get(V + "/memberships", headers=h | {"X-Organization": "invalid"}),
        api.post(V + "/shares/open", json={"token": "x" * 43}),
    ):
        assert response.status_code == 404
        assert response.json() == missing.json()
