"""The request form, a visitor's video link and the operator inbox have distinct authority."""

from datetime import timedelta
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api import gate
from app.models.account import GUEST_ACCOUNT_ID, Account, AuditEvent
from app.models.base import utcnow
from app.models.scan_request import ScanRequest
from app.services import full_delete, place_retention
from app.storage import S3Storage, get_storage
from tests.test_organizations import V, accept, issue, login, profile, team
from tests.test_organizations import api as api
from tests.test_organizations import sent as sent
from tests.test_request_videos import FORM, deliver
from tests.test_scan_lockdown import bearer
from tests.test_scan_requests import URL

VIDEO = URL + "/video"


@pytest.fixture
def inbox(api: TestClient, storage: S3Storage) -> TestClient:
    api.app.dependency_overrides[get_storage] = lambda: storage  # type: ignore[attr-defined]
    return api


def test_customer_submission(
    inbox: TestClient, db: Session, storage: S3Storage, sent: list[str]
) -> None:
    first = login(inbox, "owner")
    other = first | {"X-Organization": profile(inbox, first)["organization"]["id"]}
    owner = team(inbox, first)
    org = UUID(owner["X-Organization"])
    for path in (URL, VIDEO, VIDEO + "/finish", VIDEO + "/status"):
        assert ("POST", path) in gate.CUSTOMER_ROUTES
    assert ("GET", URL) not in gate.CUSTOMER_ROUTES
    editor = login(inbox, "editor")
    viewer = login(inbox, "viewer")
    for name, h in (("editor", editor), ("viewer", viewer)):
        issue(inbox, owner, name, name)
        assert accept(inbox, h, sent[-1]).is_success
        h["X-Organization"] = owner["X-Organization"]
    assert inbox.get(URL, headers=owner).status_code == 403
    assert inbox.post(URL, headers=viewer, json=FORM).status_code == 403
    submitted = inbox.post(URL, headers=editor, json=FORM)
    assert submitted.status_code == 202
    link = {"token": submitted.json()["video"]}
    status = VIDEO + "/status"
    assert inbox.post(status, headers=other, json=link).status_code == 404
    assert inbox.post(status, headers=viewer, json=link).json() == {"received": False}
    for h, code in ((other, 404), (viewer, 403), (editor, 200)):
        assert inbox.post(VIDEO, headers=h, json=link | {"size": 5}).status_code == code
    payload = link | {"parts": deliver(db, storage, [b"small"])}
    for h, code in ((other, 404), (viewer, 403), (editor, 200)):
        assert inbox.post(VIDEO + "/finish", headers=h, json=payload).status_code == code
    assert inbox.post(status, json=link).json() == {"received": True}
    operator = bearer(inbox.app.state.settings.api_write_token)  # type: ignore[attr-defined]
    listed = inbox.get(URL, headers=operator).json()
    assert listed[0]["videoUrl"]
    row = db.scalars(select(ScanRequest)).one()
    events = list(db.scalars(select(AuditEvent).where(AuditEvent.target_id == row.id)))
    assert {e.action for e in events} == {
        "request.created",
        "request.video.started",
        "request.video.received",
        "request.viewed",
    }
    assert all(e.account_id == org and not e.detail for e in events)
    assert {e.actor_kind for e in events if e.action == "request.viewed"} == {"staff"}
    assert {e.actor_id for e in events if e.action != "request.viewed"} == {
        UUID(profile(inbox, editor)["id"])
    }
    assert link["token"] not in str(listed)


@pytest.mark.parametrize("state", ["suspended", "deleted"])
def test_request_access_stops(inbox: TestClient, db: Session, state: str) -> None:
    h = team(inbox, login(inbox, "a"))
    r = inbox.post(URL, headers=h, json=FORM)
    assert r.status_code == 202
    link = {"token": r.json()["video"]}
    assert inbox.post(VIDEO, json=link | {"size": 5}).is_success
    org = db.get_one(Account, UUID(h["X-Organization"]))
    setattr(org, state + "_at", utcnow())
    db.commit()
    attempts: list[tuple[str, dict[str, object]]] = [
        (VIDEO, {"size": 5}),
        (VIDEO + "/finish", {"parts": ["x"]}),
        (VIDEO + "/status", {}),
    ]
    for path, extra in attempts:
        assert inbox.post(path, json=link | extra).status_code == 404
    if state == "deleted":
        operator = bearer(inbox.app.state.settings.api_write_token)  # type: ignore[attr-defined]
        assert inbox.get(URL, headers=operator).json() == []


