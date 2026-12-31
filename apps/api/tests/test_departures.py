"""Organization lifecycle after ordinary, involuntary and legacy departures."""

from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.account import (
    FOUNDER_ACCOUNT_ID,
    Account,
    AuditEvent,
    Membership,
    OrganizationInvite,
    Person,
    PlaceKey,
)
from app.models.base import utcnow
from app.services import account_deletion as deletion
from app.services import full_delete, place_retention
from app.services.errors import ConflictError
from tests.test_organization_rules import place
from tests.test_organizations import V, issue, login, profile, team
from tests.test_organizations import api as api
from tests.test_organizations import sent as sent
from tests.test_ownership_choices import home
from tests.test_team_exit import join, state


@pytest.mark.parametrize("other", [False, True])
def test_suspended_home(api: TestClient, db: Session, sent: list[str], other: bool) -> None:
    a = home(api)
    if other:
        join(api, sent, a, "b", "owner")
    org = db.get_one(Account, UUID(a["X-Organization"]))
    org.suspended_at = utcnow()
    db.commit()
    assert api.post(V + "/organization/leave", headers=a).status_code == 403
    db.refresh(org)
    assert org.principal_id and org.suspended_at and org.kind == "personal"


@pytest.mark.parametrize("suspend", [True, False])
def test_personal_cancel(api: TestClient, db: Session, suspend: bool) -> None:
    a = home(api)
    who = UUID(profile(api, a)["id"])
    org = db.get_one(Account, UUID(a["X-Organization"]))
    current, prior = place(db, org.id), place(db, org.id)
    prior.deleted_at = utcnow() - timedelta(days=1)
    if suspend:
        org.suspended_at = utcnow()
    db.commit()
    assert api.delete(V + "/me", headers=a).status_code == 202
    db.expire_all()
    assert current.deleted_at == org.deleted_at and current.deleted_at
    db.info["audit"] = {"actor_kind": "system"}
    deletion.cancel_person(db, who)
    db.commit()
    assert not org.deleted_at and bool(org.suspended_at) == suspend
    assert not current.deleted_at and prior.deleted_at
    assert db.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "person.restored", AuditEvent.target_id == who
        )
    )
    if suspend:
        assert api.post(V + "/organizations", headers=a, json={"name": "Team"}).status_code == 403


@pytest.mark.parametrize(
    "path",
    [
        "suspended",
        "leave",
        "rollback",
        "involuntary",
        "admin_leave",
        "admin_delete",
        "nightly",
        "nightly_off",
        "nightly_deleted",
    ],
)
def test_empty_team(api: TestClient, db: Session, sent: list[str], path: str) -> None:
    a = home(api)
    who = UUID(profile(api, a)["id"])
    t = team(api, a)
    org = db.get_one(Account, UUID(t["X-Organization"]))
    p = place(db, org.id)
    db.info["audit"] = {"actor_kind": "system"}
    if path in ("suspended", "leave"):
        org.suspended_at = utcnow()
        db.commit()
        if path == "leave":
            assert api.post(V + "/organization/leave", headers=t).status_code == 204
        else:
            assert api.delete(V + "/me", headers=a).status_code == 202
    elif path == "rollback":
        state(api).settings.organizations = False
        db.info["audit"] = None
        assert api.delete(V + "/me", headers=a).status_code == 202
        full_delete.finish_accounts(db, utcnow() + timedelta(days=8))
    elif path.startswith("nightly"):
        if path == "nightly_deleted":
            db.get_one(Person, who).deleted_at = utcnow()
        else:
            db.delete(db.get_one(Membership, (org.id, who)))
        db.commit()
        if path == "nightly_off":
            db.info["audit"] = None
        place_retention.purge(db, write=False)
        assert not org.deleted_at
        place_retention.purge(db, write=True)
        if path == "nightly_off":
            assert not org.deleted_at
            return
    elif path.startswith("admin"):
        b = join(api, sent, t, "b", "admin")
        bh = b | {"X-Organization": profile(api, b)["homeOrganizationId"]}
        deletion.remove_involuntary(db, org.id, who)
        db.commit()
        assert org.owner_required and not org.deleted_at
        assert db.scalar(
            select(AuditEvent).where(
                AuditEvent.account_id == org.id, AuditEvent.action == "organization.owner_required"
            )
        )
        if path == "admin_leave":
            assert api.post(V + "/organization/leave", headers=b).status_code == 204
        else:
            assert api.delete(V + "/me", headers=bh).status_code == 202
    else:
        deletion.remove_involuntary(db, org.id, who)
    db.commit()
    db.expire_all()
    assert org.deleted_at and not org.owner_required
    assert p.deleted_at == org.deleted_at
    scheduled = org.deleted_at
    place_retention.purge(db, scheduled + timedelta(days=6), write=True)
    assert org.deleted_at == scheduled and db.get(type(p), p.id) is not None
    place_retention.purge(db, scheduled + timedelta(days=8), write=True)
    assert org.name == "Deleted"


