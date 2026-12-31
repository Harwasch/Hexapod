"""Subscription transitions, account isolation and read-only access."""

import time
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.account import Account, OrganizationInvite, Person, PlaceShare
from app.models.base import utcnow
from app.services import entitlements as rights
from app.services import usage
from app.services.ratelimit import RateLimited
from tests.test_billing import PATH, Stripe, customer
from tests.test_billing import paid as paid
from tests.test_billing import stripe as stripe
from tests.test_billing_access import enable
from tests.test_billing_limits import options
from tests.test_organization_rules import place
from tests.test_organizations import V, accept, issue, login, profile, team
from tests.test_organizations import api as api
from tests.test_organizations import sent as sent


def test_paid_builds_reachable(db: Session) -> None:
    s = Settings.model_validate(
        dict(organizations=True, billing="test", billing_plans={"big": {"dailyBuilds": 100}})
    )
    org = Account(kind="team")
    home = Account(principal_id=uuid4().hex)
    db.add_all([org, home])
    db.flush()
    p = Person(principal_id=home.principal_id)
    db.add(p)
    db.flush()
    rights.purchase_order(db, s, org.id, "big", staff=uuid4())
    db.flush()
    for _ in range(100):
        usage.spend(db, s, org.id, "build", person_id=p.id)
    with pytest.raises(RateLimited):
        usage.spend(db, s, org.id, "build")


def test_trial_end_late(paid: TestClient, db: Session, stripe: Stripe) -> None:
    h, _org = customer(paid, db, stripe)
    stripe.status = "trialing"
    stripe.start = int(time.time()) - 1060
    assert stripe.send(paid, stripe.event()) == 204
    r = paid.get(PATH, headers=h).json()
    assert r["status"] == "Trial"


@pytest.mark.parametrize("what", ["join", "share", "key", "invite", "member"])
def test_read_only_exits(api: TestClient, db: Session, sent: list[str], what: str) -> None:
    s = enable(api)
    a = team(api, login(api, "a"))
    b = login(api, "b")
    org = db.get_one(Account, UUID(a["X-Organization"]))
    issue(api, a, "b")
    inv = sent[-1]
    if what == "join":
        home = db.get_one(Account, UUID(profile(api, b)["organization"]["id"]))
        rights.save_state(s, home, {"status": "Read only"})
        db.commit()
        assert accept(api, b, inv).status_code == 200
        return
    p = place(db, org.id)
    sh = PlaceShare(account_id=org.id, scene_id=p.id, email="c@example.com", role="viewer")
    db.add(sh)
    db.commit()
    if what == "member":
        assert accept(api, b, inv).is_success
    from app.services import place_keys

    db.info["audit"] = {"actor_kind": "system"}
    k, _ = place_keys.issue(db, owner_id=org.id, scene_id=p.id, label="v", scopes=["place:view"])
    rights.save_state(s, org, {"status": "Read only"})
    db.commit()
    url = {
        "share": f"/places/{p.id}/shares/{sh.id}",
        "key": f"/places/{p.id}/keys/{k.id}",
        "invite": "/invites/" + str(db.scalar(select(OrganizationInvite.id).limit(1))),
        "member": "/memberships/" + profile(api, b)["id"],
    }[what]
    r = api.delete(V + url, headers=a)
    assert r.is_success, (r.status_code, r.text[:200])


@pytest.mark.parametrize(
    "env",
    [
        dict(billing="off", stripe_secret_key=""),
        dict(
            billing="off",
            stripe_secret_key="sk_test_x",
            stripe_webhook_secret="w",
            billing_return_url="https://example.com",
        ),
        dict(
            billing="test",
            organizations=True,
            stripe_secret_key="sk_test_",
            stripe_webhook_secret="",
            billing_return_url="https://example.com",
        ),
    ],
)
def test_startup(env: dict[str, Any]) -> None:
    ok = True
    try:
        Settings.model_validate(env)
    except ValueError:
        ok = False
    assert ok is (env["billing"] == "off"), ok


def test_service_write_read_only(api: TestClient, db: Session) -> None:
    from app.api.gate import live_service_key
    from tests.test_scan_lockdown import bearer

    s = enable(api)
    a = team(api, login(api, "a"))
    org = db.get_one(Account, UUID(a["X-Organization"]))
    p = place(db, org.id)
    rights.save_state(s, org, {"status": "Read only"})
    db.commit()
    assert s.api_write_token
    h = bearer(live_service_key(s.api_write_token))
    r = api.patch(V + f"/scenes/{p.id}", headers=h, json={"keepImproving": True})
    r2 = api.patch(V + f"/scenes/{p.id}", headers=a, json={"name": "Changed"})
    assert (r.status_code, r2.status_code) == (403, 403), (
        r.status_code,
        r.text[:100],
        r2.status_code,
    )


def test_rollback_keys() -> None:
    for mode in ("test", "off"):
        s = Settings.model_validate(
            dict(organizations=True, billing=mode, stripe_secret_key=" ", stripe_webhook_secret=" ")
        )
        assert s.stripe_secret_key is s.stripe_webhook_secret is None
    s = Settings.model_validate(
        dict(
            billing="off",
            stripe_secret_key="sk_live_" + uuid4().hex,
            stripe_webhook_secret=uuid4().hex,
        )
    )
    assert s.stripe_secret_key is s.stripe_webhook_secret is None


