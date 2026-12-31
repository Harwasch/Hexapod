"""Signed Stripe fixtures and parallel API transactions. No external requests."""

import hmac
import json
import sys
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import Any
from urllib.parse import parse_qs
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.main import create_app
from app.models.account import Account, AuditEvent, Membership, UsageEvent
from app.models.base import utcnow
from app.services import entitlements as rights
from tests.test_billing_limits import PLANS
from tests.test_organizations import V, login, profile, team
from tests.test_organizations import api as api
from tests.test_query_counts import counting
from tests.test_scan_lockdown import bearer

PATH = V + "/billing"
VERSION = "2025-03-31.basil"
OFFER = {"priceId": "price_sample", "name": "Studio", "price": "Configured price", "trialDays": 10}
RETURN = "https://example.com/scene.html"


class Stripe:
    def __init__(self) -> None:
        self.secret = uuid4().hex
        self.customer = "cus_" + uuid4().hex
        self.calls: list[str] = []
        self.attempts: list[str] = []
        self.status = "active"
        self.start = int(time.time())
        self.cancel = False
        self.invoices: list[dict[str, Any]] = []
        self.bad_url = ""
        self.bad_customer = False
        self.immediate = False
        self.fail = False
        self.price = "price_sample"
        self.live = False
        self.checkout_price = "price_sample"

    def respond(self, r: httpx.Request) -> httpx.Response:
        path = r.url.path
        self.calls.append(path)
        assert r.headers["Stripe-Version"] == VERSION
        assert r.url.host == "api.stripe.com"
        if self.fail:
            return httpx.Response(500, json={"message": "private test message"})
        c = "cus_other" if self.bad_customer else self.customer
        data: dict[str, Any] = {"livemode": self.live, "customer": c}
        form = parse_qs(r.content.decode())
        if path == "/v1/customers":
            assert r.headers["Idempotency-Key"]
            data.update(id=c)
        elif path == "/v1/checkout/sessions":
            self.attempts.append(r.headers["Idempotency-Key"])
            assert form["customer"] == [self.customer]
            assert form["mode"] == ["subscription"]
            assert form["automatic_tax[enabled]"] == ["true"]
            assert form["line_items[0][price]"] == [self.checkout_price]
            assert form["customer_update[address]"] == ["auto"]
            assert form["line_items[0][quantity]"] == ["1"]
            assert form["success_url"] == form["cancel_url"] == [RETURN]
            assert form["subscription_data[trial_period_days]"] == ["10"]
            assert r.headers["Idempotency-Key"]
            data.update(
                url=self.bad_url or "https://checkout.stripe.com/c/pay",
                expires_at=self.start + 3600,
                id="cs_test_session",
            )
        elif path == "/v1/checkout/sessions/cs_test_session/expire":
            assert r.method == "POST"
            data.update(status="expired", id="cs_test_session")
        elif path == "/v1/events/evt_unused":
            return httpx.Response(404, json={"error": {"code": "resource_missing"}})
        elif path == "/v1/subscriptions/sub_sample":
            assert r.method == "POST"
            self.cancel = form["cancel_at_period_end"] == ["true"]
            data.update(id="sub_sample", cancel_at_period_end=self.cancel)
        elif path == "/v1/billing_portal/configurations":
            assert r.url.params["is_default"] == "true"
            data = {
                "data": [
                    {
                        "id": "bpc_sample",
                        "livemode": False,
                        "active": True,
                        "features": {
                            "subscription_cancel": {
                                "enabled": True,
                                "mode": "immediately" if self.immediate else "at_period_end",
                            },
                            "subscription_update": {"enabled": False},
                        },
                    }
                ]
            }
        elif path == "/v1/billing_portal/sessions":
            assert form["customer"] == [self.customer] and form["return_url"] == [RETURN]
            assert form["configuration"] == ["bpc_sample"]
            data["url"] = self.bad_url or "https://billing.stripe.com/p/session"
        elif path == "/v1/subscriptions":
            assert r.url.params["customer"] == self.customer and r.url.params["status"] == "all"
            sub = dict(
                data,
                id="sub_sample",
                status=self.status,
                trial_end=self.start + 1000,
                created=self.start,
                items={
                    "data": [{"price": {"id": self.price}, "current_period_end": self.start + 2000}]
                },
                latest_invoice={"created": self.start, "customer": c},
                cancel_at_period_end=self.cancel,
            )
            data = {"data": [sub] if self.status else [], "has_more": False}
        elif path == "/v1/invoices":
            assert r.url.params["customer"] == self.customer
            data = {"data": self.invoices, "has_more": False}
        elif path == "/v1/invoices/in_sample":
            data.update(
                id="in_sample",
                hosted_invoice_url=self.bad_url or "https://invoice.stripe.com/i/sample",
            )
        else:
            raise AssertionError(path)
        return httpx.Response(200, json=data)

    def event(self, **kwargs: Any) -> dict[str, Any]:
        return dict(
            {
                "id": "evt_" + uuid4().hex,
                "livemode": False,
                "type": "customer.subscription.updated",
                "api_version": VERSION,
                "created": self.start,
                "data": {
                    "object": {"customer": self.customer, "status": "canceled", "private": "hidden"}
                },
            },
            **kwargs,
        )

    def send(
        self, client: TestClient, event: dict[str, Any], offset: int = 0, tamper: bool = False
    ) -> int:
        body = json.dumps(event).encode()
        ts = int(time.time()) + offset
        sig = hmac.digest(self.secret.encode(), str(ts).encode() + b"." + body, "sha256").hex()
        return client.post(
            PATH + "/webhook",
            content=body + (b" " if tamper else b""),
            headers={"Stripe-Signature": f"t={ts},v1=old,v1={sig}"},
        ).status_code


