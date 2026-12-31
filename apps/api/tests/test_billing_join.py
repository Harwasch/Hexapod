from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Capture
from app.models.account import Account
from app.models.base import utcnow
from app.models.enums import CaptureKind
from app.models.scan_request import ScanRequest
from app.schemas.capture import CaptureFileComplete, CaptureFileCreate
from app.schemas.scan_request import VideoStart
from app.services import billing, captures, entitlements, full_delete, request_videos, usage
from tests.test_billing import PATH, Stripe, customer
from tests.test_billing import paid as paid
from tests.test_billing import stripe as stripe
from tests.test_billing_access import storage
from tests.test_billing_limits import options
from tests.test_organization_rules import place
from tests.test_organizations import V
from tests.test_organizations import api as api
from tests.test_team_exit import state


def test_retry_capture(db: Session) -> None:
    db.info["billing"] = options()
    a = Account(plan="team")
    db.add(a)
    db.flush()
    c = Capture(owner_id=a.id, slug=uuid4().hex, name="Recording", kind=CaptureKind.VIDEO)
    db.add(c)
    db.commit()
    store = storage()
    file = captures.register_file(
        db, store, c.id, CaptureFileCreate(filename="a.mp4", bytes=10)
    ).file
    payload = CaptureFileComplete.model_validate({"parts": [{"partNumber": 1, "etag": "part"}]})
    store.complete_multipart.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        captures.complete_file(db, store, c.id, file.id, payload)
    db.rollback()
    assert usage.stored_bytes(db, a.id) == 10
    store.complete_multipart.side_effect = None
    store.complete_multipart.return_value.size = 10
    store.complete_multipart.return_value.etag = "ok"
    captures.complete_file(db, store, c.id, file.id, payload)
    store.abort_multipart.assert_not_called()


@pytest.mark.parametrize("step", ["create", "finish"])
def test_retry_video(db: Session, step: str) -> None:
    db.info["billing"] = options()
    token = uuid4().hex
    row = ScanRequest(
        name="test", email="test@example.com", video_token_hash=request_videos.digest(token)
    )
    db.add(row)
    db.commit()
    store = storage()
    payload = VideoStart(token=token, size=10)
    if step == "create":
        store.create_multipart.side_effect = TimeoutError
        with pytest.raises(TimeoutError):
            request_videos.start(db, store, payload)
        db.rollback()
        store.create_multipart.side_effect = None
    request_videos.start(db, store, payload)
    if step == "finish":
        store.complete_multipart.side_effect = TimeoutError
        with pytest.raises(TimeoutError):
            request_videos.finish(db, store, token, ["part"])
        db.rollback()
        assert row.video_upload_id and row.video_bytes == 10
    store.complete_multipart.side_effect = None
    store.complete_multipart.return_value.size = 10
    request_videos.finish(db, store, token, ["part"])
    assert row.video_received_at


def test_live_supersedes_test(db: Session) -> None:
    org = Account(
        deleted_at=utcnow(),
        billing_state={
            "live": {"customer": "cus_current"},
            "test": {"customer": "cus_previous"},
            "renewal": {"mode": "test", "managed": "sub_old"},
        },
    )
    db.add(org)
    db.flush()
    billing.queue_renewal(db, org, settings=options())
    intent = org.billing_state["renewal"]
    assert intent["mode"] == "live" and intent["pending"] and not intent["managed"]


def test_portal_waits(paid: TestClient, stripe: Stripe, db: Session) -> None:
    h, org = customer(paid, db, stripe)
    assert stripe.send(paid, stripe.event()) == 204
    stripe.fail = True
    assert paid.delete(V + "/organization", headers=h).is_success
    assert paid.post(V + "/organization/cancel-deletion", headers=h).is_success

    def portal() -> int:
        return paid.post(PATH + "/open", headers=h, json={"type": "portal"}).status_code

    assert portal() == 503
    assert "/v1/billing_portal/configurations" not in stripe.calls
    stripe.fail = False
    assert portal() == 200
    db.refresh(org)
    assert "renewal" not in org.billing_state


def test_unpaid_end(paid: TestClient, stripe: Stripe, db: Session) -> None:
    h, org = customer(paid, db, stripe)
    scene = place(db, org.id)
    stripe.status = "canceled"
    reason = "payment_failed"
    status = "open"

    def respond(request: httpx.Request) -> httpx.Response:
        response = stripe.respond(request)
        if request.url.path != "/v1/subscriptions":
            return response
        data = response.json()
        sub = data["data"][0]
        sub["cancellation_details"] = {"reason": reason}
        sub["latest_invoice"].update(status=status, amount_remaining=_remaining)
        return httpx.Response(200, json=data)

    state(paid).billing_client.transport = httpx.MockTransport(respond)
    for status, _remaining in [
        ("open", 100),
        ("paid", 0),
        ("open", 0),
        ("void", 0),
        ("uncollectible", 100),
        ("open", 100),
    ]:
        assert stripe.send(paid, stripe.event()) == 204
        result = paid.get(PATH, headers=h).json()
        assert result["status"] == ("Read only" if status == "open" else "Cancelled")
        profile = paid.get(V + "/people/me", headers=h).json()
        assert profile["organization"]["readOnly"] is (status == "open")
        db.refresh(org)
        assert entitlements.plan_for(state(paid).settings, org) == "default"
        if status == "open":
            assert not result["offers"]
            assert (
                paid.patch(V + "/organization", headers=h, json={"name": "New"}).status_code == 403
            )
            full_delete.finish_accounts(db, utcnow() + timedelta(days=400))
            db.refresh(org)
            db.refresh(scene)
            assert org.deleted_at is None and scene.deleted_at is None
    reason = "cancellation_requested"
    assert stripe.send(paid, stripe.event()) == 204
    assert paid.get(PATH, headers=h).json()["status"] == "Cancelled"


def test_blank_billing(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("BILLING_PLANS", "BILLING_LIVE", "BILLING_RETURN_URL"):
        monkeypatch.setenv(name, " ")
    s = Settings(_env_file=None)
    assert (
        s.billing == "off"
        and not s.billing_live
        and not s.billing_plans
        and not s.billing_return_url
    )


def test_no_test_renewal_after_live_restore(db: Session) -> None:
    org = Account(
        billing_state={
            "live": {"customer": "cus_current"},
            "test": {"customer": "cus_previous"},
            "renewal": {"mode": "test", "managed": "sub_old", "pending": True},
        }
    )
    db.add(org)
    db.flush()
    billing.queue_renewal(db, org, settings=options())
    assert "renewal" not in org.billing_state
