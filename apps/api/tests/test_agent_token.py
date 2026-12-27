"""Exercise the modeling credential at the HTTP boundary, including hidden aliases."""

import re
import secrets
from uuid import uuid4

import jwt
import pytest
from fastapi import Request
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from httpx2 import Response
from pytest import MonkeyPatch

from app.config import Settings, get_settings
from app.main import create_app
from app.observability import Redactor
from app.services import phone_key

ROOT = "/api/v1/scenes"
WRITES = {
    ("POST", ROOT + "/{scene_id}/" + suffix)
    for suffix in ("agent/claim", "agent/steps", "agent/versions", "token")
}


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": "Bearer " + token}


def forbidden(response: Response) -> None:
    assert response.status_code == 403, (response.request.method, response.request.url)
    assert response.json()["status"] == 403
    assert response.json()["title"] == "Forbidden"
    assert "www-authenticate" not in response.headers


def test_default_deny_for_every_other_write() -> None:
    token = secrets.token_hex()
    app = create_app(Settings(api_write_token=secrets.token_hex(), agent_write_token=token))

    @app.post("/future", include_in_schema=False)
    def future() -> None:
        pytest.fail("Agent reached an unguarded endpoint")

    @app.get("/credential")
    def credential(request: Request) -> str:
        return str(request.state.api_credential)

    writes = {
        (method, route.path)
        for route in iter_route_contexts(app.routes)
        if route.path
        for method in route.methods or ()
        if method not in {"GET", "HEAD", "OPTIONS"}
    }
    assert writes >= WRITES
    assert {
        ("POST", "/future"),
        ("POST", "/v1/scenes/{scene_id}/token"),
        ("POST", ROOT),
        ("POST", ROOT + "/{scene_id}/versions"),
        ("POST", ROOT + "/{scene_id}/agent/tasks"),
        ("POST", ROOT + "/{scene_id}/agent/rollback/{version}"),
        ("PUT", ROOT + "/{scene_id}/agent/enabled"),
        ("POST", "/api/v1/places/{place_id}/observations"),
        ("POST", "/api/v1/places/pairing/redeem"),
        ("POST", "/api/v1/phone/check"),
        ("POST", "/api/v1/live/wake"),
        ("POST", "/api/v1/captures/{capture_id}/files"),
    } <= writes
    with TestClient(app, headers=bearer(token)) as agent:
        # An unlisted read is closed to it too, though its bearer never reaches the handler.
        forbidden(agent.get("/credential"))
        assert agent.get("/healthz").is_success
        for method, template in sorted(writes - WRITES):
            path = re.sub(r"\{[^}]+\}", str(uuid4()), template)
            forbidden(agent.request(method, path, json={}))
        # Before validation, including when a second credential is present.
        forbidden(agent.post(ROOT, content="{", headers={"Authorization": "bEaReR  " + token}))
        forbidden(
            agent.post(
                ROOT,
                headers=[("Authorization", "Bearer " + t) for t in (secrets.token_hex(), token)],
            )
        )


