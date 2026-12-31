"""Cross-service handovers and reconciliation."""

from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models.account import Account, Membership
from app.models.base import utcnow
from app.services import invite_mail, organizations, place_keys, retention_schedule
from tests.test_organization_rules import place
from tests.test_organizations import api as api
from tests.test_organizations import login, profile
from tests.test_team_exit import state


@pytest.mark.parametrize("enabled", [False, True])
def test_reconcile_erased_issuer(api: TestClient, db: Session, enabled: bool) -> None:
    owner = UUID(profile(api, login(api, "owner"))["homeOrganizationId"])
    other = profile(api, login(api, "member"))
    person = UUID(other["id"])
    db.add(Membership(account_id=owner, person_id=person, role="admin"))
    scene = place(db, owner)
    row, _ = place_keys.issue(
        db, owner_id=owner, scene_id=scene.id, label="test", scopes=["place:view"]
    )
    row.issued_by = person
    home = db.get_one(Account, UUID(other["homeOrganizationId"]))
    home.principal_id = home.email = None
    home.deleted_at = utcnow()
    db.commit()
    settings = state(api).settings
    settings.organizations = enabled
    organizations.sync(db, settings, write=True)
    db.commit()
    db.refresh(row)
    assert row.revoked_at


def test_owner_mail_sweep(api: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    profile_row = profile(api, login(api, "owner"))
    home = UUID(profile_row["homeOrganizationId"])
    m = db.get_one(Membership, (home, UUID(profile_row["id"])))
    m.ownership_notice_id = uuid4()
    db.commit()
    settings = state(api).settings
    sender = Mock()
    monkeypatch.setattr(retention_schedule, "get_settings", lambda: settings)
    monkeypatch.setattr(invite_mail, "configured", lambda _: sender)
    settings.organizations = False
    retention_schedule.sweep(db, [], write=True)
    sender.ownership.assert_not_called()
    settings.organizations = True
    retention_schedule.sweep(db, [], write=True)
    retention_schedule.sweep(db, [], write=True)
    sender.ownership.assert_called_once_with("owner@example.com", home)
    db.refresh(m)
    assert m.ownership_notice_id is None


def test_activity_labels(api: TestClient, db: Session) -> None:
    from datetime import timedelta

    from app.models.account import AuditEvent, OrganizationInvite, PlaceShare
    from tests.test_organizations import V

    h = login(api, "reader")
    who = profile(api, h)
    home = UUID(who["homeOrganizationId"])
    other_headers = login(api, "other")
    other = profile(api, other_headers)
    person = UUID(who["id"])
    scene = place(db, home)
    invite = OrganizationInvite(
        account_id=home,
        invited_by=person,
        email="invited@example.com",
        role="editor",
        token_hash=uuid4().hex,
        expires_at=utcnow() + timedelta(days=1),
    )
    share = PlaceShare(
        account_id=home, scene_id=scene.id, email="recipient@example.com", role="viewer"
    )
    db.add_all([invite, share])
    db.flush()
    for action, key in [
        ("invite.sent", invite.id),
        ("share.granted", share.id),
        ("membership.role", person),
    ]:
        for org in (home, UUID(other["homeOrganizationId"])):
            db.add(
                AuditEvent(
                    account_id=org,
                    actor_id=person,
                    actor_kind="person",
                    action=action,
                    target_id=key,
                )
            )
    db.commit()
    for path in ["/activity", "/activity.csv"]:
        own = api.get(V + path + "?labels=true", headers=h).text
        foreign = api.get(V + path + "?labels=true", headers=other_headers).text
        for label in ["reader@example.com", "invited@example.com", "recipient@example.com"]:
            assert label in own and label not in foreign
        assert invite.token_hash not in own
    db.delete(share)
    db.delete(invite)
    db.commit()
    rows = api.get(V + "/activity?labels=true", headers=h).json()
    assert all(
        row.get("actorName") == "reader@example.com"
        for row in rows
        if row["action"] == "invite.sent"
    )
    assert "recipient@example.com" not in str(rows) and "invited@example.com" not in str(rows)


def test_activity_rechecks_role(api: TestClient, db: Session) -> None:
    from app.api.gate import Caller
    from app.api.v1.organizations import activity_rows, events
    from app.models.account import AuditEvent
    from app.services.errors import NotFoundError
    from tests.test_organizations import V

    h = login(api, "reader")
    who = profile(api, h)
    home, person = UUID(who["homeOrganizationId"]), UUID(who["id"])
    db.add(
        AuditEvent(
            account_id=home,
            actor_id=person,
            actor_kind="person",
            action="person.updated",
            target_id=person,
        )
    )
    db.get_one(Account, home).suspended_at = utcnow()
    db.commit()
    assert "reader@example.com" in api.get(V + "/activity?labels=true", headers=h).text
    assert "reader@example.com" in api.get(V + "/activity.csv?labels=true", headers=h).text
    caller = Caller("customer", home, person_id=person, role="owner")
    stmt = events(caller, None, None, None, None, None)
    db.get_one(Membership, (home, person)).role = "viewer"
    db.commit()
    with pytest.raises(NotFoundError):
        list(activity_rows(db, caller, stmt, True))
