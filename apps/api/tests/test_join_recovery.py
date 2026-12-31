from datetime import timedelta
from uuid import UUID, uuid4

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
