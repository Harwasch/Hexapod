import secrets
from contextlib import nullcontext
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.api.deps import _db
from app.api.v1 import places
from app.config import Settings
from app.main import create_app
from app.models.scene import Scene
from app.schemas.scene import MatchScan
from app.services import phone_access, phone_key
from tests.test_places import observation


@pytest.mark.parametrize("path", ["/api/v1/places/phone", "/api/v1/scenes/phone"])
def test_direct_place(path: str, monkeypatch: pytest.MonkeyPatch) -> None:
    token = secrets.token_hex()
    settings = Settings(
        livekit_url="ws://localhost",
        livekit_api_secret=secrets.token_hex(32),
        livekit_api_key=secrets.token_hex(8),
        api_write_token=secrets.token_hex(),
        api_phone_key_hash=phone_key.hash_key(token, salt=secrets.token_bytes()),
    )
    app = create_app(settings)
    head = Scene(id=uuid4(), phone_owned=True, version=1)
    db = Mock()
    db.scalar.return_value = None
    db.begin_nested.return_value = nullcontext()
    db.get.side_effect = lambda table, key, **kwargs: (
        head if table is Scene and key == head.id else None
    )
    app.dependency_overrides[_db] = lambda: db
    budget = Mock()
    monkeypatch.setattr(phone_access, "creation_budget", budget)
    monkeypatch.setattr(places, "nearby", Mock(side_effect=AssertionError))
    monkeypatch.setattr(
        places,
        "baseline",
        lambda *args: places.observations(MatchScan.model_validate({"keyframes": [observation()]})),
    )
    body = {
        "name": "Revisit",
        "scanId": str(uuid4()),
        "placeId": str(head.id),
        "keyframes": [observation(offset=1)],
    }
    client = TestClient(app, headers={"Authorization": "Bearer " + token})
    r = client.post(path, json=body)
    assert r.status_code == 201
    assert r.json()["sceneId"] == str(head.id)
    assert not r.json()["suggestion"]
    assert r.json()["pose"][0] == pytest.approx(-1)
    # R13: naming an existing place is not a new room, so no budget charge.
    budget.assert_not_called()
    head.phone_owned = False
    assert client.post(path, json=body).status_code == 401
    assert client.post(path, json={**body, "placeId": str(uuid4())}).status_code == 404
    assert client.post(path, json={**body, "placeId": "bad"}).status_code == 422
