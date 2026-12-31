from datetime import timedelta
from unittest.mock import Mock
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.models.account import (
    FOUNDER_ACCOUNT_ID,
    Account,
    Membership,
    Person,
    PlaceShare,
)
from app.models.base import utcnow
from app.services import account_deletion, organizations, place_keys, place_retention
from app.services.errors import GoneError
from app.services.invite_mail import Sender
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
    settings = state(api).settings
    original = settings.customer_owned_teams
    settings.customer_owned_teams = 0
    assert api.request("DELETE", V + "/me", headers=a, json=decision).status_code == 429
    assert profile(api, b)["organization"]["role"] == "editor"
    assert profile(api, t)["organization"]["role"] == "owner"
    assert "organization.transferred" not in actions(db, org)
    settings.customer_owned_teams = original
    assert api.request("DELETE", V + "/me", headers=a, json=decision).status_code == 202
    assert profile(api, b)["organization"]["role"] == "owner"
    assert api.get(V + "/me", headers=t).status_code == 401
    assert "organization.transferred" in actions(db, org)
    assert db.get_one(Membership, (org, who)).ownership_notice_id


def test_personal_handover(api: TestClient, db: Session, sent: list[str]) -> None:
    a = home(api)
    b = join(api, sent, a, "b", "admin")
    who = profile(api, b)["id"]
    org = a["X-Organization"]
    p = place(db, org)
    assert api.delete(V + "/me", headers=a).json()["code"] == "ownership_required"
    decision = {"teams": [{"organizationId": org, "action": "transfer", "personId": who}]}
    mail = Mock(spec=Sender)
    state(api).invite_sender = mail
    assert api.request("DELETE", V + "/me", headers=a, json=decision).is_success
    mail.ownership.assert_called_once_with("b@example.com", UUID(org))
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


def test_legacy_delete_surface(api: TestClient) -> None:
    from app.main import create_app
    from tests.test_organization_rules import signed

    app = create_app(state(api).settings.model_copy(update={"organizations": False}))
    app.dependency_overrides.update(api.app.dependency_overrides)  # type: ignore[attr-defined]
    with TestClient(app) as legacy:
        h = signed("previous")
        assert legacy.post(V + "/me/age", headers=h, json={"confirmed": True}).is_success
        spec = app.openapi()["paths"][V + "/me"]["delete"]
        assert "requestBody" not in spec
        assert (
            legacy.request("DELETE", V + "/me", headers=h, json={"unused": True}).status_code == 202
        )


def test_involuntary_direct_grants(api: TestClient, db: Session, sent: list[str]) -> None:
    from tests.test_organizations import accept

    a = team(api, login(api, "a"))
    b = join(api, sent, a, "b", "editor")
    who = UUID(profile(api, b)["id"])
    p = place(db, a["X-Organization"])
    direct = {"Authorization": b["Authorization"]}
    assert api.post(
        V + f"/places/{p.id}/shares", headers=a, json={"email": "b@example.com", "role": "viewer"}
    ).is_success
    issue(api, a, "b")
    account_deletion.remove_involuntary(db, p.owner_id, who)
    db.commit()
    assert api.get(V + f"/scenes/{p.id}", headers=direct).status_code == 404
    assert accept(api, direct, sent[-1]).status_code == 404


def test_bound_address_change(api: TestClient, db: Session) -> None:
    from uuid import uuid4

    from tests.test_organization_rules import signed

    sub = uuid4().hex
    a = login(api, "a")
    b = login(api, "b", subject=sub)
    p = place(db, profile(api, a)["organization"]["id"])
    assert api.post(
        V + f"/places/{p.id}/shares", headers=a, json={"email": "b@example.com", "role": "viewer"}
    ).is_success
    assert api.get(V + f"/scenes/{p.id}", headers=b).is_success
    assert api.get(V + f"/scenes/{p.id}", headers=signed("changed", sub)).status_code == 404


def test_protected_founder(api: TestClient) -> None:
    state(api).settings.founder_emails = "one@example.com"
    h = login(api, "one")
    assert api.delete(V + "/me", headers=h).status_code == 403


def test_already_closing(api: TestClient, db: Session, sent: list[str]) -> None:
    a = home(api)
    t = team(api, a)
    join(api, sent, t, "b", "admin")
    org = UUID(t["X-Organization"])
    assert api.delete(V + "/organization", headers=t).is_success
    before = db.get_one(Account, org).deleted_at
    assert api.delete(V + "/me", headers=a).status_code == 202
    assert db.get_one(Account, org, populate_existing=True).deleted_at == before


def test_departure_is_atomic(api: TestClient, db: Session, sent: list[str]) -> None:
    state(api).settings.founder_emails = "a@example.com"
    a = login(api, "a")
    who = UUID(profile(api, a)["id"])
    join(api, sent, a, "b", "owner")
    assert api.post(V + "/organization/leave", headers=a).is_success
    assert db.get_one(Person, who).legacy_account_id not in (FOUNDER_ACCOUNT_ID, None)


def test_rollback_deletion_with_team(api: TestClient, db: Session) -> None:
    settings = state(api).settings
    a = home(api)
    t = team(api, a)
    who = UUID(profile(api, t)["id"])
    settings.organizations = False
    assert api.delete(V + "/me", headers=a).status_code == 202
    settings.organizations = True
    assert api.get(V + "/me", headers=t).status_code == 401
    assert db.get_one(Person, who).deleted_at
