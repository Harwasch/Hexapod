import secrets
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import Mock
from uuid import UUID

import jwt
from fastapi.testclient import TestClient
from pytest import MonkeyPatch
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.api.deps import _db
from app.api.v1 import tapo
from app.api.v1.scenes import scene
from app.config import get_settings
from app.main import create_app
from app.models.base import utcnow
from app.models.scene import PlacePairing, Scene, Sensor, TapoBridge
from app.services import phone_key
from app.services.ratelimit import PHONE_KEY


def bearer(value: str) -> dict[str, str]:
    return {"Authorization": "Bearer " + value}


def test_bridge_traffic_is_independent_of_the_phone_key_budget(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    settings = get_settings()
    phone = secrets.token_urlsafe(32).lower()
    monkeypatch.setattr(settings, "livekit_api_key", secrets.token_hex())
    monkeypatch.setattr(settings, "livekit_api_secret", secrets.token_hex())
    monkeypatch.setattr(settings, "livekit_url", "ws://127.0.0.1:1")
    monkeypatch.setattr(
        settings,
        "api_phone_app_key_hash",
        phone_key.hash_key(phone, salt=secrets.token_bytes(), iterations=1000),
    )
    sid = client.post("/api/v1/scenes", json={"name": "Simulated"}).json()["id"]
    code = client.post(f"/api/v1/scenes/{sid}/tapo").json()["code"]
    # A phone and bridge may share a public address. Even a depleted phone
    # bucket must allow pairing, all three publishers and two-second leases.
    api = "/api/v1/tapo/"
    check = "/api/v1/phone/check"
    assert client.post(check, headers=bearer(phone)).status_code == 204
    wrong = bearer(secrets.token_hex())
    for _ in range(PHONE_KEY.burst):
        assert client.post(check, headers=wrong).status_code == 401
    assert client.post(check, headers=wrong).status_code == 429
    # Matching the length never authorizes a code or a token.
    assert (
        client.post(api + "exchange", headers=bearer(secrets.token_urlsafe(24))).status_code == 401
    )
    for action in ("lease", "publish"):
        assert client.post(api + action, headers=bearer(phone)).status_code == 401
    exchange = client.post(api + "exchange", headers=bearer(code))
    assert exchange.status_code == 200
    bridge = bearer(exchange.json()["token"])
    for _ in range(3):
        assert client.post(api + "publish", headers=bridge).status_code == 200
    for _ in range(PHONE_KEY.burst + 1):
        assert client.post(api + "lease", headers=bridge).status_code == 204


def test_tapo_scope(client: TestClient, db: Session, monkeypatch: MonkeyPatch) -> None:
    settings = get_settings()
    secret = secrets.token_hex()
    monkeypatch.setattr(settings, "livekit_api_key", secrets.token_hex())
    monkeypatch.setattr(settings, "livekit_api_secret", secret)
    monkeypatch.setattr(settings, "livekit_url", "ws://127.0.0.1:1")
    root = "/api/v1/scenes"
    sid, other = [client.post(root, json={"name": "Simulated"}).json()["id"] for _ in range(2)]
    path = root + "/" + sid
    manage = path + "/tapo"
    api = "/api/v1/tapo/"
    operator = secrets.token_hex()
    monkeypatch.setattr(settings, "api_write_token", operator)
    auth = bearer(operator)
    first = client.post(manage, headers=auth).json()["code"]
    row = db.scalars(select(PlacePairing).where(PlacePairing.scene_id == UUID(sid))).one()
    assert row.kind == "bridge" and row.code_hash == tapo.digest(first)
    assert len(first) == 32 and db.get(TapoBridge, UUID(sid)) is None
    row.expires_at = utcnow() - timedelta(seconds=1)
    db.commit()
    assert client.post(api + "exchange", headers=bearer(first)).status_code == 401
    result = client.post(manage, headers=auth)
    assert result.headers["cache-control"] == "no-store"
    code = bearer(result.json()["code"])
    token = client.post(api + "exchange", headers=code).json()["token"]
    spent = db.scalars(select(PlacePairing).where(PlacePairing.scene_id == UUID(sid))).one()
    assert spent.redeemed_at and spent.device_hash is None
    credential = db.get(TapoBridge, UUID(sid))
    assert credential and credential.token_hash == tapo.digest(token)
    assert client.post(api + "exchange", headers=code).status_code == 401
    assert client.post(manage, headers=auth).status_code == 409
    bridge = bearer(token)
    for url in (manage, path + "/token", path + "/sensors", root + "/" + other + "/tapo"):
        assert client.post(url, headers=bridge, json={}).status_code == 401
    assert client.get(path + "/snapshot", headers=bridge).status_code == 401
    assert client.post(api + "publish", headers=code).status_code == 401
    assert client.post(api + "lease", headers=bridge).status_code == 204
    sensors = client.get(path + "/sensors", headers=auth).json()
    grants = client.post(api + "publish", headers=bridge, json={"sceneId": other}).json()
    assert len(grants) == len(sensors) == 3
    for grant, sensor in zip(grants, sensors, strict=True):
        claims = jwt.decode(grant["token"], secret, algorithms=["HS256"])
        assert sensor["bridge"] and sensor["kind"] == "tapo"
        assert claims["sub"] == "sensor:" + sensor["id"]
        rights = claims["video"]
        assert rights["room"] == "scene-" + sid and rights["canPublishSources"] == ["camera"]
        assert not rights["canSubscribe"] and not rights.get("roomAdmin")
    sensor_url = path + "/sensors/" + sensors[0]["id"]
    edit = {"name": "Renamed", "kind": "camera"}
    assert client.put(sensor_url, headers=auth, json=edit).status_code == 409
    assert client.delete(sensor_url, headers=auth).status_code == 409
    assert client.post(api + "lease", headers=bridge).status_code == 204
    # Deletion is reversible. A roster problem also leaves the credential intact.
    place = db.get(Scene, UUID(sid))
    assert place
    place.deleted_at = utcnow()
    db.commit()
    assert client.post(api + "lease", headers=bridge).status_code == 404
    place.deleted_at = None
    slot = db.get(Sensor, UUID(sensors[0]["id"]))
    assert slot
    slot.retired = True
    db.commit()
    unavailable = client.post(api + "lease", headers=bridge)
    assert unavailable.status_code == 401 and "code" not in unavailable.json()
    slot.retired = False
    db.commit()
    assert client.post(api + "lease", headers=bridge).status_code == 204
    assert client.delete(manage, headers=bridge).status_code == 401
    assert client.delete(manage, headers=auth).status_code == 204
    for action in ("lease", "publish"):
        revoked = client.post(api + action, headers=bridge)
        assert revoked.status_code == 401
        assert revoked.json()["code"] == "tapo_bridge_revoked"
    assert client.get(path + "/sensors", headers=auth).json() == []


def test_concurrent_exchange(client: TestClient, engine: Engine, monkeypatch: MonkeyPatch) -> None:
    sid = client.post("/api/v1/scenes", json={"name": "Simulated"}).json()["id"]
    path = "/api/v1/scenes/" + sid
    code = client.post(path + "/tapo").json()["code"]
    # Both transactions must find the same code before either can take the place lock.
    ready = Barrier(2, timeout=10)

    def simultaneous(db: Session, scene_id: UUID, *, lock: bool) -> Scene:
        ready.wait()
        return scene(db, scene_id, lock=lock)

    def independent_session() -> Iterator[Session]:
        with Session(engine) as db:
            yield db

    monkeypatch.setattr(tapo, "scene", simultaneous)
    app = create_app()
    app.dependency_overrides[_db] = independent_session

    def redeem() -> int:
        return issuer.post("/api/v1/tapo/exchange", headers=bearer(code)).status_code

    with TestClient(app) as issuer, ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(redeem) for _ in range(2)]
        assert sorted(a.result() for a in attempts) == [200, 401]
    assert len(client.get(path + "/sensors").json()) == 3


