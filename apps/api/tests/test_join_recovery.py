from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Capture, CaptureKind
from app.models.account import FOUNDER_ACCOUNT_ID, Account, Membership
from app.models.base import utcnow
from app.models.scene import Scene
from app.services import consents, place_retention
from app.storage import S3Storage
from tests.test_organizations import V, profile, team
from tests.test_privacy import fresh
from tests.test_privacy import rights as rights
from tests.test_privacy import settings as settings
from tests.test_scan_lockdown import bearer


def test_home_choices(rights: TestClient, db: Session, settings: Settings) -> None:
    settings.openai_version = "first"
    settings.agent_write_token = uuid4().hex
    who = UUID(profile(rights, fresh(rights))["id"])
    db.add(Membership(account_id=FOUNDER_ACCOUNT_ID, person_id=who, role="editor"))
    place = Scene(owner_id=FOUNDER_ACCOUNT_ID, name="Garden", agent_enabled=True)
    db.add(place)
    db.flush()
    consents.decide(
        db, FOUNDER_ACCOUNT_ID, who, consents.PROVIDER, settings.provider_version, "web", True
    )
    consents.bind(db, settings, who, place.id)
    db.commit()
    path = V + f"/scenes/{place.id}/agent"
    auth = bearer(settings.agent_write_token)
    body = {"region": "one", "fingerprint": "two", "scan": None}
    assert rights.post(path + "/claim", headers=auth, json=body).status_code == 409
    assert not rights.get(path, headers=auth).json()["agentEnabled"]
    consents.decide(db, FOUNDER_ACCOUNT_ID, who, consents.OPENAI, "first", "web", True)
    db.commit()
    settings.openai_version = "second"
    assert rights.post(path + "/claim", headers=auth, json=body).status_code == 409
    settings.openai_version = "first"
    assert rights.post(path + "/claim", headers=auth, json=body).is_success


def test_pending_team(
    rights: TestClient, db: Session, storage: S3Storage, settings: Settings
) -> None:
    h = team(rights, fresh(rights))
    org = UUID(h["X-Organization"])
    room = Scene(owner_id=org, name="Garden")
    upload = Capture(owner_id=org, slug=uuid4().hex, name="Scan", kind=CaptureKind.VIDEO)
    db.add_all([upload, room])
    db.commit()
    key = f"captures/{upload.id}/source/movie.mp4"
    storage.put_object(key, b"recording", "video/mp4")
    assert rights.delete(V + "/organization", headers=h).is_success
    settings.data_export = False
    later = utcnow() + timedelta(days=9)
    assert not place_retention.purge(db, later, write=True, settings=settings)["places"]
    db.commit()
    assert storage.head_object(key)
    assert (
        place_retention.purge(db, later, write=True, stores=[storage], settings=settings)[
            "accounts"
        ]
        == 1
    )
    db.commit()
    assert not storage.head_object(key)


def test_restore_team(rights: TestClient, db: Session, settings: Settings) -> None:
    h = team(rights, fresh(rights))
    org = UUID(h["X-Organization"])
    assert rights.delete(V + "/organization", headers=h).is_success
    assert db.get_one(Account, org).sweep_requested
    settings.data_export = False
    assert rights.post(V + "/organization/cancel-deletion", headers=h).is_success
    db.expire_all()
    assert not db.get_one(Account, org).sweep_requested
    assert rights.delete(V + "/organization", headers=h).is_success
    db.expire_all()
    assert not db.get_one(Account, org).sweep_requested


def test_wait_for_relay(db: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    import smtplib
    from unittest.mock import MagicMock

    from sqlalchemy import select

    from app.models.privacy import Notice
    from app.services import account_deletion

    address = "notice@example.com"
    row = Notice(email=address, event="done")
    db.add(row)
    db.commit()
    clock = utcnow()
    monkeypatch.setattr(account_deletion, "utcnow", lambda: clock)
    relay = MagicMock()
    monkeypatch.setattr(smtplib, "SMTP_SSL", relay)
    send = relay.return_value.__enter__.return_value.send_message
    for fault in (
        None,
        ConnectionError(),
        smtplib.SMTPRecipientsRefused({address: (450, b"wait")}),
    ):
        if fault:
            settings.invite_smtp_host = "example.com"
            settings.invite_from = "sender@example.com"
            settings.public_web_base = "https://example.com"
        send.side_effect = fault
        for _ in range(9):
            assert account_deletion.deliver(db, settings)
            assert not account_deletion.deliver(db, settings)
            assert row.attempts == 0
            clock += timedelta(hours=1)
    send.side_effect = smtplib.SMTPRecipientsRefused({address: (550, b"refused")})
    assert account_deletion.deliver(db, settings)
    assert row.attempts == 1
    clock += timedelta(hours=1)
    send.side_effect = None
    assert account_deletion.deliver(db, settings)
    assert db.scalar(select(Notice)) is None


def test_activity_role_documentation() -> None:
    from pathlib import Path

    grants = Path("scripts/audit_roles.sql").read_text()
    assert "UPDATE (ip, user_agent) ON audit_events TO teloverse_retention" in grants
    guide = Path("scripts/audit_roles.md").read_text()
    assert "`ip`" in guide and "`user_agent`" in guide


def test_legacy_before_move(rights: TestClient, settings: Settings, db: Session) -> None:
    from app.models.privacy import AccountErasure
    from app.services import sign_in_erasure
    from tests.test_privacy import P, home

    h = fresh(rights)
    org = home(rights, h)
    assert rights.post(P, headers=h, json={"type": "delete"}).is_success
    ticket = db.get_one(AccountErasure, org)
    settings.auth_self_hosted = True
    assert isinstance(
        sign_in_erasure.for_person(db, settings, ticket.person_id), sign_in_erasure.Neon
    )
    ticket.subject = uuid4().hex
    db.flush()
    with pytest.raises(RuntimeError):
        sign_in_erasure.for_person(db, settings, ticket.person_id)