def test_agent_room_and_scene_access(client: TestClient, monkeypatch: MonkeyPatch) -> None:
    settings = get_settings()
    token, owner, secret = (secrets.token_hex() for _ in range(3))
    monkeypatch.setattr(settings, "api_write_token", owner)
    monkeypatch.setattr(settings, "agent_write_token", token)
    monkeypatch.setattr(settings, "livekit_url", "ws://localhost")
    monkeypatch.setattr(settings, "livekit_api_secret", secret)
    monkeypatch.setattr(settings, "livekit_api_key", secrets.token_hex(8))
    scene = (
        ROOT + "/" + client.post(ROOT, headers=bearer(owner), json={"name": "Desk"}).json()["id"]
    )
    # A valid sensor upsert must stay operator-only, while the worker can
    # download the resulting keyframe. No worker bearer reaches the phone verifier.
    monkeypatch.setattr(settings, "api_phone_key_hash", phone_key.hash_key("phone", salt=b"test"))

    def unexpected_check(*args: object) -> None:
        pytest.fail("modeling credentials must never be checked as phone keys")

    monkeypatch.setattr(phone_key, "check", unexpected_check)
    client.headers.update(bearer(token))
    frame = {
        "id": "kf:desk",
        "class": "keyframe",
        "layer": "photo",
        "pose": [0, 0, 0, 0, 0, 0, 1],
        "bounds": [-1] * 3 + [1] * 3,
        "provenance": "observed",
        "evidenceRefs": [],
    }
    upsert = dict(op="upsert", element=frame, previewBase64="YQ==", expectedVersion=0)
    forbidden(client.post(scene + "/versions", json=upsert))
    forbidden(client.post("/api/v1/phone/check"))
    assert client.post(scene + "/versions", headers=bearer(owner), json=upsert).is_success
    assert client.get(scene + "/previews/1").content == b"a"
    for path in (ROOT, scene, scene + "/snapshot", scene + "/library", scene + "/agent"):
        assert client.get(path).is_success, path
    forbidden(client.get(ROOT + "/active"))
    forbidden(client.get(scene + "/sensors"))
    forbidden(client.put(scene + "/agent/enabled", json={"enabled": False}))
    assert client.put(
        scene + "/agent/enabled", headers=bearer(owner), json={"enabled": True}
    ).is_success
    for role in ("sensor", "viewer", "worker"):
        forbidden(client.post(scene + "/token", json={"role": role, "sensorId": str(uuid4())}))
    forbidden(client.post(scene + "/token", json={"role": "viewer"}))
    grant = client.post(scene + "/token", json={"role": "worker"}).json()
    claims = jwt.decode(grant["token"], secret, algorithms=["HS256"])
    assert claims["sub"].startswith("worker:")
    # Only the live services' operator token may join as the trusted vision worker.
    forbidden(client.post(scene + "/token", json={"role": "worker", "worker": "vision"}))
    named = client.post(
        scene + "/token", headers=bearer(owner), json={"role": "worker", "worker": "vision"}
    ).json()
    assert jwt.decode(named["token"], secret, algorithms=["HS256"])["sub"] == "worker:vision"
    forbidden(
        client.post(
            scene + "/token", headers=bearer(owner), json={"role": "viewer", "worker": "vision"}
        )
    )
    assert claims["video"]["canPublishData"]
    assert not claims["video"]["canPublish"]
    assert not claims["video"]["canSubscribe"]
    assert client.post(scene + "/token", headers=bearer(owner), json={"role": "viewer"}).is_success
    monkeypatch.setattr(settings, "api_phone_key_hash", None)
    monkeypatch.setattr(settings, "api_phone_app_key_hash", None)
    assert client.post(ROOT, headers=bearer("wrong"), json={}).status_code == 401


def test_agent_token_configuration(monkeypatch: MonkeyPatch) -> None:
    owner = secrets.token_hex()
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("TILES_BASE_URL", "https://tiles.example.com")
    monkeypatch.setenv("OBJECT_STORAGE_ENDPOINT_URL", "")
    monkeypatch.setenv("AGENT_WRITE_TOKEN", "a" * 31)
    with pytest.raises(RuntimeError, match="AGENT_WRITE_TOKEN"):
        create_app(Settings(api_write_token=owner))
    with pytest.raises(RuntimeError, match="AGENT_WRITE_TOKEN"):
        create_app(Settings(api_write_token=owner, agent_write_token=owner))
    token = secrets.token_hex(16)
    monkeypatch.setenv("AGENT_WRITE_TOKEN", token)
    settings = Settings(api_write_token=owner)
    assert settings.agent_write_token == token
    assert token not in repr(settings)
    assert token not in Redactor.for_settings(settings)(f"credential {token}")
    assert create_app(settings)