def test_only_authorized_publishers_wake_and_renew_services(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "livekit_api_key", secrets.token_hex())
    monkeypatch.setattr(settings, "livekit_api_secret", secrets.token_hex())
    monkeypatch.setattr(settings, "livekit_url", "ws://127.0.0.1:1")
    wake = Mock()
    monkeypatch.setattr(tapo, "live_wake", wake)
    sid = client.post("/api/v1/scenes", json={"name": "Simulated"}).json()["id"]
    path = f"/api/v1/scenes/{sid}/tapo"
    api = "/api/v1/tapo/"
    code = bearer(client.post(path).json()["code"])
    token = bearer(client.post(api + "exchange", headers=code).json()["token"])
    for action in ("lease", "publish"):
        assert client.post(api + action, headers=code).status_code == 401
    wake.WAKER.nudge.assert_not_called()
    assert client.post(api + "publish", headers=token).status_code == 200
    wake.WAKER.nudge.assert_called_once_with(settings)
    wake.WAKER.nudge.reset_mock()
    # An independent supervisor exit need not drop a single LiveKit connection.
    for age, expected in [(2, 0), (60, 1), (None, 2)]:
        wake.WAKER.wanted_age.return_value = age
        assert client.post(api + "lease", headers=token).status_code == 204
        assert wake.WAKER.nudge.call_count == expected
    assert client.delete(path).status_code == 204
    assert client.post(api + "lease", headers=token).status_code == 401
    assert wake.WAKER.nudge.call_count == 2


