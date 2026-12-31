"""Subscription transitions, account isolation and read-only access."""

import time
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.models.account import Account
from app.services import billing
from app.services import entitlements as rights
from app.services import stripe as st
from tests.test_billing import OFFER, PATH, Stripe, customer
from tests.test_billing import paid as paid
from tests.test_billing import stripe as stripe
from tests.test_billing_limits import options
from tests.test_organizations import api as api


def test_reconcile_isolated(db: Session) -> None:
    s = options()
    orgs = [
        Account(kind="team", billing_state={"test": {"customer": f"cus_{i}"}}) for i in range(3)
    ]
    db.add_all(orgs)
    db.commit()
    seen: list[str] = []

    class C(st.StripeClient):
        def snapshot(self, customer: str) -> st.Data:
            c = customer
            seen.append(c)
            if len(seen) == 1:
                raise st.ProviderError
            return {"customer": c, "invoices": [], "status": "Cancelled", "subscribed": True}

    with pytest.raises(st.ProviderError):
        list(billing.reconcile(db, s, C(s), apply=True))
    assert len(seen) == 3, seen


def test_unmapped_price_past_due(paid: TestClient, db: Session, stripe: Stripe) -> None:
    h, org = customer(paid, db, stripe)
    stripe.status = "active"
    assert stripe.send(paid, stripe.event()) == 204
    stripe.price = "price_other"
    stripe.status = "past_due"
    stripe.start -= 30 * 86400
    code = stripe.send(paid, stripe.event())
    db.refresh(org)
    assert code == 204 and paid.get(PATH, headers=h).json()["status"] == "Past due"
    assert org.billing_state["test"]["plan"] == "team" and org.billing_state["test"]["unmapped"]


def test_late_failure_grace(paid: TestClient, db: Session, stripe: Stripe) -> None:
    "ACH/late failure or send_invoice: invoice created 8 days ago, failed now"
    h, _org = customer(paid, db, stripe)
    stripe.status = "active"
    assert stripe.send(paid, stripe.event()) == 204
    stripe.start = int(time.time()) - 8 * 86400
    stripe.status = "past_due"
    assert stripe.send(paid, stripe.event()) == 204
    assert paid.get(PATH, headers=h).json()["status"] == "Past due"


def test_po_hides_paid_subscription(paid: TestClient, db: Session, stripe: Stripe) -> None:
    _h, org = customer(paid, db, stripe)
    s = paid.app.state.settings  # type: ignore[attr-defined]
    org.billing_state = {
        "test": {
            "customer": stripe.customer,
            "pending_until": int(time.time()) - 1,
            "attempt": "x",
            "pending_plan": "team",
        }
    }
    db.commit()
    stripe.status = "active"  # paid at the end of its checkout, delivery delayed
    from app.services.errors import ConflictError

    with pytest.raises(ConflictError):
        rights.purchase_order(
            db,
            s,
            org.id,
            "team",
            staff=uuid4(),
            client=paid.app.state.billing_client,  # type: ignore[attr-defined]
        )
    db.rollback()
    assert "/v1/subscriptions" in stripe.calls
    assert stripe.send(paid, stripe.event()) == 204
    db.refresh(org)
    assert org.billing_state["test"].get("subscription"), org.billing_state


def test_po_end_after_cancel(paid: TestClient, db: Session, stripe: Stripe) -> None:
    h, org = customer(paid, db, stripe)
    s = paid.app.state.settings  # type: ignore[attr-defined]
    stripe.status = "canceled"
    assert stripe.send(paid, stripe.event()) == 204
    rights.purchase_order(db, s, org.id, "team", staff=uuid4())
    rights.purchase_order(db, s, org.id, None, staff=uuid4())
    db.commit()
    a = paid.get(PATH, headers=h).json()["status"]
    assert a == "Cancelled"
    stripe.send(paid, stripe.event())
    assert a == paid.get(PATH, headers=h).json()["status"], a