@pytest.fixture
def stripe() -> Stripe:
    return Stripe()


@pytest.fixture
def paid(api: TestClient, stripe: Stripe) -> Iterator[TestClient]:
    from app.services.stripe import StripeClient

    s = api.app.state.settings  # type: ignore[attr-defined]
    settings = Settings.model_validate(
        {
            **s.model_dump(),
            "billing": "test",
            "billing_plans": {"team": dict(PLANS["team"], offer=OFFER)},
            "stripe_secret_key": "sk_test_" + uuid4().hex,
            "stripe_webhook_secret": stripe.secret,
            "billing_return_url": RETURN,
        }
    )
    app = create_app(settings)
    app.dependency_overrides.update(api.app.dependency_overrides)  # type: ignore[attr-defined]
    app.state.billing_client = StripeClient(settings, transport=httpx.MockTransport(stripe.respond))
    with TestClient(app) as client:
        yield client


def customer(paid: TestClient, db: Session, stripe: Stripe) -> tuple[dict[str, str], Account]:
    h = team(paid, login(paid, "buyer"))
    org = db.get_one(Account, UUID(h["X-Organization"]))
    org.billing_state = {"test": {"customer": stripe.customer}}
    db.commit()
    return h, org


def test_off(api: TestClient) -> None:
    for path in [PATH, PATH + "/open", PATH + "/webhook"]:
        assert path not in api.app.openapi()["paths"]  # type: ignore[attr-defined]
    assert api.post(PATH + "/webhook", content=b"x" * 300000).status_code == 404


@pytest.mark.parametrize("role", ["owner", "admin", "editor", "viewer"])
def test_roles(paid: TestClient, db: Session, role: str, stripe: Stripe) -> None:
    owner, org = customer(paid, db, stripe)
    h = login(paid, "member")
    person = UUID(profile(paid, h)["id"])
    h["X-Organization"] = str(org.id)

    def requests(headers: dict[str, str]) -> list[int]:
        return [
            paid.get(PATH, headers=headers).status_code,
            paid.post(PATH + "/open", headers=headers, json={"type": "portal"}).status_code,
        ]

    assert requests(h) == [404, 404]
    db.add(Membership(account_id=org.id, person_id=person, role=role))
    db.commit()
    assert requests(h) == ([200, 200] if role in ("owner", "admin") else [403, 403])
    db.execute(
        delete(Membership).where(Membership.person_id == person, Membership.account_id == org.id)
    )
    db.commit()
    assert requests(h) == [404, 404]
    assert requests(bearer(paid.app.state.settings.api_write_token)) == [403, 403]  # type: ignore[attr-defined]
    assert requests({}) == [403, 403]
    assert paid.post(PATH + "/webhook", headers=owner).status_code == 403
    operator = bearer(paid.app.state.settings.api_write_token)  # type: ignore[attr-defined]
    assert paid.post(PATH + "/webhook", headers=operator).status_code == 403


