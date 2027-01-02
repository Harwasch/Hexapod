"""Decisions made by the departing person and recovery for involuntary exits."""

from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.account import Account, AuditEvent, Membership, Person
from app.models.base import utcnow
from app.services import account_deletion, full_delete
from app.services.errors import ConflictError, NotFoundError
from tests.test_organization_rules import place, signed
from tests.test_organizations import Headers, V, login, profile, team
from tests.test_organizations import api as api
from tests.test_organizations import sent as sent
from tests.test_team_exit import join, state


def home(api: TestClient) -> Headers:
    h = login(api, "a")
    return h | {"X-Organization": profile(api, h)["organization"]["id"]}


def test_deleted_team_cancel(api: TestClient, db: Session, sent: list[str]) -> None:
    a = home(api)
    t = team(api, a)
    b = join(api, sent, t, "b", "owner")
    assert api.delete(V + "/organization", headers=t).is_success
    assert api.delete(V + "/me", headers=a).status_code == 202
    assert api.post(V + "/organization/cancel-deletion", headers=b).is_success
    assert profile(api, b)["organization"]["role"] == "owner"


def test_only_member(api: TestClient, db: Session) -> None:
    a = home(api)
    who = UUID(profile(api, a)["id"])
    t = team(api, a)
    p = place(db, t["X-Organization"])
    r = api.delete(V + "/me", headers=a)
    assert r.status_code == 202
    db.expire_all()
    assert db.get_one(Person, who).deleted_at
    org = db.get_one(Account, p.owner_id)
    assert p.deleted_at and org.deleted_at == p.deleted_at
    db.info["audit"] = {"actor_kind": "system"}  # The worker also has organizations on.
    full_delete.finish_accounts(db, utcnow() + timedelta(days=6))
    assert db.get(Person, who)
    assert org.name == "Team"


def test_choose_owner(api: TestClient, db: Session, sent: list[str]) -> None:
    a = home(api)
    who = UUID(profile(api, a)["id"])
    t = team(api, a)
    org = t["X-Organization"]
    b = join(api, sent, t, "b", "viewer")
    c = join(api, sent, t, "c", "admin")
    second = team(api, a)
    from tests.test_organizations import accept, issue

    issue(api, second, "b")
    assert accept(api, b, sent[-1]).is_success
    bid, cid = profile(api, b)["id"], profile(api, c)["id"]
    mailed: list[tuple[str, str]] = []

    class Mail:
        def ownership(self, email: str, team_id: UUID) -> None:
            mailed.append((email, str(team_id)))

    state(api).invite_sender = Mail()
    r = api.delete(V + "/me", headers=a)
    assert r.status_code == 409 and r.json()["code"] == "ownership_required"
    teams = {v["organizationId"]: v["members"] for v in r.json()["teams"]}
    assert set(teams) == {org, second["X-Organization"]}
    assert [v["personId"] for v in teams[org]] == [cid, bid]
    transfer = {"organizationId": org, "action": "transfer", "personId": bid}
    delete = {"organizationId": second["X-Organization"], "action": "delete"}
    for decisions in (
        [transfer],
        [transfer, transfer],
        [transfer | {"personId": str(uuid4())}, delete],
        [transfer, delete, {"organizationId": str(uuid4()), "action": "delete"}],
    ):
        assert api.request(
            "DELETE", V + "/me", headers=a, json={"teams": decisions}
        ).status_code in (409, 404, 422)
        assert not mailed
        assert profile(api, t)["organization"]["role"] == "owner"
    r = api.request("DELETE", V + "/me", headers=a, json={"teams": [transfer, delete]})
    assert r.status_code == 202
    assert mailed == [("b@example.com", org)]
    assert db.get_one(Account, UUID(second["X-Organization"])).deleted_at
    assert api.get(V + "/me", headers=a).status_code == 401
    assert profile(api, b)["organization"]["role"] == "owner"
    assert db.scalar(
        select(AuditEvent).where(
            AuditEvent.account_id == UUID(org),
            AuditEvent.action == "organization.transferred",
            AuditEvent.target_id == UUID(bid),
        )
    )
    account_deletion.cancel_person(db, who)
    db.commit()
    assert profile(api, t)["organization"]["role"] == "viewer"
    assert profile(api, b)["organization"]["role"] == "owner"


