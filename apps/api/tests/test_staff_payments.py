from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import parse_qs
from uuid import UUID, uuid4

import httpx
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.orm import Session

from app.models.account import Account
from app.services.stripe import StripeClient
from tests.test_staff import WHY, S, events, person
from tests.test_staff import api as api
from tests.test_team_exit import state


def test_staff_payments(api: TestClient, db: Session) -> None:
    h, actor, _ = person(api, db, "admin")
    support, _, _ = person(api, db, "support")
    _, _, org = person(api, db)
    second = Account(kind="team")
    db.add(second)
    db.flush()
    other = second.id
    s = state(api).settings
    s.billing = "test"
    s.stripe_secret_key = SecretStr("sk_test_" + uuid4().hex)
    for key, c in [(org, "cus_one"), (other, "cus_two")]:
        db.get_one(Account, key).billing_state = {"generated_bytes": 123, "test": {"customer": c}}
    db.commit()
    why = {**WHY, "organizationId": str(org)}
    effects = []
    foreign = False
    fail = False

    def provider(request: httpx.Request) -> httpx.Response:
        customer = request.url.params.get("customer", "cus_one")
        data = dict(livemode=False, customer="cus_two" if foreign else customer)
        if request.url.path == "/v1/credit_notes":
            body = parse_qs(request.content.decode())
            action = "refund" if "refund_amount" in body else "credit"
            with Session(db.get_bind()) as check:
                assert any(
                    e.action == "staff." + action and e.detail == WHY for e in events(check, actor)
                )
            assert body["invoice"] == ["in_one"] and body[action + "_amount"] == body["amount"]
            effects.append((action, request.headers["Idempotency-Key"]))
            if fail:
                return httpx.Response(503)
            return httpx.Response(
                200,
                json=dict(
                    data,
                    invoice="in_one",
                    amount=int(body["amount"][0]),
                    currency="usd",
                    status="issued",
                ),
            )
        invoice = dict(
            data,
            id="in_" + customer[4:],
            number="One",
            status="paid",
            amount_paid=1250,
            post_payment_credit_notes_amount=50,
            currency="usd",
        )
        if request.url.path == "/v1/invoices":
            return httpx.Response(
                200,
                json={
                    "data": [invoice, dict(invoice, id="in_unpaid", status="open")],
                    "has_more": False,
                },
            )
        assert request.url.path == "/v1/invoices/in_one"
        return httpx.Response(200, json=invoice)

    client = StripeClient(s, transport=httpx.MockTransport(provider))
    state(api).billing_client = client

    def read(headers: dict[str, str]) -> dict[str, Any]:
        return dict(api.post(S + "customer", headers=headers, json=why).json())

    assert not read(support).get("payments")
    result = read(h)
    assert result["generatedBytes"] == 123
    (payment,) = result["payments"]
    assert (
        payment["currency"] == "USD" and payment["available"] == 1200 and payment["decimals"] == 2
    )
    ref = payment["reference"]
    assert UUID(ref)

    def adjust(action: str, amount: int, key: UUID = org) -> int:
        return api.post(
            S + action,
            headers=h,
            json={**why, "organizationId": str(key), "amount": amount, "reference": ref},
        ).status_code

    assert adjust("credit", 1, other) == 409
    assert adjust("refund", 1201) == 409
    foreign = True
    assert not read(h)["payments"]
    assert adjust("credit", 1) == 409
    foreign = False
    assert effects == []
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(lambda _: adjust("refund", 1000), range(2))) == [200, 409]
    assert len(effects) == 1
    assert adjust("credit", 201) == 409
    fail = True
    assert adjust("credit", 200) == 200
    fail = False
    from app.services.adjustments import retry

    retry(db, s, client)
    retry(db, s, client)
    assert [row[0] for row in effects] == ["refund", "credit", "credit"]
    assert effects[-1] == effects[-2]