def test_device_request(client: TestClient, db: Session, monkeypatch: MonkeyPatch) -> None:
    root = "/api/v1/"
    api = root + "tapo/"
    paths = [
        root
        + "scenes/"
        + client.post(root + "scenes", json={"name": "Simulated"}).json()["id"]
        + "/tapo"
        for _ in range(2)
    ]
    token = secrets.token_hex()
    monkeypatch.setattr(get_settings(), "api_write_token", token)
    auth = bearer(token)
    for action in ("deny", "expire", "cancel", "approve"):
        response = client.post(api + "device", json={"computer": "Kitchen-PC"})
        assert response.headers["cache-control"] == "no-store"
        value = response.json()
        ticket = {"requestId": value["requestId"]}
        poll = bearer(value["poll"])
        row = db.scalars(
            select(PlacePairing).where(PlacePairing.request_hash == tapo.digest(value["requestId"]))
        ).one()
        assert row.code_hash == tapo.digest(value["poll"]) and not row.scene_id
        preview = client.post(api + "preview", json=ticket, headers=auth).json()
        assert preview["word"] == value["word"] and preview["computer"] == "Kitchen-PC"
        assert preview["differentNetwork"] is False and preview["ageSeconds"] >= 0
        assert (
            client.post(api + "poll", headers=bearer(value["requestId"])).json()["state"]
            == "expired"
        )
        assert client.post(api + "poll", headers=poll).json()["state"] == "pending"
        decision = dict(ticket, approve=action != "deny", wordMatches=action != "deny")
        url = paths[0] + "/device"
        for headers in ({}, poll, bearer(value["requestId"])):
            assert client.post(url, json=decision, headers=headers).status_code == 401
        if action == "expire":
            row.expires_at = utcnow() - timedelta(seconds=1)
            db.commit()
        result = client.post(url, json=decision, headers=auth)
        assert result.status_code == (410 if action == "expire" else 204)
        if action == "expire":
            assert db.scalar(select(PlacePairing.id).where(PlacePairing.id == row.id)) is None
        assert (
            client.post(
                paths[1] + "/device", json=dict(ticket, approve=True), headers=auth
            ).status_code
            == 410
        )
        assert client.post(api + "exchange", headers=poll).status_code == 401
        if action == "cancel":
            assert client.delete(paths[0], headers=auth).status_code == 204
        result = client.post(api + "poll", headers=poll)
        assert result.headers["cache-control"] == "no-store"
        assert result.json()["state"] == {"approve": "approved", "deny": "denied"}.get(
            action, "expired"
        )
        assert not client.post(api + "poll", headers=poll).json()["token"]
    credential = bearer(result.json()["token"])
    assert client.post(api + "lease", headers=credential).status_code == 204
    assert client.get(paths[0], headers=auth).json()["paired"]
    again = client.post(api + "device", json={"computer": "Kitchen PC"}).json()
    conflict = dict(requestId=again["requestId"], approve=True, wordMatches=True)
    assert client.post(paths[0] + "/device", json=conflict, headers=auth).status_code == 409
    assert client.post(api + "poll", headers=bearer(again["poll"])).json()["state"] == "pending"
    assert not client.get(paths[1], headers=auth).json()["paired"]
    assert client.delete(paths[0], headers=auth).status_code == 204
    assert client.post(api + "lease", headers=credential).status_code == 401


