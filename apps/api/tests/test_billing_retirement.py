"""Subscription transitions, account isolation and read-only access."""

from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.account import Account
from app.models.base import utcnow
from app.services import stripe as st
from tests.test_billing import PATH, Stripe, customer
from tests.test_billing import paid as paid
from tests.test_billing import stripe as stripe
from tests.test_billing_limits import PLANS
from tests.test_organizations import V
from tests.test_organizations import api as api


def two(db: Session) -> list[Account]:
    out = []
    for i in range(2):
        a = Account(kind="team", deleted_at=utcnow() - timedelta(days=9), name=f"n{i}")
        db.add(a)
        out.append(a)
    db.flush()
    return out


@pytest.mark.parametrize("mode", ["off", "live"])
def test_purge_isolated(db: Session, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    from app import config
    from app.services import full_delete

    a, b = two(db)
    a.billing_state = {"live": {"customer": "cus_a"}}
    db.commit()
    s = Settings.model_validate(
        dict(organizations=True, billing=mode, billing_live=mode == "live", billing_plans=PLANS)
    )
    monkeypatch.setattr(config, "get_settings", lambda: s)
    db.info["audit"] = {"actor_kind": "system"}
    try:
        full_delete.finish_accounts(db)
    except st.ProviderError:
        pytest.fail("one unreachable provider customer aborted the whole purge pass")
    assert a.name == "n0" and a.billing_state
    assert b.name == "Deleted"


def test_deleted_org_stops_billing(paid: TestClient, db: Session, stripe: Stripe) -> None:
    h, org = customer(paid, db, stripe)
    assert stripe.send(paid, stripe.event()) == 204
    db.refresh(org)
    assert org.billing_state["test"]["subscription"]
    seen: list[tuple[str, str]] = []
    orig = stripe.respond

    def observe(r: httpx.Request) -> httpx.Response:
        seen.append((r.method, r.url.path))
        return orig(r)

    paid.app.state.billing_client.transport = httpx.MockTransport(observe)  # type: ignore[attr-defined]
    assert paid.delete(V + "/organization", headers=h).status_code == 202
    r = paid.post(PATH + "/open", headers=h, json={"type": "portal"})
    assert ("POST", "/v1/subscriptions/sub_sample") in seen
    assert r.is_success


def test_sweep_survives(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app import config
    from app.services import place_retention, retention_schedule

    a, b = two(db)
    a.billing_state = {"live": {"customer": "cus_a"}}
    db.commit()
    ran: list[int] = []

    def record(*args: object, **kwargs: object) -> int:
        ran.append(1)
        return 0

    monkeypatch.setattr(place_retention, "expire_people", record)
    monkeypatch.setattr(
        config, "get_settings", lambda: Settings.model_validate(dict(organizations=True))
    )
    db.info["audit"] = {"actor_kind": "system"}
    retention_schedule.sweep(db, [], write=True, people_hours=1.0)
    assert b.name == "Deleted"
    assert ran, "people position expiry never ran"


def test_renewal_retry(
    paid: TestClient, db: Session, stripe: Stripe, caplog: pytest.LogCaptureFixture
) -> None:
    from app.services import billing

    h, org = customer(paid, db, stripe)
    assert stripe.send(paid, stripe.event()) == 204
    stripe.fail = True
    assert paid.delete(V + "/organization", headers=h).status_code == 202
    db.refresh(org)
    assert org.deleted_at and org.billing_state["renewal"]["pending"]
    assert "renewal" in caplog.text.lower()
    stripe.fail = False
    state = paid.app.state  # type: ignore[attr-defined]
    billing.retry_renewals(db, state.settings, state.billing_client)
    db.refresh(org)
    assert stripe.cancel and not org.billing_state["renewal"]["pending"]
    assert paid.post(V + "/organization/cancel-deletion", headers=h).is_success
    db.refresh(org)
    assert not stripe.cancel and "renewal" not in org.billing_state
    assert org.deleted_at is None


def test_preexisting_cancel(paid: TestClient, db: Session, stripe: Stripe) -> None:
    h, _org = customer(paid, db, stripe)
    stripe.cancel = True
    assert stripe.send(paid, stripe.event()) == 204
    assert paid.delete(V + "/organization", headers=h).is_success
    assert paid.post(V + "/organization/cancel-deletion", headers=h).is_success
    assert stripe.cancel
    assert "/v1/subscriptions/sub_sample" not in stripe.calls


def test_deleted_portal(paid: TestClient, db: Session, stripe: Stripe) -> None:
    from uuid import UUID

    from app.models.account import Membership
    from tests.test_organizations import login, profile

    h, org = customer(paid, db, stripe)
    admin = login(paid, "admin")
    db.add(Membership(account_id=org.id, person_id=UUID(profile(paid, admin)["id"]), role="admin"))
    db.commit()
    assert paid.delete(V + "/organization", headers=h).is_success
    post = PATH + "/open"
    assert paid.get(PATH, headers=h).json()["offers"] == []
    assert paid.post(post, headers=h, json={"type": "portal"}).is_success
    assert paid.post(post, headers=h, json={"type": "checkout", "id": "team"}).status_code == 404
    assert (
        paid.post(
            post, headers=admin | {"X-Organization": str(org.id)}, json={"type": "portal"}
        ).status_code
        == 404
    )


def test_storage_waits_for_commit(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import Mock

    from app import config
    from app.models.scan_request import ScanRequest
    from app.models.scene import Scene
    from app.services import place_retention
    from app.storage.base import ObjectPage
    from tests.test_billing_limits import options

    s = options()
    monkeypatch.setattr(config, "get_settings", lambda: s)
    db.info["billing"] = s
    a, b = two(db)
    a.billing_state = {"test": {"customer": "cus_sample"}}
    db.add(Scene(owner_id=a.id, name="A", deleted_at=a.deleted_at))
    db.add(
        ScanRequest(
            owner_id=b.id, name="B", email="b@example.com", video_key="k", video_upload_id="u"
        )
    )
    db.commit()
    store = Mock()
    store.list_objects.return_value = ObjectPage(objects=())
    store.head_object.return_value = object()
    counts = place_retention.purge(db, write=True, stores=[store])
    assert counts["places"] == 0 and counts["accounts"] == 1
    store.delete_object.assert_not_called()
    store.abort_multipart.assert_not_called()
    db.rollback()
    assert b.name == "n1"
    store.delete_object.assert_not_called()
    store.abort_multipart.assert_not_called()


def test_storage_retries(db: Session) -> None:
    from unittest.mock import Mock

    from sqlalchemy import select

    from app.models.account import DeletionReceipt
    from app.models.scan_request import ScanRequest
    from app.services import full_delete
    from app.storage.base import ObjectPage
    from tests.test_billing_limits import options

    db.info["billing"] = options()
    a, b = two(db)
    db.add(
        ScanRequest(
            owner_id=a.id, name="A", email="a@example.com", video_key="k", video_upload_id="u"
        )
    )
    db.commit()
    store = Mock()
    store.list_objects.return_value = ObjectPage(objects=())
    store.head_object.side_effect = [object(), None]
    store.abort_multipart.side_effect = OSError
    assert full_delete.finish_accounts(db, stores=[store]) == 2
    store.abort_multipart.assert_not_called()
    db.commit()
    assert b.name == "Deleted"
    receipt = db.scalars(select(DeletionReceipt).filter_by(owner_id=a.id)).one()
    full_delete.drain_storage(db, [])
    db.refresh(receipt)
    assert receipt.pending_storage
    full_delete.drain_storage(db, [store])
    db.refresh(receipt)
    assert receipt.pending_storage
    store.abort_multipart.side_effect = None
    full_delete.drain_storage(db, [store])
    db.refresh(receipt)
    assert not receipt.pending_storage and receipt.counts["objects"] == 1
    store.delete_object.assert_called_once_with("k")


def test_deletion_release_locks(paid: TestClient, db: Session, stripe: Stripe) -> None:
    from sqlalchemy import select

    from app.services import full_delete

    h, org = customer(paid, db, stripe)
    assert stripe.send(paid, stripe.event()) == 204
    orig = stripe.respond
    calls = []

    def available(r: httpx.Request) -> httpx.Response:
        with Session(db.get_bind()) as tx:
            assert tx.scalar(
                select(Account.id).where(Account.id == org.id).with_for_update(nowait=True)
            )
        if r.method == "DELETE":
            calls.append(r.method)
            return httpx.Response(200, json={"deleted": True, "id": stripe.customer})
        return orig(r)

    state = paid.app.state  # type: ignore[attr-defined]
    state.billing_client.transport = httpx.MockTransport(available)
    assert paid.delete(V + "/organization", headers=h).is_success
    db.refresh(org)
    assert stripe.cancel
    org.deleted_at = utcnow() - timedelta(days=8)
    db.commit()
    db.info.update(billing=state.settings, billing_client=state.billing_client)
    assert full_delete.finish_accounts(db) == 1
    assert calls == ["DELETE"]
    assert not org.billing_state


def test_deferred_round(db: Session) -> None:
    from unittest.mock import Mock
    from uuid import uuid4

    from app.models import Capture
    from app.models.enums import CaptureKind
    from app.services import full_delete, live_build
    from app.storage.base import ObjectPage, ObjectSummary
    from tests.test_billing_limits import options

    db.info["billing"] = options()
    a = Account()
    db.add(a)
    db.flush()
    c = Capture(
        owner_id=a.id,
        slug=uuid4().hex,
        name="round",
        kind=CaptureKind.VIDEO,
        metadata_={live_build.SCAN: str(uuid4())},
        updated_at=utcnow() - timedelta(days=4),
    )
    db.add(c)
    db.commit()
    store = Mock()
    store.list_objects.return_value = ObjectPage(
        objects=(ObjectSummary("example", 1, "test", utcnow()),)
    )
    assert full_delete.purge_rounds(db, [store]) == 1
    db.rollback()
    store.delete_object.assert_not_called()


def test_uncertain_stop(paid: TestClient, db: Session, stripe: Stripe) -> None:
    """The stop reached the provider but the response was lost."""
    h, org = customer(paid, db, stripe)
    assert stripe.send(paid, stripe.event()) == 204
    client = paid.app.state.billing_client  # type: ignore[attr-defined]

    def interrupt(r: httpx.Request) -> httpx.Response:
        response = stripe.respond(r)
        if r.method == "POST" and r.url.path.startswith("/v1/subscriptions/"):
            raise httpx.ReadTimeout("response lost")
        return response

    client.transport = httpx.MockTransport(interrupt)
    assert paid.delete(V + "/organization", headers=h).is_success
    assert stripe.cancel
    db.refresh(org)
    assert org.billing_state["renewal"]["pending"]
    client.transport = httpx.MockTransport(stripe.respond)
    assert paid.post(V + "/organization/cancel-deletion", headers=h).is_success
    assert not stripe.cancel


def test_late_subscription(paid: TestClient, db: Session, stripe: Stripe) -> None:
    h, org = customer(paid, db, stripe)
    assert paid.post(PATH + "/open", headers=h, json={"type": "checkout", "id": "team"}).is_success
    stripe.status = ""
    assert paid.delete(V + "/organization", headers=h).is_success
    assert "/v1/checkout/sessions/cs_test_session/expire" in stripe.calls
    stripe.status = "active"
    assert stripe.send(paid, stripe.event()) == 204
    assert stripe.cancel
    db.refresh(org)
    assert org.billing_state["test"]["cancel_at"]
    assert paid.post(V + "/organization/cancel-deletion", headers=h).is_success
    assert not stripe.cancel


def test_off_with_pending_erasure(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import Mock

    from app import config
    from app.models.scan_request import ScanRequest
    from app.services import full_delete
    from app.storage.base import ObjectPage

    a, b = two(db)
    a.billing_state = {"live": {"customer": "cus_sample"}}
    db.add(
        ScanRequest(
            owner_id=b.id, name="a", email="a@example.com", video_key="k", video_upload_id="u"
        )
    )
    db.commit()
    monkeypatch.setattr(
        config, "get_settings", lambda: Settings.model_validate({"organizations": True})
    )
    alert = Mock()
    monkeypatch.setattr(full_delete.log, "error", alert)
    store = Mock()
    store.list_objects.return_value = ObjectPage(())
    store.head_object.side_effect = [object(), None]
    assert full_delete.finish_accounts(db, stores=[store]) == 1
    alert.assert_called_once_with("Billing erasure pending for organization %s", a.id)
    store.abort_multipart.assert_not_called()
    store.delete_object.assert_not_called()
    db.commit()
    full_delete.drain_storage(db, [store])
    store.delete_object.assert_called_once_with("k")


def test_place_and_scan_deferred(db: Session) -> None:
    from unittest.mock import Mock

    from app.models.scene import Scene, SceneScan
    from app.services import full_delete
    from app.storage.base import ObjectPage
    from tests.test_billing_limits import options

    db.info["billing"] = options()
    a = Account()
    db.add(a)
    db.flush()
    p = Scene(owner_id=a.id, name="place", deleted_at=utcnow())
    q = Scene(owner_id=a.id, name="visit")
    db.add_all([p, q])
    db.flush()
    visit = SceneScan(scene_id=q.id, deleted_at=utcnow())
    db.add(visit)
    db.commit()
    store = Mock()
    store.list_objects.return_value = ObjectPage(())
    place = full_delete.purge_places(db, [p], [store])[0]
    scan = full_delete.purge_scan_upload(db, visit, [store], a.id)
    assert place.pending_storage and scan.pending_storage
    store.list_objects.assert_not_called()
    db.rollback()
    full_delete.drain_storage(db, [store])
    store.list_objects.assert_not_called()


def test_personal_renewal(paid: TestClient, db: Session, stripe: Stripe) -> None:
    from uuid import UUID

    from app.services import account_deletion, billing
    from tests.test_organizations import login, profile

    h = login(paid, "personal")
    person = UUID(profile(paid, h)["id"])
    org = db.get_one(Account, UUID(profile(paid, h)["organization"]["id"]))
    org.billing_state = {"test": {"customer": stripe.customer}}
    db.commit()
    assert stripe.send(paid, stripe.event()) == 204
    assert paid.delete(V + "/me", headers=h).status_code == 202
    assert stripe.cancel
    state = paid.app.state  # type: ignore[attr-defined]
    db.info.update(billing=state.settings, billing_client=state.billing_client)
    db.expire_all()
    account_deletion.cancel_person(db, person)
    db.commit()
    billing.after_deletion(db)
    assert not stripe.cancel


def test_renewal_restore_race(paid: TestClient, db: Session, stripe: Stripe) -> None:
    from app.services import billing

    h, org = customer(paid, db, stripe)
    state = paid.app.state  # type: ignore[attr-defined]
    assert stripe.send(paid, stripe.event()) == 204

    def restore(r: httpx.Request) -> httpx.Response:
        result = stripe.respond(r)
        if r.method == "POST" and r.url.path.startswith("/v1/subscriptions/"):
            db.refresh(org, with_for_update={"nowait": True})
            org.deleted_at = None
            billing.queue_renewal(db, org, settings=state.settings)
            db.commit()
        return result

    state.billing_client.transport = httpx.MockTransport(restore)
    assert paid.delete(V + "/organization", headers=h).is_success
    db.refresh(org)
    assert org.deleted_at is None and org.billing_state["renewal"]["pending"]
    state.billing_client.transport = httpx.MockTransport(stripe.respond)
    billing.retry_renewals(db, state.settings, state.billing_client)
    assert not stripe.cancel


def test_recheck_erasure(db: Session) -> None:
    from unittest.mock import Mock

    from app.services import full_delete
    from tests.test_billing_limits import options

    a, b = two(db)
    a.billing_state = {"test": {"customer": "cus_first"}}
    db.commit()
    client = Mock()

    def change(customer: str) -> None:
        with Session(db.get_bind()) as tx:
            row = tx.get_one(Account, a.id, with_for_update={"nowait": True})
            row.billing_state = {"test": {"customer": "cus_second"}}
            tx.commit()

    client.erase.side_effect = change
    db.info.update(billing=options(), billing_client=client)
    assert full_delete.finish_accounts(db) == 1
    assert b.name == "Deleted" and a.name == "n0"
    db.refresh(a)
    assert a.billing_state["test"]["customer"] == "cus_second"


def test_retry_mode_and_schedule(
    db: Session, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from unittest.mock import Mock

    from app.services import billing, retention_schedule
    from app.storage.base import ObjectPage
    from tests.test_billing_limits import options

    s = options()
    account = Account(
        kind="team",
        deleted_at=utcnow(),
        billing_state={"test": {"customer": "cus_test"}, "live": {"customer": "cus_live"}},
    )
    db.add(account)
    db.flush()
    billing.queue_renewal(db, account, settings=s)
    db.commit()
    assert account.billing_state["renewal"]["mode"] == "live"
    client = Mock()
    client.snapshot.return_value = {"customer": "cus_test", "invoices": []}
    billing.retry_renewals(db, s, client)
    client.snapshot.assert_not_called()
    assert "renewal pending" in caplog.text.lower()
    monkeypatch.setattr(retention_schedule, "get_settings", lambda: s)
    store = Mock()
    store.bucket = "outputs"
    store.list_objects.return_value = ObjectPage(())
    monkeypatch.setattr(retention_schedule, "get_storage", lambda: store)
    retry = Mock()
    monkeypatch.setattr(billing, "retry_renewals", retry)
    retention_schedule.sweep(db, [store], write=True)
    retry.assert_called_once()


def test_deleted_offers(paid: TestClient, db: Session, stripe: Stripe) -> None:
    h, _org = customer(paid, db, stripe)
    stripe.status = ""
    assert paid.get(PATH, headers=h).json()["offers"]
    assert paid.delete(V + "/organization", headers=h).is_success
    stripe.calls.clear()
    assert paid.get(PATH, headers=h).json()["offers"] == []
    response = paid.post(PATH + "/open", headers=h, json={"type": "checkout", "id": "team"})
    assert response.status_code == 404
    assert not stripe.calls


def test_restore_while_read_only(paid: TestClient, db: Session) -> None:
    from uuid import UUID

    from tests.test_organizations import login, team

    h = team(paid, login(paid, "member"))
    org = db.get_one(Account, UUID(h["X-Organization"]))
    org.billing_state = {"test": {"status": "Past due", "grace_end": 1}}
    db.commit()
    assert paid.delete(V + "/organization", headers=h).is_success
    assert paid.post(V + "/organization/cancel-deletion", headers=h).is_success
    db.refresh(org)
    assert org.deleted_at is None


def test_last_departure(paid: TestClient, db: Session, stripe: Stripe) -> None:
    h, org = customer(paid, db, stripe)
    org.suspended_at = utcnow()
    db.commit()
    assert stripe.send(paid, stripe.event()) == 204
    assert paid.post(V + "/organization/leave", headers=h).status_code == 204
    db.refresh(org)
    assert org.deleted_at and stripe.cancel
