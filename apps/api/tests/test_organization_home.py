"""Home defaults, object ownership and account departures."""

from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models import Capture
from app.models.account import Account, Membership, Person
from app.models.base import utcnow
from app.models.scene import Scene
from app.services import account_deletion, place_retention
from app.services.errors import ConflictError
from tests.test_customer_scanning import BUNDLE, phone, start
from tests.test_organization_rules import place, signed
from tests.test_organizations import V, login, profile, team
from tests.test_organizations import api as api
from tests.test_organizations import sent as sent
from tests.test_team_exit import join, state


@pytest.fixture(autouse=True)
def rooms(api: TestClient) -> None:
    settings = state(api).settings
    settings.livekit_url = "ws://localhost"
    settings.livekit_api_secret = uuid4().hex
    settings.livekit_api_key = uuid4().hex


@pytest.mark.parametrize("role", ["owner", "viewer"])
def test_personal_default(api: TestClient, db: Session, sent: list[str], role: str) -> None:
    t = team(api, login(api, "a"))
    selected = join(api, sent, t, "b", role)
    h = phone({"Authorization": selected["Authorization"]})
    home = profile(api, selected)["homeOrganizationId"]
    status, made = start(api, h, str(uuid4()))
    assert status == 201
    assert str(db.get_one(Scene, UUID(str(made["sceneId"]))).owner_id) == home
    assert profile(api, h)["organization"]["id"] == home
    assert str(made["sceneId"]) not in api.get(V + "/scenes", headers=t).text
    profile(api, selected)
    paired = api.post(V + "/places/pairing", headers=h, json={"name": "Place"})
    assert paired.is_success
    assert str(db.get_one(Scene, UUID(paired.json()["placeId"])).owner_id) == home


@pytest.mark.parametrize(
    "step",
    [
        "pair",
        "start",
        "match",
        "history",
        "stop",
        "bundle",
        "capture",
        "stored",
        "progress",
        "viewer",
    ],
)
def test_named_visit(
    api: TestClient, db: Session, sent: list[str], step: str, request: pytest.FixtureRequest
) -> None:
    t = team(api, login(api, "a"))
    b = phone(join(api, sent, t, "b", "viewer" if step == "viewer" else "editor"))
    made = api.post(V + "/places/pairing", headers=t, json={"name": "Place"}).json()
    p = made["placeId"]
    plain = {k: v for k, v in b.items() if k != "X-Organization"}
    home = profile(api, b)["homeOrganizationId"]
    explicit = plain | {"X-Organization": home}
    profile(api, explicit)
    if step == "pair":
        assert api.post(
            V + "/places/pairing/redeem", headers=plain, json={"code": made["code"]}
        ).is_success
        return
    scan = str(uuid4())
    if step in ("start", "viewer"):
        assert start(api, explicit, scan, placeId=p)[0] == 404
        assert start(api, phone(login(api, "other")), scan, placeId=p)[0] == 404
        assert start(api, plain, scan, placeId=p)[0] == (403 if step == "viewer" else 201)
        return
    assert start(api, b, scan, placeId=p)[0] == 201
    profile(api, explicit)
    path = V + "/scenes/phone/" + scan
    if step == "match":
        assert api.post(path + "/match", json={}, headers=plain).is_success
    elif step == "stop":
        assert api.post(path + "/stop", headers=plain).is_success
    elif step == "progress":
        assert api.get(V + f"/scenes/{p}/scans/{scan}/progress", headers=plain).is_success
    elif step == "history":
        url = V + "/places/phone/history"
        assert scan not in api.post(url, json={}, headers=plain).text
        assert scan not in api.post(url, json={"scanIds": [scan]}, headers=explicit).text
        other = str(uuid4())
        assert start(api, b, other)[0] == 201
        offered = {"scanIds": [scan]}
        visits = api.post(url, json=offered, headers=plain).json()["scans"]
        assert [row["scanId"] for row in visits] == [scan]
        assert api.post(V + "/organization/leave", headers=b).is_success
        assert api.post(url, json=offered, headers=plain).json()["scans"] == []
    else:
        url = V + "/captures/bundles/" + scan
        assert api.put(url, json=BUNDLE, headers=explicit).status_code == 404
        r = api.put(url, json=BUNDLE, headers=b if step == "capture" else plain)
        assert r.is_success
        key = r.json()["id"]
        profile(api, explicit)
        assert str(db.get_one(Capture, UUID(key)).owner_id) == t["X-Organization"]
        assert api.get(V + "/captures/" + key, headers=plain).is_success
        assert api.get(V + "/captures/" + key, headers=explicit).status_code == 404

        if step in ("capture", "stored"):
            from typing import cast

            import boto3
            from fastapi import FastAPI

            from app.storage import get_storage
            from tests.conftest import WORKER_BUCKET
            from tests.test_phone_app_access import FILE
            from tests.test_stored_captures import WHOLE, ask

            storage = request.getfixturevalue("storage")
            cast(FastAPI, api.app).dependency_overrides[get_storage] = lambda: storage
            base = V + "/captures/" + key
            body = WHOLE if step == "stored" else b"abc"
            upload = api.put(
                base + "/bundle-upload", headers=plain, json=FILE | {"bytes": len(body)}
            )
            assert upload.is_success
            file = upload.json()
            parts = base + "/files/" + file["id"]
            assert api.post(parts + "/parts", headers=plain, json={"firstPartNumber": 1}).is_success
            etag = boto3.client("s3", region_name="us-east-1").upload_part(
                Bucket=WORKER_BUCKET,
                Key=file["storageKey"],
                UploadId=file["uploadId"],
                PartNumber=1,
                Body=body,
            )["ETag"]
            done = {"parts": [{"partNumber": 1, "etag": etag}]}
            assert api.post(parts + "/complete", headers=explicit, json=done).status_code == 404
            assert api.post(parts + "/complete", headers=plain, json=done).is_success
            if step == "stored":
                assert ask(api, explicit, key) == {}
                assert ask(api, phone(plain), key) == {}
                assert ask(api, plain, key) == {key: len(body)}
                assert api.post(V + "/organization/leave", headers=b).is_success
                assert ask(api, plain, key) == {}
            else:
                assert api.post(base + "/process-bundle", headers=plain).status_code == 202