def test_plan(paid: TestClient, db: Session, stripe: Stripe, engine: Engine) -> None:
    h = login(paid, "customer")
    org = db.get_one(Account, UUID(profile(paid, h)["organization"]["id"]))
    db.add_all(UsageEvent(owner_id=org.id, kind="scan") for _ in range(4))
    db.commit()
    s = paid.app.state.settings  # type: ignore[attr-defined]
    s.customer_daily_scans = 5
    result = paid.get(PATH, headers=h)
    assert result.json() == {
        "offers": [{"id": "team", "name": "Studio", "price": OFFER["price"]}],
        "portal": False,
        "status": "Active",
        "usage": {"seats": 1, "storageBytes": 0, "places": 0, "dailyBuilds": 0, "dailyScans": 4},
        "warnings": ["dailyScans"],
        "invoices": [],
    }
    assert "no-store" in result.headers["cache-control"]
    with counting(engine) as queries:
        assert paid.get(PATH, headers=h).json() == result.json()
    assert not any("usage_events" in q or "capture_files" in q for q in queries)
    assert not stripe.calls

    def launch(**kwargs: str) -> httpx.Response:
        return paid.post(PATH + "/open", headers=h, json=kwargs)  # type: ignore[return-value]

    assert launch(type="checkout", id="unknown").status_code == 404
    assert launch(type="portal").status_code == 404
    assert launch(type="invoice", id="in_sample").status_code == 404
    assert launch(type="checkout", id="team", url=RETURN).status_code == 422
    assert not stripe.calls
    assert launch(type="checkout", id="team").json() == {"url": "https://checkout.stripe.com/c/pay"}
    assert stripe.send(paid, stripe.event()) == 204
    assert paid.get(PATH, headers=h).json()["offers"] == []
    assert launch(type="checkout", id="team").status_code == 404
    assert launch(type="portal").json() == {"url": "https://billing.stripe.com/p/session"}
    stripe.immediate = True
    assert launch(type="portal").status_code == 503
    assert {"billing.checkout", "billing.portal"} <= set(
        db.scalars(select(AuditEvent.action).where(AuditEvent.account_id == org.id))
    )


@pytest.mark.parametrize(
    "bad",
    [
        "https://checkout.stripe.com.example.com/",
        "https://a@checkout.stripe.com/",
        "http://checkout.stripe.com/",
        "https://billing.stripe.com/p/",
        "https://checkout.stripe.com:8443/",
        "https://checkout.stripe.com\\@example.com/",
    ],
)
def test_redirect(paid: TestClient, stripe: Stripe, bad: str) -> None:
    h = login(paid, "buyer")
    stripe.bad_url = bad
    assert (
        paid.post(PATH + "/open", headers=h, json={"type": "checkout", "id": "team"}).status_code
        == 503
    )


def test_reject(
    paid: TestClient, db: Session, stripe: Stripe, caplog: pytest.LogCaptureFixture
) -> None:
    h, org = customer(paid, db, stripe)
    event = stripe.event()
    assert paid.post(PATH + "/webhook", content=b"x" * 300000).status_code == 413
    assert paid.post(PATH + "/webhook", json=event).status_code == 400
    for offset in (-301, 310):
        assert stripe.send(paid, event, offset) == 400
    assert stripe.send(paid, event, tamper=True) == 400
    for change in ({"livemode": True}, {"api_version": "old"}, {"id": ""}):
        assert stripe.send(paid, event | change) == 400
    assert stripe.send(paid, stripe.event(data={"object": {"customer": "cus_other"}})) == 204
    assert not stripe.calls
    for name in ("bad_customer", "fail", "live"):
        setattr(stripe, name, True)
        assert stripe.send(paid, event) == 503
        setattr(stripe, name, False)
    db.refresh(org)
    assert org.billing_state == {"test": {"customer": stripe.customer}}
    assert not db.scalar(
        select(AuditEvent.id).filter_by(account_id=org.id, action="billing.webhook")
    )
    stripe.price = "price_unknown"
    assert stripe.send(paid, event) == 204
    db.refresh(org)
    assert org.billing_state["test"]["unmapped"]
    stripe.price = "price_sample"
    assert stripe.send(paid, stripe.event()) == 204
    db.refresh(org)
    assert "unmapped" not in org.billing_state["test"]
    assert (
        "private test message" not in caplog.text
        and stripe.secret not in caplog.text
        and "hidden" not in caplog.text
    )
    assert "hidden" not in paid.get(V + "/activity", headers=h).text