def test_choose_other_plan(paid: TestClient, db: Session, stripe: Stripe) -> None:
    s = paid.app.state.settings  # type: ignore[attr-defined]
    s.billing_plans["b"] = type(s.billing_plans["team"]).model_validate(
        {"offer": dict(OFFER, priceId="price_b")}
    )
    h, org = customer(paid, db, stripe)
    assert paid.post(PATH + "/open", headers=h, json={"type": "checkout", "id": "team"}).is_success
    r = paid.get(PATH, headers=h).json()
    assert {o["id"] for o in r["offers"]} == {"team", "b"}
    stripe.checkout_price = "price_b"
    assert paid.post(PATH + "/open", headers=h, json={"type": "checkout", "id": "b"}).is_success
    assert stripe.calls[-2:] == [
        "/v1/checkout/sessions/cs_test_session/expire",
        "/v1/checkout/sessions",
    ]
    assert len(set(stripe.attempts)) == 2
    db.refresh(org)
    assert org.billing_state["test"]["pending_plan"] == "b"


def test_provider_calls_hold_lock(
    paid: TestClient, db: Session, stripe: Stripe, engine: Engine
) -> None:
    "How long is the organization row locked during a delivery?"
    from sqlalchemy import text

    h, org = customer(paid, db, stripe)
    db.commit()
    held: list[str] = []
    orig = stripe.respond

    def slow(r: httpx.Request) -> httpx.Response:
        with engine.connect() as c:
            try:
                c.execute(
                    text("select 1 from accounts where id=:i for update nowait"), {"i": org.id}
                )
            except Exception:
                held.append(r.url.path)
        return orig(r)

    paid.app.state.billing_client.transport = httpx.MockTransport(slow)  # type: ignore[attr-defined]
    assert stripe.send(paid, stripe.event()) == 204
    assert not held, held
    assert paid.post(PATH + "/open", headers=h, json={"type": "portal"}).is_success
    list(billing.reconcile(db, paid.app.state.settings, paid.app.state.billing_client))  # type: ignore[attr-defined]
    assert not held


def test_lapse_boundaries(monkeypatch: pytest.MonkeyPatch, stripe: Stripe) -> None:
    from datetime import timedelta

    from app.models.base import utcnow

    now = utcnow()

    class Client(st.StripeClient):
        sub = "sub_one"
        status = "Past due"

        def snapshot(self, customer: str) -> st.Data:
            return dict(
                customer=customer,
                status=self.status,
                subscription=self.sub,
                invoices=[],
                plan="team",
                subscribed=True,
            )

    c = Client(options())
    monkeypatch.setattr(billing, "utcnow", lambda: now)
    value = billing.refreshed(c, {"customer": stripe.customer})
    end = int(now.timestamp()) + 7 * 86400
    assert value["grace_end"] == end
    now += timedelta(days=8)
    assert billing.refreshed(c, value)["grace_end"] == end
    c.sub = "sub_two"
    value = billing.refreshed(c, value)
    assert value["grace_end"] == end + 8 * 86400
    c.status = "Active"
    value = billing.refreshed(c, value)
    assert "grace_end" not in value
    now += timedelta(days=1)
    c.status = "Past due"
    assert billing.refreshed(c, value)["grace_end"] == end + 9 * 86400


def test_trial_once(paid: TestClient, db: Session, stripe: Stripe) -> None:
    from urllib.parse import parse_qs

    h, org = customer(paid, db, stripe)
    for status in ("trialing", "canceled", ""):
        stripe.status = status
        assert stripe.send(paid, stripe.event()) == 204
    db.refresh(org)
    assert org.billing_state["test"]["subscribed"]

    def check(request: httpx.Request) -> httpx.Response:
        assert "subscription_data[trial_period_days]" not in parse_qs(request.content.decode())
        return httpx.Response(
            200,
            json=dict(
                livemode=False,
                customer=stripe.customer,
                id="cs_test_again",
                url="https://checkout.stripe.com/c/new",
                expires_at=stripe.start + 3600,
            ),
        )

    paid.app.state.billing_client.transport = httpx.MockTransport(check)  # type: ignore[attr-defined]
    assert paid.post(PATH + "/open", headers=h, json={"type": "checkout", "id": "team"}).is_success


