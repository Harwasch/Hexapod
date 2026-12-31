"""A departing owner chooses the successor. Notice delivery follows the commit."""

from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.models.account import AuditEvent, Membership, Person
from app.models.base import utcnow
from app.services import invite_mail
from tests.test_organizations import V, profile, team
from tests.test_organizations import api as api
from tests.test_organizations import sent as sent
from tests.test_ownership_choices import home
from tests.test_team_exit import join, state


@pytest.mark.parametrize("variant", ["self", "deleted", "no_email", "twice", "explicit"])
def test_named_owner(api: TestClient, db: Session, sent: list[str], variant: str) -> None:
    a = home(api)
    me = UUID(profile(api, a)["id"])
    t = team(api, a)
    org = UUID(t["X-Organization"])
    admin = UUID(profile(api, join(api, sent, t, "b", "admin"))["id"])
    selected = UUID(profile(api, join(api, sent, t, "c", "editor"))["id"])
    if variant == "deleted":
        db.get_one(Person, selected).deleted_at = utcnow()
    if variant == "no_email":
        db.get_one(Person, selected).email = None
    db.commit()
    transfer = {
        "organizationId": str(org),
        "action": "transfer",
        "personId": str(me if variant == "self" else selected),
    }
    choices = [transfer] * (2 if variant == "twice" else 1)
    calls = []

    class Mail:
        def ownership(self, email: str, team_id: UUID) -> None:
            calls.append((email, team_id))

    state(api).invite_sender = Mail()
    r = api.request("DELETE", V + "/me", headers=a, json={"teams": choices})
    if variant == "explicit":
        assert r.status_code == 202
        assert calls == [("c@example.com", org)]
        assert db.get_one(Membership, (org, me)).role == "viewer"
    else:
        assert r.status_code == (404 if variant == "deleted" else 409)
        assert not calls
        assert not db.get_one(Person, me).deleted_at
        assert db.get_one(Membership, (org, me)).role == "owner"
    assert db.get_one(Membership, (org, admin)).role == "admin"
    assert db.get_one(Membership, (org, selected)).role == (
        "owner" if variant == "explicit" else "editor"
    )


@pytest.mark.parametrize("mode", ["success", "offline", "missing", "demoted", "deleted", "off"])
def test_notice(
    api: TestClient,
    db: Session,
    sent: list[str],
    mode: str,
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a = home(api)
    me = UUID(profile(api, a)["id"])
    t = team(api, a)
    org = UUID(t["X-Organization"])
    recipient = UUID(profile(api, join(api, sent, t, "b", "admin"))["id"])
    observed: list[bool] = []
    original = invite_mail.notify_owners

    def notify(session: Session, *args: Any) -> None:
        assert not session.in_transaction()
        original(session, *args)

    monkeypatch.setattr(invite_mail, "notify_owners", notify)

    class Mail:
        def ownership(self, email: str, team_id: UUID) -> None:
            with Session(engine) as tx:
                observed.append(
                    email == "b@example.com"
                    and team_id == org
                    and tx.get_one(Person, me).deleted_at is not None
                    and tx.get_one(Membership, (org, recipient)).role == "owner"
                )
            if mode != "success" and len(observed) == 1:
                raise OSError("relay unavailable")

    mail = Mail()
    settings = state(api).settings
    if mode == "missing":
        state(api).invite_sender = None
        settings.environment = "production"
    else:
        state(api).invite_sender = mail
    choice = {"organizationId": str(org), "action": "transfer", "personId": str(recipient)}
    r = api.request("DELETE", V + "/me", headers=a, json={"teams": [choice]})
    assert r.status_code == 202
    assert observed == ([] if mode == "missing" else [True])
    member = db.get_one(Membership, (org, recipient))
    assert member.role == "owner" and bool(member.ownership_notice_id) == (mode != "success")
    assert db.scalar(
        select(AuditEvent).where(
            AuditEvent.account_id == org,
            AuditEvent.action == "organization.transferred",
            AuditEvent.target_id == recipient,
        )
    )
    if mode == "demoted":
        member.role = "editor"
    if mode == "deleted":
        db.get_one(Person, recipient).deleted_at = utcnow()
    if mode == "off":
        settings.organizations = False
    db.commit()
    deferred: list[tuple[str, UUID]] = []

    class Relay:
        def ownership(self, email: str, team_id: UUID) -> None:
            deferred.append((email, team_id))

    for _ in range(2):
        invite_mail.retry_ownership(db, settings, Relay())
    db.refresh(member)
    if mode in ("offline", "missing"):
        assert deferred == [("b@example.com", org)] and member.ownership_notice_id is None
    else:
        assert not deferred


def test_notice_generation(api: TestClient, db: Session, engine: Engine) -> None:
    from uuid import uuid4

    a = home(api)
    who = UUID(profile(api, a)["id"])
    t = team(api, a)
    org = UUID(t["X-Organization"])
    key = (org, who)
    pending = db.get_one(Membership, key)
    pending.ownership_notice_id = uuid4()
    replacement = uuid4()
    db.commit()

    class Relay:
        def ownership(self, email: str, team_id: UUID) -> None:
            with Session(engine) as other, other.begin():
                other.get_one(Membership, key).ownership_notice_id = replacement

    assert invite_mail.retry_ownership(db, state(api).settings, Relay()) == 1
    db.refresh(pending)
    assert pending.ownership_notice_id == replacement


def test_random_source(
    api: TestClient, db: Session, sent: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import secrets

    from tests.test_organization_rules import place
    from tests.test_organizations import issue

    h = home(api)
    p = place(db, UUID(h["X-Organization"]))
    created: list[str] = []
    original = secrets.token_urlsafe

    def draw(n: int) -> str:
        assert n == 32
        created.append(original(n))
        return created[-1]

    monkeypatch.setattr(secrets, "token_urlsafe", draw)
    invite = issue(api, h, "b")
    assert api.post(V + f"/invites/{invite}/resend", headers=h).is_success
    link = api.post(V + f"/places/{p.id}/links", headers=h, json={}).json()
    assert created == [link["token"]]
    assert sent[0] == sent[1] and len(sent[0]) == 43
    issue(api, h, "another")
    assert len({sent[0], sent[-1], link["token"]}) == 3