def test_retry_requires_original_authority(api: TestClient, db: Session) -> None:
    from unittest.mock import Mock

    from app.models.base import utcnow
    from app.services.adjustments import retry

    _, _, key = person(api, db)
    settings = state(api).settings
    settings.billing = "test"
    provider = Mock()
    now = utcnow().timestamp()
    job = dict(mode="test", customer="cus_a", at=now, action="refund", reference=str(uuid4()))

    def stage(**changes: object) -> None:
        db.get_one(Account, key).billing_state = {
            "test": {"customer": "cus_a"},
            "live": {"customer": "cus_a"},
            "adjustment": {**job, **changes},
        }
        db.commit()

    stage()
    settings.staff_login = False
    retry(db, settings, provider, key)
    settings.staff_login = True
    settings.billing = "live"
    retry(db, settings, provider, key)
    settings.billing = "test"
    stage(customer="cus_b")
    retry(db, settings, provider, key)
    stage(at=now - 23 * 3600)
    retry(db, settings, provider, key)
    provider.credit_note.assert_not_called()
    stage()
    retry(db, settings, provider, key)
    provider.credit_note.assert_called_once_with(job)


def test_lookup_before_late_delivery(api: TestClient, db: Session) -> None:
    from app.models.base import utcnow
    from app.services.adjustments import retry

    staff, _, _ = person(api, db, "admin")
    _, _, key = person(api, db)
    org = db.get_one(Account, key)
    settings = state(api).settings
    settings.billing = "test"
    settings.stripe_secret_key = SecretStr("sk_test_" + uuid4().hex)
    request_id = uuid4().hex
    reference = uuid4()
    job = dict(
        mode="test",
        customer="cus_one",
        invoice="in_one",
        currency="usd",
        amount=25,
        action="credit",
        request=request_id,
        reference=str(reference),
        at=utcnow().timestamp() - 24 * 3600,
        before=0,
    )

    def stage() -> None:
        org.billing_state = {"test": {"customer": "cus_one"}, "adjustment": job}
        db.commit()

    calls: list[str] = []
    answer = "down"

    def provider(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        note = dict(
            livemode=False,
            customer="cus_one",
            invoice="in_one",
            currency="usd",
            amount=25,
            status="issued",
            metadata={"teloverse_request": request_id, "action": "credit"},
        )
        if request.method == "POST":
            assert answer == "absent" and calls[-3:] == ["GET", "GET", "POST"]
            assert parse_qs(request.content.decode())["metadata[teloverse_request]"] == [request_id]
            return httpx.Response(200, json=note)
        if request.url.path == "/v1/credit_notes":
            assert (
                request.url.params["invoice"] == "in_one"
                and request.url.params["customer"] == "cus_one"
            )
            if answer == "down":
                return httpx.Response(503)
            if answer == "foreign":
                note["customer"] = "cus_other"
            return httpx.Response(
                200, json=dict(data=[] if answer == "absent" else [note], has_more=False)
            )
        assert request.url.path == "/v1/invoices/in_one"
        return httpx.Response(
            200,
            json=dict(
                note,
                id="in_one",
                status="paid",
                amount_paid=100,
                post_payment_credit_notes_amount=0,
            ),
        )

    client = StripeClient(settings, transport=httpx.MockTransport(provider))
    state(api).billing_client = client
    stage()
    retry(db, settings, client, key)
    assert calls == ["GET"]
    info = api.post(S + "customer", headers=staff, json={**WHY, "organizationId": str(key)}).json()
    assert info["adjustmentUncertain"] is True
    answer = "foreign"
    retry(db, settings, client, key)
    assert org.billing_state["adjustment"] and calls == ["GET", "GET"]
    answer = "found"
    retry(db, settings, client, key)
    assert "adjustment" not in org.billing_state and calls == ["GET"] * 3
    stage()
    answer = "absent"
    retry(db, settings, client, key)
    assert "adjustment" not in org.billing_state and calls == ["GET"] * 5 + ["POST"]