@pytest.mark.parametrize("role", ["viewer", "editor", "admin", "owner"])
def test_restored_membership(api: TestClient, db: Session, sent: list[str], role: str) -> None:
    a = home(api)
    who = UUID(profile(api, a)["id"])
    t = team(api, login(api, "b"))
    issue(api, t, "a", role)
    from tests.test_organizations import accept

    assert accept(api, a, sent[-1]).is_success
    assert api.delete(V + "/me", headers=a).status_code == 202
    deletion.cancel_person(db, who)
    db.commit()
    assert db.get_one(Membership, (UUID(t["X-Organization"]), who)).role == (
        "viewer" if role == "owner" else role
    )


@pytest.mark.parametrize("method", ["staff", "scim", "delete", "home"])
def test_issued_grants(api: TestClient, db: Session, sent: list[str], method: str) -> None:
    a = home(api)
    who = UUID(profile(api, a)["id"])
    t = a if method == "home" else team(api, a)
    if method != "home":
        join(api, sent, t, "b", "owner")
    org = UUID(t["X-Organization"])
    p = place(db, org)
    invite = UUID(issue(api, t, "c"))
    key = api.post(
        V + f"/places/{p.id}/keys", headers=t, json={"label": "camera", "scopes": ["place:view"]}
    ).json()
    db.info["audit"] = {"actor_kind": "system"}
    if method == "staff":
        deletion.request_involuntary(
            db, state(api).settings, who, staff=uuid4(), reason="suspension"
        )
    elif method == "scim":
        deletion.remove_involuntary(db, org, who)
    else:
        assert api.delete(V + "/me", headers=a).status_code == 202
    db.commit()
    assert not db.get_one(Account, org).owner_required
    assert db.get_one(PlaceKey, UUID(key["id"])).revoked_at
    assert not db.get(OrganizationInvite, invite)
    assert {"invite.revoked", "key.revoked"} <= set(
        db.scalars(select(AuditEvent.action).where(AuditEvent.account_id == org))
    )


def test_staff_shared_home(api: TestClient, db: Session, sent: list[str]) -> None:
    a = home(api)
    who = UUID(profile(api, a)["id"])
    join(api, sent, a, "b", "admin")
    org = UUID(a["X-Organization"])
    staff = uuid4()
    for invalid in ("", "free text"):
        with pytest.raises(ConflictError):
            deletion.request_involuntary(db, state(api).settings, who, staff=staff, reason=invalid)
    deletion.request_involuntary(db, state(api).settings, who, staff=staff, reason="scim")
    db.commit()
    old = db.get_one(Account, org)
    assert old.kind == "team" and old.owner_required and not old.deleted_at and not old.principal_id
    assert db.scalar(
        select(AuditEvent).where(
            AuditEvent.action == "organization.converted", AuditEvent.account_id == org
        )
    )
    event = db.scalars(
        select(AuditEvent).where(AuditEvent.action == "person.deleted", AuditEvent.target_id == who)
    ).one()
    assert (
        event.actor_id == staff
        and event.actor_kind == "staff"
        and event.detail == {"reason": "scim"}
    )


@pytest.mark.parametrize("action", ["delete", "suspended_delete", "leave"])
def test_founder_transfer_first(api: TestClient, db: Session, action: str) -> None:
    a = home(api)
    org = db.get_one(Account, FOUNDER_ACCOUNT_ID)
    s = state(api).settings
    s.founder_emails = "a@example.com"
    h = a | {"X-Organization": str(org.id)}
    assert profile(api, h)["organization"]["role"] == "owner"
    if action != "delete":
        org.suspended_at = utcnow()
        db.commit()
    try:
        if action == "leave":
            assert api.post(V + "/organization/leave", headers=h).status_code == 409
        else:
            assert api.delete(V + "/me", headers=a).status_code == 409
        assert profile(api, h)["organization"]["role"] == "owner"
    finally:
        org.suspended_at = None
        db.commit()