@pytest.mark.parametrize("delivery", ["duplicate", "older", "same_second", "late"])
def test_parallel(paid: TestClient, db: Session, stripe: Stripe, delivery: str) -> None:
    h, org = customer(paid, db, stripe)
    events = [stripe.event(), stripe.event()]
    if delivery == "duplicate":
        events[1] = events[0]
    elif delivery == "older":
        events[1]["created"] -= 100
    elif delivery == "late":
        assert stripe.send(paid, stripe.event()) == 204
        for e in events:
            e["created"] -= 864000
    stripe.status = "trialing"
    barrier = Barrier(2)

    def send(e: dict[str, Any]) -> int:
        barrier.wait()
        return stripe.send(paid, e)

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(send, events)) == [204, 204]
    count = {"duplicate": 1, "late": 3}.get(delivery, 2)
    assert stripe.calls.count("/v1/subscriptions") == count
    assert stripe.send(paid, events[0]) == 204
    assert stripe.calls.count("/v1/subscriptions") == count
    assert (
        db.scalar(
            select(func.count())
            .select_from(AuditEvent)
            .filter_by(account_id=org.id, action="billing.webhook")
        )
        == count
    )
    data = paid.get(PATH, headers=h).json()
    assert data["status"] == "Trial" and data["trialEnds"]
    assert paid.get(V + "/entitlements", headers=h).json()["plan"] == "team"


def test_lifecycle(paid: TestClient, db: Session, stripe: Stripe) -> None:
    from app.services.billing import reconcile

    h, org = customer(paid, db, stripe)
    state = paid.app.state  # type: ignore[attr-defined]
    stripe.cancel = True
    stripe.invoices = [
        dict(
            id="in_sample",
            customer=stripe.customer,
            livemode=False,
            number="Sample",
            hosted_invoice_url="https://invoice.stripe.com/i/example",
        )
    ]
    assert stripe.send(paid, stripe.event()) == 204

    def read() -> dict[str, Any]:
        return dict(paid.get(PATH, headers=h).json())

    assert read()["cancelAt"] and read()["invoices"] == [{"name": "Sample", "id": "in_sample"}]

    def invoice() -> int:
        return paid.post(
            PATH + "/open", headers=h, json=dict(type="invoice", id="in_sample")
        ).status_code

    assert invoice() == 200
    stripe.bad_url = "https://billing.stripe.com/p/abc"
    assert invoice() == 503
    stripe.bad_url = ""
    stripe.bad_customer = True
    assert invoice() == 503
    stripe.bad_customer = False
    stripe.cancel = False
    stripe.status = "past_due"
    stripe.start -= 6 * 86400
    assert stripe.send(paid, stripe.event()) == 204
    assert read()["status"] == "Past due"
    assert paid.patch(V + "/organization", headers=h, json={"name": "New"}).is_success
    db.refresh(org)
    rights.save_state(
        state.settings,
        org,
        {**rights.state(state.settings, org), "grace_end": int(time.time()) - 1},
    )
    db.commit()
    stripe.start -= 86400 * 2
    assert stripe.send(paid, stripe.event()) == 204
    assert read()["status"] == "Read only"
    assert paid.patch(V + "/organization", headers=h, json={"name": "New"}).status_code == 403
    assert invoice() == 200
    stripe.status = "active"
    assert list(reconcile(db, state.settings, state.billing_client)) == [org.id]
    assert read()["status"] == "Read only"
    assert list(reconcile(db, state.settings, state.billing_client, apply=True)) == [org.id]
    assert read()["status"] == "Active"
    assert list(reconcile(db, state.settings, state.billing_client)) == []
    stripe.status = "canceled"
    assert stripe.send(paid, stripe.event()) == 204
    assert read()["status"] == "Cancelled" and read()["offers"]
    db.refresh(org)
    assert org.deleted_at is None
    rights.purchase_order(db, state.settings, org.id, "team", staff=uuid4())
    db.commit()
    assert stripe.send(paid, stripe.event()) == 204
    assert read()["status"] == "Purchase order" and not read()["offers"]


def test_plan_selected(paid: TestClient, db: Session, stripe: Stripe) -> None:
    h, org = customer(paid, db, stripe)
    assert stripe.send(paid, stripe.event()) == 204
    assert profile(paid, h)["organization"]["plan"] == "team"
    assert any(
        item["id"] == str(org.id) and item["plan"] == "team"
        for item in paid.get(V + "/organizations", headers=h).json()
    )


