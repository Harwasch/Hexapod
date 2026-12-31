"""Joined request, service and worker paths against installed PostgreSQL policies."""

from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models.account import Account, AuditEvent
from app.services import billing
from tests.test_billing import PATH, Stripe, customer
from tests.test_billing import paid as paid
from tests.test_billing import stripe as stripe
from tests.test_ops_rls import protected as protected
from tests.test_organizations import api as api
from tests.test_team_exit import state


def test_webhook_and_worker(paid: TestClient, db: Session, stripe: Stripe, protected: None) -> None:
    settings = state(paid).settings
    settings.tenant_rls = True
    assert db.scalar(text("SELECT relrowsecurity FROM pg_class WHERE oid='accounts'::regclass"))
    h, team = customer(paid, db, stripe)
    other = Account(kind="team", name="Other")
    db.add(other)
    db.commit()
    assert paid.get(PATH, headers={**h, "X-Organization": str(other.id)}).status_code == 404
    event = stripe.event()
    assert stripe.send(paid, event) == 204
    assert stripe.send(paid, event) == 204
    assert (
        len(
            list(
                db.scalars(
                    select(AuditEvent).where(
                        AuditEvent.action == "billing.webhook", AuditEvent.account_id == team.id
                    )
                )
            )
        )
        == 1
    )
    list(billing.reconcile(db, settings, state(paid).billing_client, apply=True))
    assert paid.get(PATH, headers=h).is_success
    db.refresh(other)
    assert other.billing_state == {}


def test_pinned_limit(paid: TestClient, db: Session, protected: None) -> None:
    """A restore must serialize with another creation, even in a place-scoped session."""
    from uuid import uuid4

    import pytest
    from sqlalchemy.exc import OperationalError

    from app.services import usage
    from app.services.ratelimit import RateLimited
    from app.services.tenant_scope import bind
    from tests.test_organization_rules import place

    settings = state(paid).settings
    settings.organization_plans = {"pin": {"places": 1}}
    account = Account(
        kind="team",
        name="Workshop",
        plan="default",
        billing_state={"test": {"plan": "pin", "status": "Active"}},
    )
    db.add(account)
    db.flush()
    owner = account.id
    place(db, owner)
    db.commit()
    with Session(db.get_bind()) as scoped:
        scoped.info["billing"] = settings
        bind(scoped, owner, uuid4())
        with pytest.raises(RateLimited):
            usage.admit_new_place(scoped, settings, owner)
        with Session(db.get_bind()) as other, pytest.raises(OperationalError) as blocked:
            other.execute(select(Account).where(Account.id == owner).with_for_update(nowait=True))
        assert getattr(blocked.value.orig, "sqlstate", None) == "55P03"