def test_transport_policy(
    monkeypatch: pytest.MonkeyPatch, paid: TestClient, stripe: Stripe
) -> None:
    original = httpx.Client

    def client(**kwargs: object) -> httpx.Client:
        assert kwargs.get("trust_env") is False
        return original(**kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", client)
    adapter = paid.app.state.billing_client  # type: ignore[attr-defined]
    adapter.transport = httpx.MockTransport(
        lambda _: httpx.Response(404, json={"error": {"code": "wrong"}})
    )
    with pytest.raises(st.ProviderError):
        adapter.erase(stripe.customer)

    def check(r: httpx.Request) -> httpx.Response:
        if r.url.path == "/v1/subscriptions":
            assert r.url.params["expand[]"] == "data.latest_invoice"
        return stripe.respond(r)

    adapter.transport = httpx.MockTransport(check)
    adapter.snapshot(stripe.customer)


def test_unprocessed_event(paid: TestClient, db: Session, stripe: Stripe) -> None:
    _, org = customer(paid, db, stripe)
    state = paid.app.state  # type: ignore[attr-defined]
    event = stripe.event()

    def provider(r: httpx.Request) -> httpx.Response:
        if r.url.path == "/v1/events/" + event["id"]:
            return httpx.Response(200, json=event)
        return stripe.respond(r)

    state.billing_client.transport = httpx.MockTransport(provider)
    assert list(
        billing.reconcile(db, state.settings, state.billing_client, apply=True, event=event["id"])
    ) == [org.id]
    before = len(stripe.calls)
    assert stripe.send(paid, event) == 204
    assert len(stripe.calls) == before


def test_expiration_recovery(paid: TestClient, stripe: Stripe) -> None:
    client = paid.app.state.billing_client  # type: ignore[attr-defined]
    session = "cs_test_old"
    for status, key in [
        ("expired", session),
        ("open", session),
        ("complete", session),
        ("expired", "cs_test_other"),
    ]:

        def provider(r: httpx.Request, key: str = key, status: str = status) -> httpx.Response:
            if r.method == "POST":
                return httpx.Response(400)
            assert r.url.path == "/v1/checkout/sessions/" + session
            return httpx.Response(
                200, json=dict(livemode=False, id=key, customer=stripe.customer, status=status)
            )

        client.transport = httpx.MockTransport(provider)
        if key == session and status == "expired":
            client.expire(stripe.customer, session)
        else:
            with pytest.raises(st.ProviderError):
                client.expire(stripe.customer, session)
    with pytest.raises(st.ProviderError):
        client.expire(stripe.customer, "invalid")


def test_authority_after_provider(paid: TestClient, stripe: Stripe, db: Session) -> None:
    from sqlalchemy import update

    from app.models.account import Membership

    h, org = customer(paid, db, stripe)

    def provider(r: httpx.Request) -> httpx.Response:
        if r.url.path.endswith("/sessions"):
            db.execute(
                update(Membership).where(Membership.account_id == org.id).values(role="editor")
            )
            db.commit()
        return stripe.respond(r)

    paid.app.state.billing_client.transport = httpx.MockTransport(provider)  # type: ignore[attr-defined]
    assert paid.post(PATH + "/open", headers=h, json={"type": "portal"}).status_code == 404


def test_changed_binding(paid: TestClient, stripe: Stripe, db: Session) -> None:
    h, org = customer(paid, db, stripe)

    def provider(r: httpx.Request) -> httpx.Response:
        if r.url.path in ("/v1/subscriptions", "/v1/billing_portal/sessions"):
            org.billing_state = {"test": {"customer": "cus_updated"}}
            db.commit()
        return stripe.respond(r)

    paid.app.state.billing_client.transport = httpx.MockTransport(provider)  # type: ignore[attr-defined]
    assert paid.post(PATH + "/open", headers=h, json={"type": "portal"}).status_code == 503
    org.billing_state = {"test": {"customer": stripe.customer}}
    db.commit()
    assert stripe.send(paid, stripe.event()) == 503
    db.refresh(org)
    assert org.billing_state["test"] == {"customer": "cus_updated"}


def test_purchase_order_preflight(db: Session) -> None:
    from unittest.mock import Mock

    from app.models.base import utcnow
    from app.services.errors import ConflictError

    s = options()
    org = Account()
    db.add(org)
    db.flush()
    client = Mock()
    client.snapshot.return_value = {}
    for deleted in (True, False):
        org.deleted_at = utcnow() if deleted else None
        rights.save_state(
            s, org, {"pending_until": 1 if deleted else time.time() + 100, "customer": "cus_sample"}
        )
        db.commit()
        with pytest.raises(ConflictError):
            rights.purchase_order(db, s, org.id, "team", staff=uuid4(), client=client)
        client.snapshot.assert_not_called()
        db.rollback()
    rights.save_state(s, org, {"pending_until": 1, "customer": "cus_sample"})
    db.commit()

    def change(customer: str) -> dict[str, str]:
        with Session(db.get_bind()) as other:
            row = other.get_one(Account, org.id, with_for_update={"nowait": True})
            rights.save_state(s, row, {"subscription": "sub_current"})
            other.commit()
        return {}

    client.snapshot.side_effect = change
    with pytest.raises(ConflictError):
        rights.purchase_order(db, s, org.id, "team", staff=uuid4(), client=client)
    client.snapshot.assert_called_once_with("cus_sample")


def test_provider_identifiers(paid: TestClient, stripe: Stripe) -> None:
    client = paid.app.state.billing_client  # type: ignore[attr-defined]
    customer = stripe.customer
    assert client.event_customer("wrong") is None
    with pytest.raises(st.ProviderError):
        client.renewal(customer, "invalid", True)
    assert not stripe.calls
    event = stripe.event()
    client.transport = httpx.MockTransport(lambda r: httpx.Response(200, json=event))
    with pytest.raises(st.ProviderError):
        client.event_customer("evt_other")
    for changes in (
        {"id": "sub_other"},
        {"cancel_at_period_end": False},
        {"customer": "cus_other"},
        {"livemode": True},
    ):
        payload = dict(
            customer=customer, id="sub_example", cancel_at_period_end=True, livemode=False
        )
        payload.update(changes)

        def respond(r: httpx.Request, data: dict[str, object] = payload) -> httpx.Response:
            return httpx.Response(200, json=data)

        client.transport = httpx.MockTransport(respond)
        with pytest.raises(st.ProviderError):
            client.renewal(customer, "sub_example", True)
    client.transport = httpx.MockTransport(
        lambda r: httpx.Response(
            200,
            json={
                "id": "invalid",
                "customer": customer,
                "livemode": False,
                "url": "https://checkout.stripe.com/c/test",
                "expires_at": stripe.start + 100,
            },
        )
    )
    with pytest.raises(st.ProviderError):
        client.checkout(customer, client.settings.billing_plans["team"].offer, "attempt", False)


def test_provider_order(paid: TestClient, db: Session, stripe: Stripe, engine: Engine) -> None:
    from sqlalchemy import text

    h, org = customer(paid, db, stripe)
    state = paid.app.state  # type: ignore[attr-defined]
    hits = []

    def check(r: httpx.Request) -> httpx.Response:
        with engine.connect() as other:
            assert not other.scalar(
                text("SELECT pg_try_advisory_xact_lock(hashtextextended(:id,5))"),
                {"id": "billing/" + str(org.id)},
            )
        hits.append(r.url.path)
        return stripe.respond(r)

    state.billing_client.transport = httpx.MockTransport(check)
    assert paid.post(PATH + "/open", headers=h, json={"type": "portal"}).is_success
    assert stripe.send(paid, stripe.event()) == 204
    list(billing.reconcile(db, state.settings, state.billing_client))
    assert hits.count("/v1/subscriptions") == 2


def test_signed_bytes(paid: TestClient, stripe: Stripe, monkeypatch: pytest.MonkeyPatch) -> None:
    import hmac
    import json
    import logging
    from unittest.mock import Mock

    s = paid.app.state.settings  # type: ignore[attr-defined]
    event = stripe.event()
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
    raw = json.dumps(event, indent=2).encode()
    ts = str(int(time.time()))
    digest = hmac.digest(stripe.secret.encode(), ts.encode() + b"." + raw, "sha256").hex()
    header = f"t={ts},v1=prior,v1={digest}"
    compare = Mock(wraps=hmac.compare_digest)
    monkeypatch.setattr(hmac, "compare_digest", compare)
    assert st.verify(s, raw, header) == (event["id"], stripe.customer)
    assert compare.call_count == 2
    with pytest.raises(ValueError):
        st.verify(s, raw + b" ", header)
    live = s.model_copy(update={"billing": "live"})
    assert billing.receipt_id(live, event["id"]) != billing.receipt_id(s, event["id"])
    with pytest.raises(ValueError):
        st.verify(live, raw, header)


def test_ignore_metadata(paid: TestClient, stripe: Stripe, db: Session) -> None:
    _, org = customer(paid, db, stripe)
    event = stripe.event()
    event["data"]["object"].update(
        customer="cus_unbound", metadata={"customer": stripe.customer, "account": str(org.id)}
    )
    assert stripe.send(paid, event) == 204
    assert not stripe.calls
    db.refresh(org)
    assert org.billing_state == {"test": {"customer": stripe.customer}}