def test_surface(paid: TestClient, api: TestClient, db: Session, stripe: Stripe) -> None:
    from app.models.account import PlaceShare
    from app.services import place_keys
    from tests.test_organization_rules import place
    from tests.test_scan_lockdown import routes

    baseline = {(m, p) for m, p, _ in routes(api)}
    enabled = {(m, p) for m, p, _ in routes(paid)}
    assert len(enabled) == 500
    assert enabled - baseline == {
        ("GET", PATH),
        ("POST", PATH + "/open"),
        ("POST", PATH + "/webhook"),
    }
    h, org = customer(paid, db, stripe)
    p = place(db, org.id)
    db.info["audit"] = {"actor_kind": "system"}
    _, key = place_keys.issue(
        db, owner_id=org.id, scene_id=p.id, label="Viewer", scopes=["place:view"]
    )
    db.add(PlaceShare(account_id=org.id, scene_id=p.id, email="other@example.com", role="editor"))
    db.commit()
    other = login(paid, "other") | {"X-Organization": str(org.id)}
    for credentials in [other, bearer(key)]:
        for method, path in enabled - baseline:
            assert paid.request(
                method, path, headers=credentials, json={"type": "portal"}
            ).status_code in (403, 404)
    settings = paid.app.state.settings  # type: ignore[attr-defined]
    settings.billing_plans = {}
    assert paid.get(PATH, headers=h).json()["offers"] == []
    settings.stripe_secret_key = None
    assert not paid.get(PATH, headers=h).json()["portal"]
    assert paid.post(PATH + "/open", headers=h, json={"type": "portal"}).status_code == 404


def test_boundaries(paid: TestClient, db: Session, stripe: Stripe) -> None:
    from app.services.stripe import ProviderError, destination, verify

    h, org = customer(paid, db, stripe)
    s = paid.app.state.settings  # type: ignore[attr-defined]
    for kind in ("invoice", "checkout", "portal"):
        for bad in (
            "https://example.com/a",
            "https://checkout.stripe.com/\n",
            "https://invoice.stripe.com/\t",
            "https://billing.stripe.com/\\",
        ):
            with pytest.raises(ProviderError):
                destination(kind, bad)
    for settings in (
        s.model_copy(update={"stripe_webhook_secret": None}),
        s.model_copy(update={"billing": "off"}),
    ):
        with pytest.raises(ProviderError):
            verify(settings, b"", "")
    assert stripe.send(paid, stripe.event(type="customer.created")) == 204
    assert stripe.send(paid, stripe.event(data={"object": {"customer": "unbound"}})) == 400
    assert not stripe.calls
    stripe.status = "past_due"
    before = int(time.time())
    assert stripe.send(paid, stripe.event()) == 204
    db.refresh(org)
    deadline = rights.state(s, org)["grace_end"]
    assert before + 7 * 86400 <= deadline <= int(time.time()) + 7 * 86400
    stripe.start += 100
    assert stripe.send(paid, stripe.event()) == 204
    db.refresh(org)
    assert rights.state(s, org)["grace_end"] == deadline
    org.suspended_at = utcnow()
    db.commit()
    assert paid.get(PATH, headers=h).is_success
    stripe.bad_url = "https://example.com"
    assert paid.post(PATH + "/open", headers=h, json={"type": "portal"}).status_code == 503
    stripe.bad_url = ""
    assert paid.post(PATH + "/open", headers=h, json={"type": "portal"}).is_success