@pytest.mark.parametrize("complete", [False, True])
def test_request_erase(
    inbox: TestClient,
    db: Session,
    storage: S3Storage,
    complete: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "organizations", True)
    h = login(inbox, "a")
    org = UUID(profile(inbox, h)["organization"]["id"])
    link = {"token": inbox.post(URL, headers=h, json=FORM).json()["video"]}
    assert inbox.post(VIDEO, json=link | {"size": 5}).is_success
    if complete:
        assert inbox.post(
            VIDEO + "/finish", json=link | {"parts": deliver(db, storage, [b"small"])}
        ).is_success
    row = db.scalars(select(ScanRequest)).one()
    key = row.video_key
    assert key
    assert inbox.delete(V + "/me", headers=h).status_code == 202
    db.expire_all()
    later = utcnow() + timedelta(days=8)
    assert full_delete.finish_accounts(db, later) == 0
    place_retention.purge(db, later, write=True, stores=[storage])
    db.commit()
    assert not db.scalar(select(ScanRequest))
    assert storage.head_object(key) is None
    assert not storage._client.list_multipart_uploads(Bucket=storage.bucket).get("Uploads")
    assert db.scalar(
        select(AuditEvent.id).where(
            AuditEvent.action == "request.purged", AuditEvent.account_id == org
        )
    )
    assert inbox.post(VIDEO + "/status", json=link).status_code == 404


def test_legacy_submission(inbox: TestClient, db: Session) -> None:
    settings = inbox.app.state.settings  # type: ignore[attr-defined]
    h = login(inbox, "ada")
    settings.organizations = False
    assert inbox.post(URL, headers=h, json=FORM).status_code == 403
    assert inbox.post(URL, json=FORM).status_code == 202
    row = db.scalars(select(ScanRequest)).one()
    assert not db.scalar(select(AuditEvent.id).where(AuditEvent.target_id == row.id))
    assert inbox.delete(V + "/me", headers=h).is_success
    db.expire_all()
    assert full_delete.finish_accounts(db, utcnow() + timedelta(days=8)) == 1
    assert db.scalar(select(ScanRequest.id)) == row.id


def test_visitor_request(inbox: TestClient, db: Session) -> None:
    link = {"token": inbox.post(URL, json=FORM).json()["video"]}
    assert inbox.post(VIDEO, json=link | {"size": 5}).is_success
    row = db.scalars(select(ScanRequest)).one()
    assert set(
        db.scalars(
            select(AuditEvent.action).where(
                AuditEvent.account_id == GUEST_ACCOUNT_ID, AuditEvent.target_id == row.id
            )
        )
    ) == {"request.created", "request.video.started"}


def test_team_request_window(
    inbox: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from uuid import uuid4

    from app.config import get_settings
    from tests.test_organization_rules import signed

    monkeypatch.setattr(get_settings(), "organizations", True)
    sub = uuid4().hex
    h = team(inbox, login(inbox, "ada", subject=sub))
    owner = signed("ada", sub, auth_time=int(utcnow().timestamp())) | {
        "X-Organization": h["X-Organization"]
    }
    link = {"token": inbox.post(URL, headers=h, json=FORM).json()["video"]}
    path = V + "/organization"
    assert inbox.delete(path, headers=owner).is_success
    assert inbox.post(VIDEO + "/status", json=link).status_code == 404
    assert inbox.post(path + "/cancel-deletion", headers=owner).is_success
    assert inbox.post(VIDEO + "/status", json=link).is_success
    assert inbox.delete(path, headers=owner).is_success
    assert full_delete.finish_accounts(db, utcnow() + timedelta(days=6)) == 0
    assert full_delete.finish_accounts(db, utcnow() + timedelta(days=8)) == 1
    db.commit()
    assert not db.scalar(select(ScanRequest))


def test_request_owner_survives_link(inbox: TestClient, db: Session) -> None:
    from app.models.account import FOUNDER_ACCOUNT_ID

    h = login(inbox, "one")
    assert inbox.post(URL, headers=h, json=FORM).status_code == 202
    operator = inbox.app.state.settings.api_write_token  # type: ignore[attr-defined]
    assert inbox.post(V + "/me/founder", headers=h, json={"operatorToken": operator}).is_success
    row = db.scalars(select(ScanRequest)).one()
    assert row.owner_id == FOUNDER_ACCOUNT_ID
    assert db.scalar(
        select(AuditEvent.id).where(
            AuditEvent.action == "request.transferred", AuditEvent.target_id == row.id
        )
    )