@pytest.mark.parametrize("exit_kind", ["handover", "voluntary", "suspension", "scim"])
def test_owner_invariant(api: TestClient, db: Session, sent: list[str], exit_kind: str) -> None:
    a = home(api)
    owner = UUID(profile(api, a)["id"])
    t = team(api, a)
    org = db.get_one(Account, UUID(t["X-Organization"]))
    admin = UUID(profile(api, join(api, sent, t, "b", "admin"))["id"])
    if exit_kind == "scim":
        deletion.remove_involuntary(db, org.id, owner)
        db.commit()
    elif exit_kind == "suspension":
        org.suspended_at = utcnow()
        db.commit()
        assert api.post(V + "/organization/leave", headers=t).is_success
    elif exit_kind == "handover":
        assert api.post(
            V + "/organization/transfer", headers=t, json={"personId": str(admin)}
        ).is_success
    else:
        assert api.post(V + "/organization/leave", headers=t).status_code == 409
        assert api.delete(V + "/me", headers=a).status_code == 409
    db.expire_all()
    live_owners = list(
        db.scalars(
            select(Membership.person_id)
            .join(Person)
            .where(
                Membership.account_id == org.id,
                Membership.role == "owner",
                Person.deleted_at.is_(None),
            )
        )
    )
    assert not org.deleted_at
    if exit_kind in ("scim", "suspension"):
        assert not live_owners and org.owner_required
    else:
        assert (
            live_owners == [admin if exit_kind == "handover" else owner] and not org.owner_required
        )


def test_preserve_suspended_home(api: TestClient, db: Session, sent: list[str]) -> None:
    a = home(api)
    who = UUID(profile(api, a)["id"])
    join(api, sent, a, "b", "admin")
    org = db.get_one(Account, UUID(a["X-Organization"]))
    org.suspended_at = utcnow()
    db.commit()
    assert api.delete(V + "/me", headers=a).status_code == 202
    db.expire_all()
    deletion.cancel_person(db, who)
    db.commit()
    assert org.suspended_at and org.kind == "team" and org.owner_required
    new_home = db.get_one(Person, who).legacy_account_id
    assert new_home and new_home != org.id
    assert db.get_one(Account, new_home).suspended_at == org.suspended_at


def test_closing_team_cancel(api: TestClient, db: Session, sent: list[str]) -> None:
    a = home(api)
    who = UUID(profile(api, a)["id"])
    t = team(api, a)
    b = join(api, sent, t, "b", "owner")
    assert api.delete(V + "/organization", headers=t).status_code == 202
    assert api.delete(V + "/me", headers=a).status_code == 202
    assert api.post(V + "/organization/cancel-deletion", headers=b).is_success
    deletion.cancel_person(db, who)
    db.commit()
    assert profile(api, t)["organization"]["role"] == "viewer"


def test_pending_legacy_invitation(api: TestClient, db: Session, sent: list[str]) -> None:
    """A team scheduled by an older writer may still have invitations to sweep."""
    t = team(api, login(api, "a"))
    invitation = UUID(issue(api, t, "b"))
    org = db.get_one(Account, UUID(t["X-Organization"]))
    org.deleted_at = utcnow() - timedelta(days=8)
    db.commit()
    db.info["audit"] = {"actor_kind": "system"}
    assert full_delete.finish_accounts(db) == 1
    assert not db.get(OrganizationInvite, invitation)
    assert db.scalar(
        select(AuditEvent).where(
            AuditEvent.account_id == org.id,
            AuditEvent.action == "invite.revoked",
            AuditEvent.target_id == invitation,
        )
    )


def test_staff_suspended_home(api: TestClient, db: Session, sent: list[str]) -> None:
    a = home(api)
    who = UUID(profile(api, a)["id"])
    join(api, sent, a, "b", "admin")
    old = db.get_one(Account, UUID(a["X-Organization"]))
    old.suspended_at = utcnow()
    db.commit()
    deletion.request_involuntary(db, state(api).settings, who, staff=uuid4(), reason="suspension")
    db.commit()
    deletion.cancel_person(db, who)
    db.commit()
    new = db.get_one(Person, who).legacy_account_id
    assert new and old.suspended_at and db.get_one(Account, new).suspended_at == old.suspended_at
