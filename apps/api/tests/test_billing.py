"""Signed Stripe fixtures and parallel API transactions. No external requests."""

import hmac
import json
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
            assert form["customer"] == [self.customer]
            assert form["mode"] == ["subscription"]
            assert form["automatic_tax[enabled]"] == ["true"]
            assert form["line_items[0][price]"] == ["price_sample"]
            assert form["line_items[0][quantity]"] == ["1"]
            assert form["success_url"] == form["cancel_url"] == [RETURN]
            assert form["subscription_data[trial_period_days]"] == ["10"]
            assert r.headers["Idempotency-Key"]
            data.update(
                url=self.bad_url or "https://checkout.stripe.com/c/pay",
                expires_at=self.start + 3600,
            )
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
    stripe.price = "price_unknown"
    assert stripe.send(paid, event) == 503
    db.refresh(org)
    assert org.billing_state == {"test": {"customer": stripe.customer}}
    assert not db.scalar(
        select(AuditEvent.id).filter_by(account_id=org.id, action="billing.webhook")
    )
    stripe.price = "price_sample"
    assert stripe.send(paid, event) == 204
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
    stripe.bad_customer = True
    assert invoice() == 503
    stripe.bad_customer = False
    stripe.cancel = False
    stripe.status = "past_due"
    stripe.start -= 6 * 86400
    assert stripe.send(paid, stripe.event()) == 204
    assert read()["status"] == "Past due"
    assert paid.patch(V + "/organization", headers=h, json={"name": "New"}).is_success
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
