"""Use separate PostgreSQL transactions on both sides of an authority change."""

from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.api import gate
from app.config import Settings
from app.models.account import Account, Membership
from app.models.base import utcnow
from app.services import place_keys, usage
from app.services.ratelimit import RateLimited
from tests.test_organization_rules import place
from tests.test_organizations import V, issue, login, profile, team
from tests.test_organizations import api as api
from tests.test_organizations import sent as sent
from tests.test_team_exit import join, state


@pytest.mark.parametrize(
    "operation",
    [
        "profile",
        "transfer",
        "delete_org",
        "edit",
        "member",
        "invite",
        "pending",
        "share",
        "link",
        "revoke",
        "founder",
        "delete_me",
        "key",
        "unkey",
        "support",
        "withdraw",
        "claim",
        "removed",
        "person",
        "suspended",
        "deleted",
        "cancel",
        "cancel_suspended",
        "cancel_person",
        "parent",
        "camera_role",
        "camera_org",
    ],
)
def test_gate_to_write(
    api: TestClient,
    db: Session,
    engine: Engine,
    sent: list[str],
    monkeypatch: pytest.MonkeyPatch,
    operation: str,
) -> None:
    a = login(api, "a")
    if operation not in ("founder", "delete_me"):
        a = team(api, a)
    me = profile(api, a)
    org = UUID(me["organization"]["id"])
    who = UUID(me["id"])
    target = uuid4().hex
    if operation in ("transfer", "member", "removed", "cancel"):
        target = profile(
            api,
            join(api, sent, a, "b", "owner" if operation in ("removed", "cancel") else "viewer"),
        )["id"]
    base = ""
    if operation in ("share", "link", "revoke", "key", "unkey", "support", "withdraw"):
        base = f"/places/{place(db, org).id}"
    extra = {}
    if operation in ("parent", "camera_role", "camera_org"):
        from tests.test_scan_lockdown import bearer

        state(api).settings.browser_camera = "on"
        base = f"/places/{place(db, org).id}"
        if operation == "parent":
            key = api.post(
                V + base + "/keys", headers=a, json={"label": "a", "scopes": ["camera:link"]}
            ).json()
            a = bearer(key["key"])
    if operation == "pending":
        target = issue(api, a, "x")
    if operation == "revoke":
        target = api.post(V + base + "/links", headers=a, json={}).json()["id"]
    if operation == "unkey":
        target = api.post(
            V + base + "/keys", headers=a, json={"label": "a", "scopes": ["place:view"]}
        ).json()["id"]
    if operation == "withdraw":
        target = api.post(V + base + "/support", headers=a, json={"reason": "unit"}).json()["id"]
    if operation == "claim":
        state(api).settings.guest_scans = True
        extra = {"key": api.post(V + "/guest-scans").json()["key"]}
    if operation in ("cancel", "cancel_suspended", "cancel_person"):
        assert api.delete(V + "/organization", headers=a).status_code == 202
    methods: dict[str, tuple[str, str, dict[str, Any] | None]] = {
        "transfer": ("POST", "/organization/transfer", {"personId": target}),
        "delete_org": ("DELETE", "/organization", None),
        "edit": ("PATCH", "/organization", {"name": "after"}),
        "member": ("PATCH", "/memberships/" + target, {"role": "editor"}),
        "invite": ("POST", "/invites", {"email": "c@example.com", "role": "viewer"}),
        "pending": ("DELETE", "/invites/" + target, None),
        "share": ("POST", base + "/shares", {"email": "c@example.com", "role": "viewer"}),
        "link": ("POST", base + "/links", {}),
        "revoke": ("DELETE", base + "/shares/" + target, None),
        "founder": ("POST", "/me/founder", {"operatorToken": state(api).settings.api_write_token}),
        "delete_me": ("DELETE", "/me", None),
        "key": ("POST", base + "/keys", {"label": "b", "scopes": ["place:read"]}),
        "unkey": ("DELETE", base + "/keys/" + target, None),
        "support": ("POST", base + "/support", {"reason": "unit"}),
        "withdraw": ("DELETE", base + "/support/" + target, None),
        "claim": ("POST", "/guest-scans/claim", extra),
        "cancel": ("POST", "/organization/cancel-deletion", None),
        "cancel_suspended": ("POST", "/organization/cancel-deletion", None),
        "cancel_person": ("POST", "/organization/cancel-deletion", None),
        "parent": ("POST", base + "/browser-camera/link", None),
        "camera_role": ("POST", base + "/browser-camera/link", None),
        "camera_org": ("POST", base + "/browser-camera/link", None),
    }
    method, path, body = methods.get(operation, ("PATCH", "/people/me", {"name": "after"}))
    original = gate._judge

    def change() -> None:
        with Session(engine) as writer, writer.begin():
            tenant = writer.get_one(Account, org, with_for_update=True)
            member = writer.get_one(Membership, (org, who))
            if operation == "removed":
                writer.delete(member)
            elif operation in ("person", "cancel_person"):
                from app.models.account import Person

                writer.get_one(Person, who).deleted_at = utcnow()
            elif operation == "deleted":
                tenant.deleted_at = utcnow()
            elif operation in ("suspended", "cancel_suspended", "camera_org"):
                tenant.suspended_at = utcnow()
            elif operation == "parent":
                from app.models.account import PlaceKey

                writer.get_one(PlaceKey, UUID(key["id"])).revoked_at = utcnow()
            elif operation == "camera_role":
                member.role = "viewer"
            else:
                member.role = "admin"

    def interleave(request: Request, settings: Settings, lazy: gate.LazyDb) -> None:
        original(request, settings, lazy)
        # The original gate transaction still sees the old authority.
        assert lazy().get_one(Membership, (org, who)).role == "owner"
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(change).result()

    monkeypatch.setattr(gate, "_judge", interleave)
    result = api.request(method, V + path, headers=a, json=body)
    assert result.status_code == (
        403 if operation in ("suspended", "camera_role", "camera_org", "parent") else 404
    )


