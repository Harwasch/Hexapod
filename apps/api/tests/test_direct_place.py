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
from app.models.account import FOUNDER_ACCOUNT_ID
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
    head = Scene(id=uuid4(), phone_owned=True, version=1, owner_id=FOUNDER_ACCOUNT_ID)
    db = Mock()
    db.scalar.return_value = None
    # The place has no other scans to link the start fit to (place_graph.start_link).
    db.scalars.return_value = []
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


def test_shared_phone_key_cannot_recover_another_installations_grant() -> None:
    from app.api.v1 import scenes
    from app.models.scene import SceneScan, Sensor
    from app.schemas.scene import PhoneScan
    from app.services.errors import NotFoundError

    settings = Settings(
        livekit_url="ws://localhost",
        livekit_api_secret=secrets.token_hex(32),
        livekit_api_key=secrets.token_hex(8),
    )
    head = Scene(id=uuid4(), phone_owned=True, version=1, owner_id=FOUNDER_ACCOUNT_ID)
    device = Sensor(id=uuid4(), kind="phone", scene_id=head.id, retired=False)
    scan = SceneScan(
        id=uuid4(),
        scene_id=head.id,
        sensor_id=device.id,
        result="new",
        device_hash="other",
        pose=[0, 0, 0, 0, 0, 0, 1],
    )
    db = Mock()
    db.get.side_effect = lambda model, *args, **kwargs: {
        Scene: head,
        Sensor: device,
        SceneScan: scan,
    }[model]
    request = Mock()
    request.state.api_credential = "phone"
    for headers in ({}, {"X-Hex-Phone-Instance": str(uuid4())}):
        request.headers = headers
        body = PhoneScan.model_validate({"name": "Other", "scanId": str(scan.id)})
        with pytest.raises(NotFoundError):
            places.start_phone(body, request, db, settings)
        with pytest.raises(NotFoundError):
            places.match_scan(scan.id, body, request, db, settings)
        with pytest.raises(NotFoundError):
            scenes.stop_scan(scan.id, request, db, Mock())


def test_first_view_or_isolated_revisit(monkeypatch: pytest.MonkeyPatch) -> None:
    import jwt

    settings = Settings(
        livekit_url="ws://localhost",
        livekit_api_secret=secrets.token_hex(32),
        livekit_api_key=secrets.token_hex(8),
        api_write_token=secrets.token_hex(),
    )
    from app.schemas.scene import PhoneScan

    head = Scene(id=uuid4(), phone_owned=True, version=0, owner_id=FOUNDER_ACCOUNT_ID)
    db = Mock()
    db.scalar.return_value = None
    db.begin_nested.return_value = nullcontext()
    db.get.side_effect = lambda table, key, **kwargs: head if table is Scene else None
    request = Mock(headers={})
    request.state.api_credential = "operator"
    monkeypatch.setattr(places, "baseline", lambda *args: [])
    monkeypatch.setattr(places, "nearby", Mock(side_effect=AssertionError))
    publish = Mock()
    monkeypatch.setattr(places, "publish_views", publish)

    body = {"name": "Start", "provisional": True, "keyframes": [observation()]}

    def start(**extra: str) -> dict[str, str]:
        value = PhoneScan.model_validate({**body, "scanId": str(uuid4()), **extra})
        return places.start_phone(value, request, db, settings).model_dump()

    assert start(choice="new")["result"] == "new"
    assert start(placeId=str(head.id))["result"] == "new"
    assert publish.call_count == 2
    head.version = 1
    pending = start(placeId=str(head.id))
    assert pending["result"] == "pending" and pending["identity"].startswith("preview:")
    assert settings.livekit_api_secret
    claims = jwt.decode(pending["token"], settings.livekit_api_secret, algorithms=["HS256"])
    assert claims["sub"] == pending["identity"]
    assert claims["video"]["room"] == f"scene-{head.id}"
    assert claims["video"]["canPublishData"]
    assert not claims["video"]["canPublish"] and not claims["video"]["canSubscribe"]
    assert publish.call_count == 2