def test_device_rejects_oversized_and_limits_malformed_requests(client: TestClient) -> None:
    url = "/api/v1/tapo/device"
    assert client.post(url, content=b"x" * 1025).status_code == 413
    for _ in range(4):
        assert client.post(url, json={}).status_code == 422
    assert client.post(url, json={"computer": "Kitchen-PC"}).status_code == 429


def test_network_confirmation_and_age(
    client: TestClient, db: Session, monkeypatch: MonkeyPatch
) -> None:
    sid = client.post("/api/v1/scenes", json={"name": "Simulated"}).json()["id"]
    url = f"/api/v1/scenes/{sid}/tapo/device"
    settings = get_settings()
    operator = secrets.token_hex()
    monkeypatch.setattr(settings, "api_write_token", operator)
    monkeypatch.setattr(settings, "api_client_ip_header", "X-Test-IP")
    api = "/api/v1/tapo/"
    address = "2001:db8:77:1::1"
    value = client.post(
        api + "device", headers={"X-Test-IP": address}, json={"computer": "Studio PC_2"}
    ).json()
    ticket = {"requestId": value["requestId"]}
    row = db.scalars(select(PlacePairing)).one()
    row.created_at = utcnow() - timedelta(minutes=8)
    db.commit()
    local = {**bearer(operator), "X-Test-IP": "2001:db8:77:1::99"}
    remote = {**bearer(operator), "X-Test-IP": "2001:db8:77:2::1"}
    details = client.post(api + "preview", json=ticket, headers=local).json()
    assert details["ageSeconds"] >= 480 and details["differentNetwork"] is False
    assert row.requester_hash and address not in row.requester_hash
    assert set(details) == {"ageSeconds", "differentNetwork", "computer", "word"}
    assert client.post(api + "preview", json=ticket, headers=remote).json()["differentNetwork"]
    decision = dict(ticket, approve=True)
    assert client.post(url, json=decision, headers=local).status_code == 422
    assert (
        client.post(url, json=dict(decision, wordMatches="false"), headers=local).status_code == 422
    )
    decision["wordMatches"] = True
    # A change of network after preview still needs explicit confirmation.
    assert client.post(url, json=decision, headers=remote).status_code == 428
    assert client.post(api + "poll", headers=bearer(value["poll"])).json()["state"] == "pending"
    assert (
        client.post(
            url, json=dict(decision, confirmDifferentNetwork=True), headers=remote
        ).status_code
        == 204
    )
    assert client.post(api + "poll", headers=bearer(value["poll"])).json()["state"] == "approved"


def test_device_name_allowlist(client: TestClient) -> None:
    for name in ("Kitch\u0435n-PC", "spoof.example", "x\u202ey", "    "):
        assert client.post("/api/v1/tapo/device", json={"computer": name}).status_code == 422
    assert client.post("/api/v1/tapo/device", json={"computer": "Studio PC_2-1"}).status_code == 200


def test_global_limit_and_poll_cleanup(
    client: TestClient, db: Session, monkeypatch: MonkeyPatch
) -> None:
    monkeypatch.setattr(tapo, "DEVICE_LIMIT", 1)
    monkeypatch.setattr(get_settings(), "api_client_ip_header", "X-Test-IP")
    url = "/api/v1/tapo/device"
    first = client.post(url, json={"computer": "PC"}).json()
    remote = {"X-Test-IP": "192.0.2.20"}
    assert client.post(url, json={"computer": "Other"}, headers=remote).status_code == 429
    row = db.scalars(select(PlacePairing)).one()
    row.expires_at = utcnow() - timedelta(seconds=2)
    db.commit()
    assert (
        client.post("/api/v1/tapo/poll", headers=bearer(first["poll"])).json()["state"] == "expired"
    )
    assert db.scalar(select(PlacePairing.id)) is None
    assert client.post(url, json={"computer": "Other"}, headers=remote).status_code == 200


