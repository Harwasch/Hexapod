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
