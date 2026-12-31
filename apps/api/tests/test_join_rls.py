"""Joined request, service and worker paths against installed PostgreSQL policies."""

from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from app.models.account import Account, AuditEvent
from app.services import billing
from tests import test_signin
from tests.test_billing import PATH, Stripe, customer
from tests.test_billing import paid as paid
from tests.test_billing import stripe as stripe
from tests.test_ops_rls import protected as protected
from tests.test_organizations import api as api
from tests.test_team_exit import state

hosted = test_signin.api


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


def test_ticket_scope(api: TestClient, db: Session, protected: None) -> None:
    """Only the named unattached bridge request can be considered for approval."""
    from datetime import timedelta
    from uuid import UUID, uuid4

    from app.api.v1.tapo import digest
    from app.models.base import utcnow
    from app.models.scene import PlacePairing
    from app.services.tenant_scope import bind
    from tests.test_organization_rules import place
    from tests.test_organizations import V, login, profile

    state(api).settings.tenant_rls = True
    owner = login(api, "pair")
    org = UUID(profile(api, owner)["organization"]["id"])
    room = place(db, org)
    sibling = Account()
    db.add(sibling)
    db.flush()
    foreign = place(db, sibling.id)
    device = V + "/tapo/"
    tickets = [api.post(device + "device", json={"computer": "Example"}).json() for _ in range(2)]
    ticket = {"requestId": tickets[0]["requestId"]}
    chosen = digest(ticket["requestId"])
    other = digest(tickets[1]["requestId"])
    db.add(
        PlacePairing(
            kind="bridge",
            requester_hash=digest(uuid4().hex),
            computer="Example",
            word="Test",
            code_hash=digest(uuid4().hex),
            request_hash="",
            expires_at=utcnow() + timedelta(minutes=5),
        )
    )
    db.commit()

    def visible(request_hash: str, pinned: UUID | None = None) -> list[str | None]:
        with Session(db.get_bind()) as scoped:
            bind(scoped, org, pinned)
            scoped.info["bridge_request"] = request_hash
            return list(scoped.scalars(select(PlacePairing.request_hash)))

    assert visible("") == []
    assert visible(chosen) == [chosen]
    assert visible(other) == [other]
    assert visible(digest(uuid4().hex)) == []
    assert visible(chosen, room.id) == []
    assert api.post(device + "preview", headers=owner, json=ticket).is_success
    decision = dict(ticket, approve=True, wordMatches=True, confirmDifferentNetwork=True)
    assert (
        api.post(f"{V}/scenes/{foreign.id}/tapo/device", headers=owner, json=decision).status_code
        == 404
    )
    assert (
        api.post(f"{V}/scenes/{room.id}/tapo/device", headers=owner, json=decision).status_code
        == 204
    )
    assert api.post(device + "preview", headers=owner, json=ticket).status_code == 410
    with Session(db.get_bind()) as scoped:
        bind(scoped, sibling.id, None)
        scoped.info["bridge_request"] = chosen
        assert not scoped.scalar(select(PlacePairing.id))


def test_owner_login(hosted: TestClient, engine: Engine, db: Session, protected: None) -> None:
    """Identity proves freshness, and the deletion itself stays tenant-scoped."""
    from uuid import uuid4

    from tests.test_query_counts import counting
    from tests.test_scan_lockdown import bearer, token
    from tests.test_signin import ME, SITE

    state(hosted).settings.tenant_rls = True
    sid, sub = uuid4().hex, uuid4().hex
    db.execute(
        text(
            "INSERT INTO signin_sessions VALUES (:sid,:sub,now(),now()+interval '1 day','passkey')"
        ),
        {"sid": sid, "sub": sub},
    )
    db.commit()
    headers = bearer(token(sub, email="owner@example.com", iss=SITE, aud=SITE, sid=sid))
    assert hosted.post(ME + "/age", headers=headers, json={"confirmed": True}).is_success
    org = hosted.post("/api/v1/organizations", headers=headers, json={"name": "Sample"}).json()[
        "id"
    ]
    headers["X-Organization"] = org
    db.execute(
        text("UPDATE signin_sessions SET login_at=now()-interval '6 minutes' WHERE sid=:sid"),
        {"sid": sid},
    )
    db.commit()
    assert hosted.delete("/api/v1/organization", headers=headers).status_code == 403
    db.execute(text("UPDATE signin_sessions SET login_at=now() WHERE sid=:sid"), {"sid": sid})
    db.commit()
    with counting(engine) as sql:
        assert hosted.delete("/api/v1/organization", headers=headers).status_code == 202
    fresh = next(i for i, q in enumerate(sql) if q.startswith("SELECT signin_fresh("))
    scope = next(i for i, q in enumerate(sql) if q.startswith("SELECT public.teloverse_scope("))
    write = next(i for i, q in enumerate(sql) if q.startswith("UPDATE accounts SET"))
    assert fresh < scope < write