@pytest.mark.parametrize("kind", ["delivery", "teams", "build", "owner", "signups"])
def test_budget_lock(api: TestClient, engine: Engine, db: Session, kind: str) -> None:
    a = login(api, "a")
    b = login(api, "b")
    person = UUID(profile(api, a)["id"])
    other = UUID(profile(api, b)["id"])
    left, right = UUID(team(api, a)["X-Organization"]), UUID(team(api, b)["X-Organization"])
    s = state(api).settings
    s.invite_address_per_day = 1
    s.customer_daily_builds = 1
    s.new_teams_per_day = 3
    s.organization_plans = {"single": {"ownedTeams": 2}}
    home = db.get_one(Account, UUID(profile(api, login(api, "c"))["organization"]["id"]))
    if kind == "signups":
        from datetime import timedelta

        from sqlalchemy import func, select

        s.customer_new_accounts_per_day = 1 + (
            db.scalar(
                select(func.count()).where(
                    Account.kind == "personal", Account.created_at > utcnow() - timedelta(days=1)
                )
            )
            or 0
        )
    if kind == "owner":
        from app.models.account import Person

        user = db.get_one(Person, person)
        db.get_one(Account, user.legacy_account_id).plan = "single"
        db.commit()

    def spend(tx: Session, first: bool) -> None:
        org = left if first else right
        actor = person if first else other
        if kind == "delivery":
            usage.reserve_delivery(tx, s, org, actor, place_keys.digest("limited@example.com"))
        elif kind == "signups":
            usage.admit_new_account(tx, s)
            tx.add(Account(kind="personal"))
        elif kind == "teams":
            usage.admit_team(tx, s, actor)
            tx.add(Account(kind="team"))
        elif kind == "owner":
            usage.admit_owner(tx, s, person)
            tx.add(
                Membership(person_id=person, account_id=home.id if first else right, role="owner")
            )
        else:
            usage.spend(tx, s, org, "build", person_id=person)
        tx.flush()

    spend(db, True)

    def compete() -> None:
        with Session(engine) as tx, pytest.raises(RateLimited):
            spend(tx, False)

    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(compete)
        deadline = monotonic() + 5
        waited = False
        try:
            while not pending.done() and monotonic() < deadline:
                if db.scalar(
                    text(
                        "SELECT EXISTS(SELECT FROM pg_stat_activity WHERE datname=current_database() "
                        "AND pg_backend_pid()=ANY(pg_blocking_pids(pid)))"
                    )
                ):
                    waited = True
                    break
                db.execute(text("select pg_stat_clear_snapshot()"))
                sleep(0.02)
        finally:
            db.commit()
        pending.result()
    assert waited


@pytest.mark.parametrize("same", [True, False])
def test_first_claim(api: TestClient, engine: Engine, db: Session, same: bool) -> None:
    from threading import Barrier

    from sqlalchemy import event, func, select

    from app.models.account import AuditEvent

    a = login(api, "a")
    b = login(api, "b")
    c = b if same else login(api, "b")
    p = place(db, profile(api, a)["organization"]["id"])
    r = api.post(
        V + f"/places/{p.id}/shares", headers=a, json={"email": "b@example.com", "role": "viewer"}
    )
    assert r.is_success
    barrier = Barrier(2)

    def wait(conn: Any, cursor: Any, stmt: str, *args: Any) -> None:
        if stmt.startswith("UPDATE place_shares"):
            barrier.wait(timeout=15)

    event.listen(engine, "before_cursor_execute", wait)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(api.get, V + f"/scenes/{p.id}", headers=h) for h in (b, c)]
            assert sorted(job.result().status_code for job in jobs) == [200, 200 if same else 404]
    finally:
        event.remove(engine, "before_cursor_execute", wait)
    assert barrier.n_waiting == 0
    assert (
        db.scalar(
            select(func.count()).where(
                AuditEvent.account_id == p.owner_id, AuditEvent.action == "share.claimed"
            )
        )
        == 1
    )