def test_adapter_checks(stripe: Stripe) -> None:
    from app.services.stripe import ProviderError, StripeClient

    s = Settings.model_validate(
        {
            "organizations": True,
            "billing": "test",
            "billing_plans": {"team": dict(PLANS["team"], offer=OFFER)},
            "stripe_secret_key": "sk_test_" + uuid4().hex,
            "stripe_webhook_secret": stripe.secret,
            "billing_return_url": RETURN,
        }
    )
    mutations: dict[str, Any] = {}

    def provider(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/customers/" + stripe.customer:
            assert request.method == "DELETE"
            data = {"id": stripe.customer, "deleted": True}
        else:
            data = stripe.respond(request).json()
        if request.url.path == "/v1/invoices":
            return httpx.Response(200, json=data)
        for path, value in mutations.items():
            target: Any = data
            parts = path.split("/")
            if parts[0] not in data:
                continue
            for name in parts[:-1]:
                target = target[int(name) if name.isdigit() else name]
            target[parts[-1]] = value
        return httpx.Response(200, json=data)

    client = StripeClient(s, transport=httpx.MockTransport(provider))
    for path, value in [
        ("data/0/active", False),
        ("data/0/features/subscription_cancel/enabled", False),
        ("data/0/features/subscription_update/enabled", True),
    ]:
        mutations = {path: value}
        with pytest.raises(ProviderError):
            client.portal(stripe.customer)
    for path, change in [
        ("has_more", True),
        ("data/0/items/data", []),
        ("data/0/items/has_more", True),
        ("data/0/latest_invoice/customer", "cus_other"),
    ]:
        stripe.status = "past_due"
        mutations = {path: change}
        with pytest.raises(ProviderError):
            client.snapshot(stripe.customer)
    mutations = {"id": "invalid"}
    with pytest.raises(ProviderError):
        client.customer(uuid4())
    with pytest.raises(ProviderError):
        client.invoice(stripe.customer, "in_sample")
    with pytest.raises(ProviderError):
        client.invoice(stripe.customer, "../other")
    with pytest.raises(ProviderError):
        client.erase(stripe.customer)
    mutations = {"deleted": False}
    with pytest.raises(ProviderError):
        client.erase(stripe.customer)
    mutations = {}
    client.erase(stripe.customer)
    stripe.status = "paused"
    assert client.snapshot(stripe.customer)["status"] == "Cancelled"
    stripe.status = "unpaid"
    assert client.snapshot(stripe.customer)["status"] == "Past due"
    s.billing = "off"
    with pytest.raises(ProviderError):
        client.customer(uuid4())


def test_checkout_race(paid: TestClient, db: Session, stripe: Stripe, engine: Engine) -> None:
    h = login(paid, "a")
    org = db.get_one(Account, UUID(profile(paid, h)["organization"]["id"]))
    barrier = Barrier(2)

    def start(i: int) -> int:
        barrier.wait()
        return paid.post(
            PATH + "/open", headers=h, json={"type": "checkout", "id": "team"}
        ).status_code

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(start, range(2))) == [200, 200]
    assert stripe.calls.count("/v1/customers") == 1
    assert len(set(stripe.attempts)) == 1
    db.refresh(org)
    s = paid.app.state.settings  # type: ignore[attr-defined]
    value = rights.state(s, org)
    value["pending_until"] = 1
    rights.save_state(s, org, value)
    db.commit()
    assert (
        paid.post(PATH + "/open", headers=h, json={"type": "checkout", "id": "team"}).status_code
        == 404
    )
    with counting(engine) as queries:
        assert stripe.send(paid, stripe.event()) == 204
    assert any("FOR UPDATE" in q and "accounts" in q for q in queries)


def test_allowlist_and_replay(paid: TestClient, db: Session, stripe: Stripe) -> None:
    from app.services.billing import reconcile

    h, org = customer(paid, db, stripe)
    state = paid.app.state  # type: ignore[attr-defined]
    event = stripe.event()
    assert stripe.send(paid, event) == 204
    assert (
        paid.post(PATH + "/open", headers=h, json={"type": "portal", "id": "cus_other"}).status_code
        == 404
    )
    assert (
        paid.post(
            PATH + "/open", headers=h, json={"type": "invoice", "id": "in_sample"}
        ).status_code
        == 404
    )
    assert not any(path.startswith("/v1/invoices/") for path in stripe.calls)
    stripe.status = "trialing"
    for unknown in ("evt_unused", ""):
        assert (
            list(reconcile(db, state.settings, state.billing_client, apply=True, event=unknown))
            == []
        )
    assert list(
        reconcile(db, state.settings, state.billing_client, apply=True, event=event["id"])
    ) == [org.id]
    assert db.scalar(
        select(AuditEvent.id).filter_by(account_id=org.id, action="billing.reconciled")
    )
    assert not list(
        reconcile(db, state.settings.model_copy(update={"billing": "off"}), state.billing_client)
    )
    assert paid.get(PATH, headers=h).json()["status"] == "Trial"


def test_provider_refusals(stripe: Stripe) -> None:
    from unittest.mock import Mock

    from app.services.billing import refreshed
    from app.services.stripe import ProviderError, StripeClient

    s = Settings.model_validate(
        {
            "organizations": True,
            "billing": "test",
            "billing_plans": {"team": dict(PLANS["team"], offer=OFFER)},
            "stripe_secret_key": "sk_test_" + uuid4().hex,
            "stripe_webhook_secret": stripe.secret,
            "billing_return_url": RETURN,
        }
    )
    client = Mock()
    client.snapshot.return_value = {"customer": "cus_other"}
    with pytest.raises(ProviderError):
        refreshed(client, {"customer": stripe.customer})
    for response in (
        httpx.Response(200, json=[]),
        httpx.Response(302, headers={"location": "https://example.com"}),
        httpx.Response(500, json={"id": "cus_example", "livemode": False}),
    ):

        def reply(r: httpx.Request, response: httpx.Response = response) -> httpx.Response:
            assert r.url.host == "api.stripe.com"
            return response

        with pytest.raises(ProviderError):
            StripeClient(s, transport=httpx.MockTransport(reply)).customer(uuid4())

    def many(r: httpx.Request) -> httpx.Response:
        data = stripe.respond(r).json()
        data["data"] *= 2
        return httpx.Response(200, json=data)

    with pytest.raises(ProviderError):
        StripeClient(s, transport=httpx.MockTransport(many)).snapshot(stripe.customer)

    def removed(r: httpx.Request) -> httpx.Response:
        assert r.url.path == "/v1/customers/" + stripe.customer
        assert r.method == "DELETE"
        return httpx.Response(404, json={"error": {"code": "resource_missing"}})

    adapter = StripeClient(s, transport=httpx.MockTransport(removed))
    adapter.erase(stripe.customer)
    with pytest.raises(ProviderError):
        adapter.erase("../untrusted")