def test_concurrent_device_polls(
    client: TestClient, engine: Engine, monkeypatch: MonkeyPatch
) -> None:
    sid = client.post("/api/v1/scenes", json={"name": "Simulated"}).json()["id"]
    path = "/api/v1/scenes/" + sid
    operator = secrets.token_hex()
    monkeypatch.setattr(get_settings(), "api_write_token", operator)
    auth = bearer(operator)
    start = client.post("/api/v1/tapo/device", json={"computer": "PC"}).json()
    decision = dict(requestId=start["requestId"], approve=True, wordMatches=True)
    assert client.post(path + "/tapo/device", json=decision, headers=auth).status_code == 204
    ready = Barrier(2, timeout=10)

    def simultaneous(db: Session, scene_id: UUID, *, lock: bool) -> Scene:
        ready.wait()
        return scene(db, scene_id, lock=lock)

    def independent_session() -> Iterator[Session]:
        with Session(engine) as session:
            yield session

    monkeypatch.setattr(tapo, "scene", simultaneous)
    app = create_app()
    app.dependency_overrides[_db] = independent_session
    with TestClient(app) as issuer, ThreadPoolExecutor(max_workers=2) as pool:
        polls = [
            pool.submit(issuer.post, "/api/v1/tapo/poll", headers=bearer(start["poll"]))
            for _ in range(2)
        ]
        results = [p.result().json() for p in polls]
    assert sorted(r["state"] for r in results) == ["approved", "expired"]
    assert sum(bool(r["token"]) for r in results) == 1
    assert len(client.get(path + "/sensors", headers=auth).json()) == 3


def test_f8edf5a7e_installed_bridge_exchange(
    client: TestClient, db: Session, monkeypatch: MonkeyPatch
) -> None:
    """Drive the installed Bridge.Pair and Hub wire protocol without any device request."""
    import re

    settings = get_settings()
    monkeypatch.setattr(settings, "livekit_api_key", secrets.token_hex())
    monkeypatch.setattr(settings, "livekit_api_secret", secrets.token_hex())
    monkeypatch.setattr(settings, "livekit_url", "ws://127.0.0.1:1")
    operator = secrets.token_urlsafe(32)
    monkeypatch.setattr(settings, "api_write_token", operator)
    auth = bearer(operator)
    sid = client.post("/api/v1/scenes", json={"name": "Simulated"}, headers=auth).json()["id"]
    path = f"/api/v1/scenes/{sid}/tapo"
    invite = client.post(path, headers=auth).json()
    code = invite["code"]
    assert invite["seconds"] == 180 and re.fullmatch(r"[A-Za-z0-9_-]{32}", code)
    row = db.scalars(select(PlacePairing).where(PlacePairing.scene_id == UUID(sid))).one()
    assert row.kind == "bridge" and row.request_hash is None and row.requester_hash is None
    assert row.code_hash == tapo.digest(code)
    # Bridge.Pair sends a bodyless POST with a bearer code, then reads Credential.Token.
    root = "/api/v1/tapo/"
    reply = client.post(root + "exchange", headers=bearer(code))
    assert reply.status_code == 200 and reply.headers["cache-control"] == "no-store"
    token = reply.json()["token"]
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", token)
    assert client.post(root + "exchange", headers=bearer(code)).status_code == 401
    assert client.post(root + "lease", headers=bearer(token)).status_code == 204
    grants = client.post(root + "publish", headers=bearer(token)).json()
    assert len(grants) == 3 and all(g["identity"].startswith("sensor:") for g in grants)
    assert client.delete(path, headers=auth).status_code == 204
    assert client.post(root + "lease", headers=bearer(token)).status_code == 401
