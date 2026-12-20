import base64
import io
import secrets
import struct
from typing import Any
from uuid import uuid4

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import get_settings

ROOT = "/api/v1/scenes"
HERE = {"latitude": 0, "longitude": 0}
FAR = {"latitude": 0, "longitude": 1}
IDENTITY = [0, 0, 0, 0, 0, 0, 1]


def observation(seed: int = 0, offset: int = 0) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    rgb = rng.integers(0, 256, (360, 640, 3), np.uint8)
    jpeg = io.BytesIO()
    Image.fromarray(rgb).save(jpeg, "JPEG")
    blob = (
        struct.pack("<4sHH4f", b"T2KF", 80, 60, 0.72, 1.28, 0.5, 0.5)
        + struct.pack("<H", 3000) * 4800
        + jpeg.getvalue()
    )
    return {"pose": [offset, *IDENTITY[1:]], "patch": base64.b64encode(blob).decode()}


@pytest.fixture
def rooms(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    settings = get_settings()
    monkeypatch.setattr(settings, "livekit_url", "ws://localhost")
    monkeypatch.setattr(settings, "livekit_api_secret", secrets.token_hex(32))
    monkeypatch.setattr(settings, "livekit_api_key", secrets.token_hex(8))
    return client


def start(
    client: TestClient, frames: Any = (), location: Any = HERE, **kwargs: Any
) -> tuple[str, str]:
    scan = str(uuid4())
    r = client.post(
        ROOT + "/phone",
        json={"name": "Room", "scanId": scan, "location": location, "keyframes": frames, **kwargs},
    )
    assert r.status_code == 201
    return scan, r.json()["sceneId"]


def test_matching(rooms: TestClient) -> None:
    first, place = start(rooms, [observation()])
    path = ROOT + "/" + place
    second, temp = start(rooms)
    assert place != temp
    url = f"{ROOT}/phone/{second}/match"
    result = rooms.post(url, json={"keyframes": [observation(offset=1)]}).json()
    assert result["sceneId"] == place and result["result"] == "matched"
    assert result["pose"] == pytest.approx([-1, *IDENTITY[1:]], abs=1e-6)
    assert rooms.post(url, json={}).json()["identity"] == result["identity"]
    assert rooms.get(ROOT + "/" + temp).status_code == 404
    snapshot = rooms.get(path + "/snapshot").json()
    assert [s["id"] for s in snapshot["scans"]] == [first, second]
    assert len(snapshot["sensors"]) == len(snapshot["elements"]) == 2
    assert all(e["pose"] == pytest.approx(IDENTITY, abs=1e-6) for e in snapshot["elements"])
    assert rooms.get(path + "/thumbnail/2").headers["content-type"] == "image/jpeg"
    assert "latitude" not in rooms.get(ROOT).text
    for scan in [second, first]:
        assert rooms.post(f"{ROOT}/phone/{scan}/stop").json()["scanId"] == scan
    assert (
        rooms.post(
            path + "/build", json={"scanId": first, "quality": "fast", "keepImproving": False}
        ).json()["scanId"]
        == first
    )
    assert rooms.get(path).json()["quality"] is None
    assert start(rooms, [observation(1)])[1] != place
    assert start(rooms, [observation()], FAR)[1] != place
    assert start(rooms, [observation()], None)[1] != place
    assert start(rooms, [observation()], {"latitude": 0, "longitude": 0.001})[1] == place


def test_ambiguous_and_manual_choice(rooms: TestClient) -> None:
    frame = observation()
    _, a = start(rooms, [frame])
    _, b = start(rooms, [frame], choice="new")
    assert a != b
    scan, temp = start(rooms)
    url = f"{ROOT}/phone/{scan}/match"
    body = {"keyframes": [frame]}
    grant = rooms.post(url, json=body).json()
    assert grant["sceneId"] == temp and grant["suggestion"]["thumbnail"]
    assert rooms.post(url, json={**body, "choice": str(uuid4())}).status_code == 409
    target = grant["suggestion"]["sceneId"]
    assert rooms.post(url, json={**body, "choice": target}).json()["sceneId"] == target
    scan, temp = start(rooms)
    assert (
        rooms.post(f"{ROOT}/phone/{scan}/match", json={**body, "choice": "new"}).json()["sceneId"]
        == temp
    )


def test_invalid_frame_rolls_back(rooms: TestClient) -> None:
    value = {
        "name": "Test",
        "scanId": str(uuid4()),
        "keyframes": [{"pose": IDENTITY, "patch": "x" * 40}],
    }
    assert rooms.post(ROOT + "/phone", json=value).status_code == 422
    assert not rooms.get(ROOT).json()
