"""Invitation and place mail share a relay and a delivery budget."""

import smtplib
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.account import Account, InviteDelivery, OrganizationInvite, PlaceShare
from app.services import place_keys
from app.services.errors import ConflictError
from tests.test_organization_rules import place
from tests.test_organizations import V, accept, issue, login, profile
from tests.test_organizations import api as api
from tests.test_team_exit import state


@pytest.fixture
def relay(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    settings = state(api).settings
    settings.invite_smtp_host = "example.com"
    settings.invite_from = "sender@example.com"
    settings.public_web_base = "https://example.com"
    smtp = MagicMock()
    monkeypatch.setattr(smtplib, "SMTP_SSL", smtp)
    return smtp


def test_committed_at_handoff(api: TestClient, db: Session) -> None:
    owner = login(api, "a")
    org = UUID(profile(api, owner)["organization"]["id"])
    received = []

    class Relay:
        def send(self, email: str, secret: str) -> None:
            received.append(secret)
            assert db.scalar(
                select(OrganizationInvite).filter_by(token_hash=place_keys.digest(secret))
            )
            assert db.scalar(select(InviteDelivery).filter_by(account_id=org))
            db.get_one(Account, org, with_for_update={"nowait": True})
            db.commit()
            raise ConflictError("Delivery uncertain.")

    state(api).invite_sender = Relay()
    response = api.post(
        V + "/invites", headers=owner, json={"email": "b@example.com", "role": "viewer"}
    )
    assert response.status_code == 409 and response.json()["code"] == "delivery_unknown"
    assert accept(api, login(api, "b"), received[0]).is_success


@pytest.mark.parametrize("fault", ["unconfigured", "connect", "recipient", "data"])
def test_refusal_counts(api: TestClient, db: Session, relay: MagicMock, fault: str) -> None:
    owner = login(api, "a")
    settings = state(api).settings
    settings.invite_sender_per_day = 2
    invite = issue(api, owner, "b")
    send = relay.return_value.__enter__.return_value.send_message
    first = send.call_args.args[0].get_content().strip().split("=")[-1]
    if fault == "unconfigured":
        settings.invite_smtp_host = None
    elif fault == "connect":
        relay.side_effect = ConnectionRefusedError()
    elif fault == "recipient":
        send.side_effect = smtplib.SMTPRecipientsRefused({"b@example.com": (550, b"")})
    else:
        send.side_effect = smtplib.SMTPDataError(554, b"")
    path = V + f"/invites/{invite}/resend"
    assert api.post(path, headers=owner).status_code == 409
    assert api.post(path, headers=owner).status_code == 429
    assert accept(api, login(api, "b"), first).is_success
    settings.invite_sender_per_day = 3
    result = api.post(
        V + "/invites", headers=owner, json={"email": "b@example.com", "role": "viewer"}
    )
    assert result.status_code == 409 and result.json()["code"] == "delivery_refused"
    assert api.get(V + "/invites", headers=owner).json() == []
    assert len(db.scalars(select(InviteDelivery)).all()) == 3


@pytest.mark.parametrize("use_first", [True, False])
def test_resend_until_acceptance(api: TestClient, relay: MagicMock, use_first: bool) -> None:
    owner = login(api, "a")
    invite = issue(api, owner, "b")
    send = relay.return_value.__enter__.return_value.send_message
    send.side_effect = TimeoutError()
    response = api.post(V + f"/invites/{invite}/resend", headers=owner)
    assert response.status_code == 409
    letters = [call.args[0].get_content().strip().split("=")[-1] for call in send.call_args_list]
    member = login(api, "b")
    assert accept(api, member, letters[0 if use_first else 1]).is_success
    assert accept(api, member, letters[1 if use_first else 0]).status_code == 404
    assert response.json()["code"] == "delivery_unknown"
    log = api.get(V + "/activity", headers=owner).json()
    assert str(log).count("invite.sent") == 2


@pytest.mark.parametrize("outcome", ["sent", "unknown", "refused", "unconfigured"])
def test_share_mail(api: TestClient, db: Session, relay: MagicMock, outcome: str) -> None:
    owner = login(api, "a")
    org = UUID(profile(api, owner)["organization"]["id"])
    scene = place(db, org)
    path = V + f"/places/{scene.id}/shares"
    settings = state(api).settings
    settings.invite_address_per_day = 1
    if outcome == "unconfigured":
        settings.invite_smtp_host = None

    def deliver(message: object) -> None:
        assert db.scalar(select(PlaceShare).filter_by(scene_id=scene.id))
        db.get_one(Account, org, with_for_update={"nowait": True})
        db.commit()
        if outcome == "unknown":
            raise TimeoutError()
        if outcome == "refused":
            raise smtplib.SMTPRecipientsRefused({"b@example.com": (550, b"")})

    send = relay.return_value.__enter__.return_value.send_message
    send.side_effect = deliver
    data = {"email": "b@example.com", "role": "viewer"}
    response = api.post(path, headers=owner, json=data)
    if outcome == "refused":
        assert response.status_code == 409 and api.get(path, headers=owner).json() == []
    else:
        assert response.status_code == 200 and response.json()["delivery"] == outcome
        person = login(api, "b")
        assert api.get(V + f"/scenes/{scene.id}", headers=person).is_success
        assert str(scene.id) not in api.get(V + "/scenes", headers=person).text
    if outcome == "unconfigured":
        send.assert_not_called()
    else:
        letter = send.call_args.args[0]
        assert letter["To"] == data["email"]
        assert letter.get_content().strip().endswith(f"https://example.com/scene.html#{scene.id}")
        assert api.post(V + "/invites", headers=owner, json=data).status_code == 429


def test_mail_login(api: TestClient, relay: MagicMock, caplog: pytest.LogCaptureFixture) -> None:
    owner = login(api, "a")
    settings = state(api).settings
    session = relay.return_value.__enter__.return_value
    issue(api, owner, "b")
    session.login.assert_not_called()
    settings.invite_smtp_user = "mailer"
    settings.invite_smtp_password = SecretStr("mail-secret")
    session.reset_mock()
    issue(api, owner, "c")
    assert [call[0] for call in session.method_calls] == ["login", "send_message"]
    session.login.assert_called_once_with("mailer", "mail-secret")
    session.reset_mock()
    session.login.side_effect = smtplib.SMTPAuthenticationError(535, b"mail-secret")
    body = {"email": "d@example.com", "role": "viewer"}
    refused = api.post(V + "/invites", headers=owner, json=body)
    assert refused.status_code == 409 and refused.json()["code"] == "delivery_refused"
    # Half a login is a mistake in the settings, not a service without one.
    session.login.side_effect = None
    settings.invite_smtp_password = None
    assert api.post(V + "/invites", headers=owner, json=body).json()["code"] == "delivery_refused"
    session.send_message.assert_not_called()
    assert "mail-secret" not in refused.text + caplog.text + repr(settings)
