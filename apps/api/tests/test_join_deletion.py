from datetime import timedelta
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.main import create_app
from app.models.account import Account
from app.models.base import utcnow
from app.models.signin import SigninLink, SigninSession
from app.storage import S3Storage
from tests.test_billing import Stripe
from tests.test_billing import paid as paid
from tests.test_billing import stripe as stripe
from tests.test_organizations import V, login, profile, team
from tests.test_organizations import api as api
from tests.test_scan_lockdown import bearer, token
from tests.test_signin import SITE
from tests.test_staff import end_sessions as end_sessions
from tests.test_staff import person
from tests.test_staff import api as staff_api  # noqa: F401
from tests.test_team_exit import join, state

P = V + "/privacy"


def test_paid_cancellation(paid: TestClient, db: Session, stripe: Stripe) -> None:
    settings = state(paid).settings
    settings.data_export = True
    app = create_app(settings)
    app.dependency_overrides.update(paid.app.dependency_overrides)  # type: ignore[attr-defined]
    app.state.billing_client = state(paid).billing_client
    with TestClient(app) as client:
        h = login(client, "paid")
        org = db.get_one(Account, UUID(profile(client, h)["organization"]["id"]))
        org.billing_state = {"test": {"customer": stripe.customer}}
        db.commit()
        assert stripe.send(client, stripe.event()) == 204
        assert client.post(P, headers=h, json={"type": "delete"}).status_code == 204
        assert stripe.cancel
        assert client.get(P + "/pending", headers=h).json()["deletionAt"]
        assert client.post(P + "/cancel", headers=h).is_success
        assert not stripe.cancel


def test_paid_exit(paid: TestClient, db: Session, stripe: Stripe) -> None:
    settings = state(paid).settings
    settings.data_export = True
    app = create_app(settings)
    app.dependency_overrides.update(paid.app.dependency_overrides)  # type: ignore[attr-defined]
    app.state.billing_client = state(paid).billing_client
    sent: list[str] = []

    class Sender:
        def send(self, email: str, secret: str) -> None:
            sent.append(secret)

    app.state.invite_sender = Sender()
    with TestClient(app) as client:
        owner = login(client, "owner")
        h = team(client, owner)
        org = db.get_one(Account, UUID(h["X-Organization"]))
        org.billing_state = {"test": {"customer": stripe.customer}}
        db.commit()
        assert stripe.send(client, stripe.event()) == 204
        join(client, sent, h, "member", "editor")
        assert client.post(P, headers=owner, json={"type": "delete"}).status_code == 409
        assert not stripe.cancel
        delete = {"action": "delete", "organizationId": str(org.id)}
        assert (
            client.post(P, headers=owner, json={"type": "delete", "teams": [delete]}).status_code
            == 204
        )
        assert stripe.cancel
        db.refresh(org)
        assert org.deleted_at


def test_pending_requires_current_session(
    staff_api: TestClient, db: Session, end_sessions: None
) -> None:
    h, person_id, _ = person(staff_api, db)
    settings = state(staff_api).settings
    settings.data_export = True
    app = create_app(settings)
    app.dependency_overrides.update(staff_api.app.dependency_overrides)  # type: ignore[attr-defined]
    with TestClient(app) as client:
        assert client.post(P, headers=h, json={"type": "delete"}).status_code == 204
        assert client.post(P + "/cancel", headers=h).status_code == 401
        sub = db.scalars(select(SigninLink.subject).where(SigninLink.person_id == person_id)).one()
        sid = uuid4().hex
        db.add(
            SigninSession(
                subject=sub,
                sid=sid,
                method="totp",
                login_at=utcnow(),
                expires_at=utcnow() + timedelta(minutes=30),
            )
        )
        db.commit()
        renewed = bearer(token(sub, email=sub + "@example.com", iss=SITE, aud=SITE, sid=sid))
        assert client.get(V + "/me", headers=renewed).status_code == 401
        assert client.post(P + "/cancel", headers=renewed).is_success


def test_hosted_purge(
    staff_api: TestClient, db: Session, end_sessions: None, storage: S3Storage
) -> None:
    from sqlalchemy import text

    from app.models.account import DeletionReceipt
    from app.models.privacy import AccountErasure
    from app.services import full_delete

    h, p, key = person(staff_api, db)
    settings = state(staff_api).settings
    settings.data_export = True
    db.execute(
        text(
            "CREATE FUNCTION auth.erase_user(person uuid) RETURNS integer LANGUAGE sql AS $$ SELECT 4 $$"
        )
    )
    db.execute(
        text("INSERT INTO signin_removed(account_id,person_id) VALUES(:org,:person)"),
        dict(org=key, person=p),
    )
    db.commit()
    try:
        assert staff_api.delete(V + "/me", headers=h).is_success
        ticket = db.get_one(AccountErasure, key)
        when = ticket.requested_at
        db.info["audit"] = {"actor_kind": "system"}
        assert not full_delete.finish_accounts(
            db, when + timedelta(days=6), settings=settings, stores=[storage]
        )
        assert db.get(Account, key)
        assert (
            full_delete.finish_accounts(
                db, when + timedelta(days=8), settings=settings, stores=[storage]
            )
            == 1
        )
        db.flush()
        receipt = db.scalars(select(DeletionReceipt).where(DeletionReceipt.owner_id == key)).one()
        assert receipt.counts["signInRows"] >= 4
        assert db.get(Account, key) is None
    finally:
        db.rollback()
        db.execute(text("DROP FUNCTION auth.erase_user(uuid)"))
        db.commit()