@pytest.mark.parametrize("role", ["owner", "viewer"])
def test_shared_departure_off(api: TestClient, db: Session, sent: list[str], role: str) -> None:
    h = login(api, "a")
    me = profile(api, h)
    who = UUID(me["id"])
    p = place(db, me["homeOrganizationId"])
    b = join(api, sent, h, "b", role)
    s = state(api).settings
    s.organizations = False
    assert api.delete(V + "/me", headers=h).status_code == 202
    db.expire_all()
    org = db.get_one(Account, p.owner_id)
    assert not org.deleted_at and not p.deleted_at
    assert org.owner_required == (role == "viewer")
    assert not db.get(Membership, (org.id, who))
    assert db.get_one(Person, who).deleted_at
    assert api.get(V + "/me", headers=h).status_code == 401
    place_retention.purge(db, utcnow() + timedelta(days=9), write=True, settings=s)
    db.commit()
    s.organizations = True
    assert api.get(V + f"/scenes/{p.id}", headers=b).is_success


@pytest.mark.parametrize("kind", ["personal", "team"])
@pytest.mark.parametrize("phase", ["request", "purge", "finish"])
def test_shared_retention(
    api: TestClient, db: Session, sent: list[str], kind: str, phase: str
) -> None:
    h = login(api, "a")
    if kind == "team":
        h = team(api, h)
    join(api, sent, h, "b", "owner")
    org = db.get_one(Account, UUID(profile(api, h)["organization"]["id"]))
    if phase == "request":
        with pytest.raises(ConflictError):
            account_deletion.request(db, org.id)
        return
    # Seed a pending account from before the database guard.
    if phase == "purge":
        p = place(db, org.id)
        p.deleted_at = utcnow() - timedelta(days=9)
        db.flush()
    db.execute(text("ALTER TABLE accounts DISABLE TRIGGER guard_organization"))
    org.deleted_at = utcnow() - timedelta(days=9)
    db.flush()
    db.execute(text("ALTER TABLE accounts ENABLE TRIGGER guard_organization"))
    db.commit()
    counts = place_retention.purge(db, write=True)
    assert counts["places"] == 0 and counts["accounts"] == 0


def test_personal_phone_deletion(api: TestClient) -> None:
    sub = uuid4().hex
    h = login(api, "a", subject=sub)
    plain = signed("a", sub)
    named = plain | {"X-Organization": profile(api, h)["homeOrganizationId"]}
    assert api.delete(V + "/me", headers=named).status_code == 403
    assert api.delete(V + "/me", headers=plain).status_code == 202


def test_phone_decisions(api: TestClient, sent: list[str]) -> None:
    sub = uuid4().hex
    h = login(api, "a", subject=sub)
    join(api, sent, h, "b", "viewer")
    r = api.delete(V + "/me", headers=signed("a", sub))
    assert r.status_code == 403 and "web" in r.text
    r = api.delete(V + "/me", headers=h)
    assert r.status_code == 409 and "web" in r.text


def test_shared_home_binding(api: TestClient, sent: list[str]) -> None:
    h = login(api, "a")
    other = join(api, sent, h, "b", "viewer")
    settings = state(api).settings
    settings.organizations = False
    result = api.post(
        V + "/me/founder", headers=h, json={"operatorToken": settings.api_write_token}
    )
    assert result.status_code == 409
    settings.organizations = True
    assert profile(api, other)["organization"]["id"] == other["X-Organization"]
