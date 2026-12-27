import secrets

import jwt
from fastapi.testclient import TestClient
from pytest import MonkeyPatch
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models.scene import Sensor


def room(monkeypatch: MonkeyPatch) -> str:
    settings = get_settings()
    secret = secrets.token_hex()
    monkeypatch.setattr(settings, "livekit_api_key", secrets.token_hex())
    monkeypatch.setattr(settings, "livekit_api_secret", secret)
    monkeypatch.setattr(settings, "livekit_url", "ws://127.0.0.1:1")
    monkeypatch.setattr(settings, "browser_camera_enabled", True)
    return secret


def test_one_browser_is_one_sensor_per_place(
    client: TestClient, db: Session, monkeypatch: MonkeyPatch
) -> None:
    secret = room(monkeypatch)
    place, other = [
        client.post("/api/v1/scenes", json={"name": "Simulated"}).json()["id"] for _ in range(2)
    ]
    device = secrets.token_urlsafe(16)
    path = f"/api/v1/places/{place}/browser-camera"
    first = client.post(path, json={"device": device})
    assert first.status_code == 201
    assert first.headers["cache-control"] == "no-store"
    body = first.json()
    sensor = body["sensorId"]
    claims = jwt.decode(body["grant"]["token"], secret, algorithms=["HS256"])
    assert claims["sub"] == f"sensor:{sensor}"
    assert claims["video"]["room"] == f"scene-{place}"
    assert claims["video"]["canPublish"] is True
    assert body["grant"]["identity"] == f"sensor:{sensor}"

    # The same browser rejoins as the same sensor, and may rename itself.
    again = client.post(path, json={"device": device, "name": "Kitchen laptop"}).json()
    assert again["sensorId"] == sensor
    # Another browser, or the same browser in another place, is a new sensor.
    assert client.post(path, json={"device": secrets.token_urlsafe(16)}).json()["sensorId"] != (
        sensor
    )
    there = client.post(f"/api/v1/places/{other}/browser-camera", json={"device": device})
    assert there.json()["sensorId"] != sensor

    rows = db.scalars(select(Sensor).where(Sensor.kind == "browser")).all()
    assert len(rows) == 3
    # Only a place-scoped digest is stored, never the browser's id.
    assert all(row.device_hash and device not in row.device_hash for row in rows)
    named = next(row for row in rows if str(row.id) == sensor)
    assert named.name == "Kitchen laptop"
    listed = client.get(f"/api/v1/scenes/{place}/sensors").json()
    assert {s["kind"] for s in listed} == {"browser"}


def test_browser_camera_needs_the_owner(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    room(monkeypatch)
    place = client.post("/api/v1/scenes", json={"name": "Simulated"}).json()["id"]
    settings = get_settings()
    token = "owner-" + secrets.token_hex()
    monkeypatch.setattr(settings, "api_write_token", token)
    path = f"/api/v1/places/{place}/browser-camera"
    device = {"device": secrets.token_urlsafe(16)}
    assert client.post(path, json=device).status_code == 401
    bad = {"Authorization": "Bearer " + secrets.token_hex()}
    assert client.post(path, json=device, headers=bad).status_code == 401
    owner = {"Authorization": "Bearer " + token}
    assert client.post(path, json=device, headers=owner).status_code == 201
    assert client.post(path, json={"device": "short"}, headers=owner).status_code == 422
    missing = "/api/v1/places/00000000-0000-4000-8000-000000000000/browser-camera"
    assert client.post(missing, json=device, headers=owner).status_code == 404


def test_browser_camera_is_off_unless_switched_on(
    client: TestClient, db: Session, monkeypatch: MonkeyPatch
) -> None:
    room(monkeypatch)
    assert Settings.model_fields["browser_camera_enabled"].default is False
    monkeypatch.setattr(get_settings(), "browser_camera_enabled", False)
    place = client.post("/api/v1/scenes", json={"name": "Simulated"}).json()["id"]
    path = f"/api/v1/places/{place}/browser-camera"
    assert client.post(path, json={"device": secrets.token_urlsafe(16)}).status_code == 404
    assert db.scalars(select(Sensor).where(Sensor.kind == "browser")).all() == []