@pytest.mark.parametrize("kind", ["build", "scan"])
def test_return_to_free(db: Session, kind: str) -> None:
    from app.config import BillingPlan

    s = options()
    s.billing_plans["default"] = BillingPlan(places=1)
    org = Account(billing_state={"test": {"plan": "team", "status": "Cancelled"}})
    db.add(org)
    db.flush()
    assert rights.plan_for(s, org) == "default"
    assert not rights.read_only(s, org)
    place(db, org.id)
    extra = place(db, org.id)
    with pytest.raises(RateLimited):
        usage.spend(db, s, org.id, "scan" if kind == "scan" else "build")
    extra.deleted_at = utcnow()
    db.flush()
    usage.spend(db, s, org.id, "scan" if kind == "scan" else "build")


def test_free_boundaries() -> None:
    s = options()
    now = utcnow()
    for value in (
        {"cancel_at": now.timestamp()},
        {"status": "Trial", "trial_end": now.timestamp() - 10800},
    ):
        org = Account(billing_state={"test": dict(value, plan="team")})
        assert rights.plan_for(s, org) == "default"
        assert not rights.read_only(s, org, now)


def test_scan_and_shared_reads(api: TestClient, db: Session) -> None:
    from app.models.scene import SceneScan

    s = enable(api)
    a = team(api, login(api, "owner"))
    b = login(api, "guest")
    org = db.get_one(Account, UUID(a["X-Organization"]))
    p = place(db, org.id)
    scan = SceneScan(scene_id=p.id, stopped_at=utcnow())
    db.add_all(
        [
            scan,
            PlaceShare(account_id=org.id, scene_id=p.id, email="guest@example.com", role="viewer"),
        ]
    )
    rights.save_state(s, org, {"status": "Read only"})
    db.commit()
    assert api.get(V + f"/scenes/{p.id}", headers=b).is_success
    assert api.delete(V + f"/places/{p.id}/scans/{scan.id}", headers=a).is_success


def test_service_completion() -> None:
    from app.api import gate

    c = gate.Caller("service", None, service="live")
    for suffix in ("finish", "fail", "progress", "heartbeat"):
        op = ("POST", V + "/scenes/{scene_id}/draw/jobs/{draw_id}/" + suffix)
        assert not gate._blocked(op, c)
    assert gate._blocked(("POST", V + "/scenes/{scene_id}/draw/claim"), c)
    assert gate._blocked(("DELETE", V + "/scenes/{scene_id}/scans/{scan_id}"), c)


def test_exact_grace() -> None:
    now = utcnow().replace(microsecond=0)
    value = {"status": "Past due", "grace_end": now.timestamp()}
    assert rights.status_at(value, now) == "Read only"


@pytest.mark.parametrize("meter", ["seats", "storage"])
def test_free_capacity(db: Session, meter: str) -> None:
    from app.config import BillingPlan
    from app.models.account import Membership
    from app.models.scan_request import ScanRequest

    s = options()
    s.billing_plans["default"] = BillingPlan(seats=0, storageBytes=0)
    org = Account(billing_state={"test": {"plan": "team", "status": "Cancelled"}})
    p = Person(principal_id=uuid4().hex)
    db.add_all([org, p])
    db.flush()
    if meter == "seats":
        db.add(Membership(account_id=org.id, person_id=p.id, role="owner"))
    else:
        db.add(
            ScanRequest(
                owner_id=org.id,
                name="a",
                email="a@example.com",
                video_received_at=utcnow(),
                video_bytes=1,
                created_at=utcnow() - timedelta(days=100),
            )
        )
    db.flush()
    with pytest.raises(RateLimited):
        usage.spend(db, s, org.id, "build")


def test_higher_home(db: Session) -> None:
    s = options()
    org = Account(plan="team")
    home = Account(principal_id=uuid4().hex)
    db.add_all([org, home])
    db.flush()
    p = Person(principal_id=home.principal_id)
    db.add(p)
    db.flush()
    usage.spend(db, s, home.id, "build", person_id=p.id)
    usage.spend(db, s, org.id, "build", person_id=p.id)
    with pytest.raises(RateLimited):
        usage.spend(db, s, org.id, "build", person_id=p.id)


def test_link_and_support_cleanup(api: TestClient, db: Session) -> None:
    from tests.test_scan_lockdown import bearer

    s = enable(api)
    h = team(api, login(api, "owner"))
    org = db.get_one(Account, UUID(h["X-Organization"]))
    p = place(db, org.id)
    path = V + f"/places/{p.id}"
    link = api.post(path + "/links", headers=h, json={"days": 7}).json()
    visit = bearer(api.post(V + "/shares/open", json={"token": link["token"]}).json()["bearer"])
    support = api.post(path + "/support", headers=h, json={"reason": "test"}).json()
    rights.save_state(s, org, {"status": "Read only"})
    db.commit()
    read = V + f"/scenes/{p.id}"
    assert api.get(read, headers=visit).is_success
    assert api.delete(path + "/shares/" + link["id"], headers=h).is_success
    assert api.get(read, headers=visit).status_code in (401, 404)
    assert api.delete(path + "/support/" + support["id"], headers=h).is_success


def test_service_exceptions() -> None:
    from app.api import gate

    path = V + "/scenes/{scene_id}/agent/runs/{run_id}"
    for service in ("live", "agent-runner"):
        caller = gate.Caller("service", None, service=service)
        for method, suffix in (
            ("POST", "/state"),
            ("POST", "/charges"),
            ("PATCH", "/charges/{charge_id}"),
        ):
            assert gate._blocked((method, path + suffix), caller)
