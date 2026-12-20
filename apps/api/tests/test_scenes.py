import secrets
from typing import Any
from uuid import uuid4

import jwt
from fastapi.testclient import TestClient
from pytest import MonkeyPatch

from app.config import get_settings


def test_scene_history(client: TestClient) -> None:
    root = "/api/v1/scenes"
    scene = client.post(root, json={"name": "Studio"}).json()
    path = root + "/" + scene["id"]
    assert client.get("/v1/scenes").json() == [scene]
    assert client.get(path).json() == scene
    spec = {"kind": "camera", "name": "East"}
    sid = client.post(path + "/sensors", json=spec).json()["id"]
    sensor = path + "/sensors/" + sid
    assert client.put(sensor, json={**spec, "name": "West"}).json()["name"] == "West"
    pose = [0, 0, 0, 0, 0, 0, 1]
    cal = {"intrinsics": [1, 1, 1, 1], "pose": pose, "method": "fixture", "quality": 1}
    for n in (1, 2):
        assert client.put(sensor + "/calibration", json=cal).json()["version"] == n
    assert len(client.get(sensor + "/calibration").json()) == 2
    assert client.get(sensor).json()["calibration"]["version"] == 2
    element = {
        "id": "a",
        "class": "chair",
        "layer": "big",
        "pose": pose,
        "bounds": [0] * 6,
        "evidenceRefs": ["frame"],
        "provenance": "observed",
    }

    def write(**kw: Any) -> Any:
        return client.post(path + "/versions", json=kw).json()

    first = write(op="upsert", element=element)
    second = write(op="upsert", element={**element, "provenance": "inferred"})
    write(
        op="event",
        event={
            "time": second["createdAt"],
            "sensorId": sid,
            "kind": "move",
            "elementRefs": ["a"],
            "payload": {},
        },
    )
    assert (
        client.get(path + "/elements", params={"at": first["createdAt"]}).json()[0]["provenance"]
        == "observed"
    )
    assert client.get(path + "/events", params={"at": first["createdAt"]}).json() == []
    snapshot = client.get(path + "/snapshot").json()
    assert snapshot["scene"]["version"] == 3
    assert snapshot["events"][0]["kind"] == "move"
    assert snapshot["elements"][0]["provenance"] == "inferred"
    write(op="remove", id="a")
    assert client.get(path + "/elements").json() == []
    assert len(client.get(path + "/versions").json()) == 4
    assert client.delete(sensor).status_code == 204
    assert client.get(sensor).status_code == 404
    assert client.get(path + "/sensors").json() == []


def test_grants(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    settings = get_settings()
    secret = secrets.token_hex(32)
    monkeypatch.setattr(settings, "livekit_api_secret", secret)
    monkeypatch.setattr(settings, "livekit_api_key", secrets.token_hex(8))
    monkeypatch.setattr(settings, "livekit_url", "ws://localhost")
    root = "/api/v1/scenes"
    scan = str(uuid4())
    grant = client.post(root + "/phone", json={"name": "Test", "scanId": scan}).json()
    path = root + "/" + grant["sceneId"] + "/token"
    sid = grant["identity"].split(":")[1]
    for role in ("viewer", "worker", "sensor"):
        data = client.post(path, json={"role": role, "sensorId": sid}).json()
        claims = jwt.decode(data["token"], secret, algorithms=["HS256"])
        assert claims["video"]["room"] == "scene-" + grant["sceneId"]
        assert claims["video"]["canPublish"] == (role == "sensor")
        assert claims["sub"].startswith(role + ":")
    assert client.post(path, json={"role": "sensor", "sensorId": str(uuid4())}).status_code == 404
    result = client.put("/api/v1/captures/bundles/" + scan, json={"name": "Test", "kind": "video"})
    assert (
        client.get(root, params={"captureId": result.json()["id"]}).json()[0]["id"]
        == grant["sceneId"]
    )
    monkeypatch.setattr(settings, "api_write_token", secrets.token_hex())
    assert client.post(path, json={"role": "worker"}).status_code == 401