def test_usage_scope(paid: TestClient, db: Session, stripe: Stripe, engine: Engine) -> None:
    from datetime import timedelta

    from app.models import Capture, CaptureFile
    from app.models.enums import CaptureKind, UploadStatus
    from app.models.scene import Scene
    from app.services.billing import reconcile

    h, org = customer(paid, db, stripe)
    person = UUID(profile(paid, login(paid, "guest"))["id"])
    db.add(Membership(account_id=org.id, person_id=person, role="viewer"))
    other = Account()
    db.add(other)
    db.flush()
    for owner, n in [(org.id, 79), (other.id, 200)]:
        cap = Capture(
            id=uuid4(), owner_id=owner, slug=uuid4().hex, kind=CaptureKind.VIDEO, name="sample"
        )
        db.add_all(
            [
                cap,
                CaptureFile(
                    capture_id=cap.id,
                    filename="original",
                    storage_key=uuid4().hex,
                    bytes=n,
                    status=UploadStatus.COMPLETE,
                ),
                Scene(owner_id=owner, name="live"),
                Scene(owner_id=owner, name="gone", deleted_at=utcnow()),
                UsageEvent(owner_id=owner, kind="scan"),
                UsageEvent(owner_id=owner, kind="build"),
                UsageEvent(owner_id=owner, kind="build", at=utcnow() - timedelta(days=2)),
            ]
        )
    db.commit()
    state = paid.app.state  # type: ignore[attr-defined]
    with counting(engine) as queries:
        assert not list(
            reconcile(
                db, state.settings.model_copy(update={"billing": "off"}), state.billing_client
            )
        )
    assert not queries
    with counting(engine) as queries:
        assert list(reconcile(db, state.settings, state.billing_client, apply=True)) == [org.id]
    assert any("FOR UPDATE" in q for q in queries)
    state.settings.billing_plans["team"].storage_bytes = 100
    result = paid.get(PATH, headers=h).json()
    assert result["usage"] == dict(storageBytes=79, seats=2, places=1, dailyScans=1, dailyBuilds=1)
    assert result["warnings"] == ["dailyBuilds", "seats"]
    db.refresh(org)
    org.billing_state = {**org.billing_state, "usage": {"until": 0}}
    db.add(UsageEvent(owner_id=org.id, kind="scan"))
    db.commit()
    assert paid.get(PATH, headers=h).json()["usage"]["dailyScans"] == 2


def test_cli(
    monkeypatch: pytest.MonkeyPatch,
    paid: TestClient,
    stripe: Stripe,
    db: Session,
    capsys: pytest.CaptureFixture[str],
    engine: Engine,
) -> None:
    from sqlalchemy.orm import sessionmaker

    from app.scripts import reconcile_billing as cli

    _, org = customer(paid, db, stripe)
    state = paid.app.state  # type: ignore[attr-defined]
    monkeypatch.setattr(cli, "get_settings", lambda: state.settings)
    monkeypatch.setattr(cli, "get_session_factory", lambda: sessionmaker(engine))
    monkeypatch.setattr(cli, "StripeClient", lambda settings: state.billing_client)
    monkeypatch.setattr(sys, "argv", ["reconcile"])
    assert cli.main() == 1
    assert capsys.readouterr().out.strip() == "Difference " + str(org.id)
    monkeypatch.setattr(sys, "argv", ["reconcile", "--apply"])
    assert cli.main() == 0
    assert capsys.readouterr().out.strip() == "Updated " + str(org.id)
    stripe.fail = True
    assert cli.main() == 2
    assert "private test message" not in capsys.readouterr().err
    state.settings.billing = "off"
    with pytest.raises(SystemExit):
        cli.main()