def test_delete_requires_proof(api: TestClient) -> None:
    sub = uuid4().hex
    h = login(api, "a", subject=sub)
    named = signed("a", sub) | {"X-Organization": profile(api, h)["homeOrganizationId"]}
    assert api.delete(V + "/me", headers=named).status_code == 403


@pytest.mark.parametrize("reason", ["suspended", "rollback", "scim", "leave"])
def test_staff_recovery(api: TestClient, db: Session, sent: list[str], reason: str) -> None:
    a = home(api)
    who = UUID(profile(api, a)["id"])
    t = team(api, a)
    b = join(api, sent, t, "b", "admin")
    bid = UUID(profile(api, b)["id"])
    org = db.get_one(Account, UUID(t["X-Organization"]))
    if reason in ("suspended", "leave"):
        org.suspended_at = utcnow()
        db.commit()
    if reason == "scim":
        account_deletion.remove_involuntary(db, org.id, who)
        db.commit()
    elif reason == "leave":
        assert api.post(V + "/organization/leave", headers=t).is_success
    else:
        state(api).settings.organizations = reason != "rollback"
        assert api.delete(V + "/me", headers=a).is_success
        full_delete.finish_accounts(db, utcnow() + timedelta(days=8))
        db.commit()
        state(api).settings.organizations = True
    db.expire_all()
    assert org.owner_required and not org.deleted_at
    assert [
        m.role for m in db.scalars(select(Membership).where(Membership.account_id == org.id))
    ] == ["admin"]
    org.suspended_at = None
    db.commit()
    assert api.get(V + "/memberships", headers=b).is_success
    staff = uuid4()

    def assign(member: UUID, code: str) -> None:
        account_deletion.assign_owner(db, state(api).settings, org.id, member, staff, code)

    with pytest.raises(ConflictError):
        assign(bid, "")
    with pytest.raises(NotFoundError):
        assign(uuid4(), "recovery")
    assign(bid, "recovery")
    db.commit()
    assert not org.owner_required and profile(api, b)["organization"]["role"] == "owner"
    entry = db.scalars(
        select(AuditEvent).where(
            AuditEvent.account_id == org.id, AuditEvent.action == "organization.recovered"
        )
    ).one()
    assert (
        entry.actor_id == staff
        and entry.actor_kind == "staff"
        and entry.detail == {"reason": "recovery"}
    )
    with pytest.raises(ConflictError):
        assign(bid, "recovery")


def test_no_staff_override_while_off(api: TestClient, db: Session, sent: list[str]) -> None:
    a = home(api)
    t = team(api, a)
    b = join(api, sent, t, "b", "admin")
    org = UUID(t["X-Organization"])
    who = UUID(profile(api, t)["id"])
    bid = UUID(profile(api, b)["id"])
    account_deletion.remove_involuntary(db, org, who)
    db.commit()
    disabled = state(api).settings.model_copy(update={"organizations": False})
    with pytest.raises(ConflictError):
        account_deletion.assign_owner(db, disabled, org, bid, uuid4(), "recovery")


def test_demoted_principal_keeps_home(api: TestClient, db: Session, sent: list[str]) -> None:
    a = home(api)
    b = join(api, sent, a, "b", "owner")
    who = profile(api, a)["id"]
    assert api.patch(V + "/memberships/" + who, headers=b, json={"role": "viewer"}).is_success
    assert profile(api, b)["organization"]["kind"] == "team"
    assert api.delete(V + "/me", headers={"Authorization": a["Authorization"]}).status_code == 202
    assert not db.get_one(Account, UUID(a["X-Organization"])).deleted_at
