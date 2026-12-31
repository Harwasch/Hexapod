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