def test_action_policy(paid: TestClient, db: Session, stripe: Stripe) -> None:
    from app.config import BillingPlan
    from app.services import billing
    from app.services.stripe import ProviderError, verify

    h, org = customer(paid, db, stripe)
    s = paid.app.state.settings  # type: ignore[attr-defined]
    s.billing_plans["another"] = BillingPlan.model_validate(
        {"offer": dict(OFFER, priceId="price_next")}
    )
    pending = {
        "customer": stripe.customer,
        "pending_until": int(time.time()) + 100,
        "pending_plan": "team",
        "attempt": uuid4().hex,
    }
    rights.save_state(s, org, pending)
    db.commit()
    assert [item["id"] for item in paid.get(PATH, headers=h).json()["offers"]] == [
        "team",
        "another",
    ]
    assert (
        paid.post(PATH + "/open", headers=h, json={"type": "checkout", "id": "another"}).status_code
        == 404
    )
    stripe.status = ""
    assert stripe.send(paid, stripe.event(type="invoice.created")) == 204
    db.refresh(org)
    assert all(rights.state(s, org).get(k) == v for k, v in pending.items())
    stripe.invoices = [
        dict(
            id="in_other",
            customer="cus_other",
            livemode=False,
            hosted_invoice_url="https://invoice.stripe.com/other",
        )
    ]
    assert stripe.send(paid, stripe.event()) == 503
    s.stripe_secret_key = None
    assert not billing.offers(s, {})
    s.stripe_webhook_secret = None
    assert stripe.send(paid, stripe.event()) == 503
    with pytest.raises(ProviderError):
        verify(s, b"", "")


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_recheck(
    paid: TestClient, db: Session, stripe: Stripe, monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    from app.api import gate

    h, org = customer(paid, db, stripe)
    identify = gate.identify

    def change(*args: Any) -> gate.Caller:
        caller = identify(*args)
        row = db.get_one(Membership, (org.id, caller.person_id))
        row.role = "editor"
        db.commit()
        return caller

    monkeypatch.setattr(gate, "identify", change)
    path = PATH if method == "GET" else PATH + "/open"
    assert paid.request(method, path, headers=h, json={"type": "portal"}).status_code == 404
    assert not stripe.calls


def test_signature_fields(paid: TestClient, stripe: Stripe) -> None:
    from app.services.stripe import verify

    s = paid.app.state.settings  # type: ignore[attr-defined]
    body = json.dumps(stripe.event()).encode()
    ts = str(int(time.time()))
    digest = hmac.digest(stripe.secret.encode(), ts.encode() + b"." + body, "sha256").hex()
    for header in (f"t={ts},v0={digest}", f"t={ts},t={ts},v1={digest}"):
        with pytest.raises(ValueError):
            verify(s, body, header)
    from app.main import PUBLIC_RATE_LIMITS

    assert PUBLIC_RATE_LIMITS[PATH + "/webhook"] == "billing_webhooks"


def test_billing_route_matrix(paid: TestClient, db: Session, stripe: Stripe) -> None:
    """A place share never grants access to its organization's plan."""
    from app.models.account import PlaceShare
    from tests.test_organization_rules import place
    from tests.test_scan_lockdown import routes

    owner, org = customer(paid, db, stripe)
    headers = login(paid, "member")
    person = UUID(profile(paid, headers)["id"])
    member = Membership(account_id=org.id, person_id=person, role="viewer")
    db.add(member)
    home = place(db, org.id)
    targets = [org.id]
    for grant in (None, "viewer", "editor"):
        other = Account()
        db.add(other)
        db.flush()
        p = place(db, other.id)
        targets.append(other.id)
        if grant:
            db.add(
                PlaceShare(
                    account_id=other.id, scene_id=p.id, email="member@example.com", role=grant
                )
            )
    db.commit()
    link = paid.post(V + f"/places/{home.id}/links", headers=owner, json={"days": 7}).json()
    token = paid.post(V + "/shares/open", json={"token": link["token"]}).json()["bearer"]
    operations = [(m, p) for m, p, _ in routes(paid) if p.startswith(PATH)]
    walked = 0
    for role in ("viewer", "editor", "admin", "owner", "link"):
        if role != "link":
            member.role = role
            db.commit()
        for target in targets:
            h = (bearer(token) if role == "link" else headers) | {"X-Organization": str(target)}
            for method, path in operations:
                walked += 1
                response = paid.request(method, path, headers=h, json={"type": "portal"})
                allowed = (
                    role in ("owner", "admin") and target == org.id and path != PATH + "/webhook"
                )
                assert response.status_code in ((200,) if allowed else (403, 404)), (
                    role,
                    target,
                    path,
                )
    assert walked == 3 * 5 * 4
