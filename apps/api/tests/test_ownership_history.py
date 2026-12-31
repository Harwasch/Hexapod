from datetime import timedelta
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.models.account import (
    FOUNDER_ACCOUNT_ID,
    Membership,
    Person,
    PlaceShare,
)
from app.models.base import utcnow
from app.services import account_deletion, organizations, place_keys, place_retention
from app.services.errors import GoneError
from tests.test_organization_rules import actions, place
from tests.test_organizations import V, issue, login, profile, team
from tests.test_organizations import api as api
from tests.test_organizations import sent as sent
from tests.test_ownership_choices import home
from tests.test_team_exit import join, state


def test_only_active_owners_count(api: TestClient, sent: list[str]) -> None:
    a = home(api)
    t = team(api, a)
    b = join(api, sent, t, "b", "owner")
    assert api.delete(V + "/organization", headers=t).is_success
    assert api.delete(V + "/me", headers=a).is_success
    assert api.post(V + "/organization/cancel-deletion", headers=b).is_success
    assert api.post(V + "/organization/leave", headers=b).status_code == 409
    assert [m["email"] for m in api.get(V + "/memberships", headers=b).json()] == ["b@example.com"]


def test_founder_without_binding(api: TestClient, db: Session) -> None:
    s = state(api).settings
    s.founder_emails = "a@example.com"
    a = login(api, "a")
    who = UUID(profile(api, a)["id"])
    db.execute(
        delete(Membership).where(
            Membership.person_id == who, Membership.account_id == FOUNDER_ACCOUNT_ID
        )
    )
    db.commit()
    assert not api.get(V + "/me", headers=a).json()["founder"]
    assert not db.get(Membership, (FOUNDER_ACCOUNT_ID, who))
    assert organizations.sync(db, s, write=False) == 0


def test_owner_consent_is_atomic(api: TestClient, db: Session, sent: list[str]) -> None:
    a = home(api)
    t = team(api, a)
    b = join(api, sent, t, "b", "editor")
    who = UUID(profile(api, b)["id"])
    org = UUID(t["X-Organization"])
    decision = {"teams": [{"organizationId": str(org), "action": "transfer", "personId": str(who)}]}

    class Offline:
        def ownership(self, email: str, team_id: UUID) -> None:
            from app.services.errors import ConflictError

            raise ConflictError("Mail unavailable.")

    state(api).invite_sender = Offline()
    assert api.request("DELETE", V + "/me", headers=a, json=decision).status_code == 409
    assert profile(api, b)["organization"]["role"] == "editor"
    assert profile(api, t)["organization"]["role"] == "owner"
    assert "organization.transferred" not in actions(db, org)
    state(api).settings.customer_owned_teams = 0
    assert api.request("DELETE", V + "/me", headers=a, json=decision).status_code == 429


def test_personal_handover(api: TestClient, db: Session, sent: list[str]) -> None:
    a = home(api)
    b = join(api, sent, a, "b", "admin")
    who = profile(api, b)["id"]
    org = a["X-Organization"]
    p = place(db, org)
    assert api.delete(V + "/me", headers=a).json()["code"] == "ownership_required"
    decision = {"teams": [{"organizationId": org, "action": "transfer", "personId": who}]}
    del state(api).invite_sender
    assert api.request("DELETE", V + "/me", headers=a, json=decision).is_success
    db.expire_all()
    assert not p.deleted_at and str(p.owner_id) == org
    assert profile(api, b)["organization"]["kind"] == "team"


def test_old_key_without_principal(api: TestClient, db: Session) -> None:
    a = team(api, login(api, "a"))
    p = place(db, a["X-Organization"])
    key, _ = place_keys.issue(
        db, owner_id=p.owner_id, scene_id=p.id, label="previous", scopes=["place:view"]
    )
    db.commit()
    s = state(api).settings
    assert organizations.sync(db, s, write=False) == 1
    assert not key.revoked_at
    assert organizations.sync(db, s, write=True) == 1
    db.commit()
    assert key.revoked_at and not key.issued_by
    assert organizations.sync(db, s, write=False) == 0


def test_retention_activity(
    api: TestClient, db: Session, sent: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "organizations", True)
    a = team(api, login(api, "a"))
    p = place(db, a["X-Organization"])
    issue(api, a, "b")
    link = api.post(V + f"/places/{p.id}/links", headers=a, json={}).json()
    db.get_one(PlaceShare, UUID(link["id"])).expires_at = utcnow() - timedelta(days=1)
    db.commit()
    place_retention.purge(db, write=True)
    db.commit()
    assert "link.expired" in actions(db, p.owner_id)
    assert api.delete(V + "/organization", headers=a).is_success
    place_retention.purge(db, utcnow() + timedelta(days=8), write=True)
    db.commit()
    assert {"membership.removed", "invite.revoked", "organization.purged"} <= actions(
        db, p.owner_id
    )


def test_cancel_time_bound(api: TestClient, db: Session) -> None:
    a = home(api)
    person = db.get_one(Person, UUID(profile(api, a)["id"]))
    assert api.delete(V + "/me", headers=a).is_success
    db.refresh(person)
    person.deleted_at = utcnow() - timedelta(days=8)
    db.commit()
    with pytest.raises(GoneError):
        account_deletion.cancel_person(db, person.id)
