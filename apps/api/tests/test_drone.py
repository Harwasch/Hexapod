import base64
import io
import struct
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.orm import Session

from app.api.v1 import drone
from app.config import Settings, get_settings
from app.models.base import utcnow
from app.models.scene import SceneScan
from tests.test_places import IDENTITY, ROOT
from tests.test_scan_lockdown import (
    OPERATOR,
    World,
)
from tests.test_scan_lockdown import (
    locked as locked,
)
from tests.test_scan_lockdown import (
    rooms as rooms,
)
from tests.test_scan_lockdown import (
    world as world,
)


def create() -> dict[str, Any]:
    return dict(scanId=str(uuid4()), simulated=True, name="Neo 2")


def patch(fx: float = 0.75, d: int = 1000) -> str:
    jpeg = io.BytesIO()
    Image.new("RGB", (16, 12)).save(jpeg, "JPEG")
    return base64.b64encode(
        struct.pack("<4sHH4f4H", b"T2KF", 2, 2, fx, 1, 0.5, 0.5, *[d] * 4) + jpeg.getvalue()
    ).decode()


def frame(sid: str, **overrides: Any) -> dict[str, Any]:
    return (
        dict(
            sensorId=sid,
            sequence=1,
            leg=0,
            body=IDENTITY,
            camera=IDENTITY,
            previewBase64=patch(),
            flight="flying",
            tracking="locked",
            batteryPercent=73,
            deviceMs=5000,
            capturedMs=int(utcnow().timestamp() * 1000),
        )
        | overrides
    )


@pytest.fixture
def live(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    monkeypatch.setattr(get_settings(), "drone_scans", "owner")
    scene = client.post(ROOT, json={"name": "Simulated"}).json()["id"]
    path = f"{ROOT}/{scene}/drone"
    start = create()
    row = client.post(path, json=start)
    assert row.is_success, row.text
    assert client.post(path, json=start).json() == row.json()
    assert client.post(path, json=start | {"simulated": False}).status_code == 409
    return path, row.json()["sensorId"]


def test_off_and_ownership(
    locked: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert Settings(_env_file=None).drone_scans == "off"
    path = f"{ROOT}/{world.place}/drone"
    payload = create() | {"simulated": False, "spinScanId": world.scan}
    for mode in ("off", "owner"):
        monkeypatch.setattr(get_settings(), "drone_scans", mode)
        assert locked.post(path, json=payload, headers=world.alice).status_code == 404
    monkeypatch.setattr(get_settings(), "drone_scans", "on")
    for headers in (world.bob, OPERATOR):
        assert locked.post(path, json=payload, headers=headers).status_code == 404
    row = locked.post(path, json=payload, headers=world.alice)
    assert row.is_success, row.text
    sid = row.json()["sensorId"]
    assert locked.post(path + "/versions", json=frame(sid), headers=world.alice).is_success
    assert locked.get(path + "/" + sid, headers=world.bob).status_code == 404
    assert locked.get(path + "/" + sid).status_code == 401
    monkeypatch.setattr(get_settings(), "drone_scans", "off")
    assert locked.get(path + "/" + sid, headers=world.alice).status_code == 404
    assert locked.post(path + "/versions", json=frame(sid), headers=world.alice).status_code == 404


def test_order_resume_and_snapshot(
    client: TestClient, live: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    path, sid = live
    scene = path.removesuffix("/drone")
    url = path + "/versions"
    now = utcnow()
    monkeypatch.setattr(drone, "utcnow", lambda: now)
    first = frame(sid)
    made = client.post(url, json=first)
    assert made.is_success, made.text
    assert client.post(url, json=first).json() == made.json()
    assert client.post(url, json=first | {"batteryPercent": 20}).status_code == 409
    assert client.post(url, json=first | {"sequence": 0}).status_code == 409
    second = first | {"sequence": 2, "deviceMs": 6000, "capturedMs": first["capturedMs"] + 1000}
    assert client.post(url, json=second).status_code == 429
    now += timedelta(seconds=1)
    assert client.post(url, json=second | {"deviceMs": 100}).status_code == 409
    assert client.post(url, json=second | {"leg": 1, "deviceMs": 100}).is_success
    now += timedelta(seconds=1)
    loss = second | {
        "sequence": 3,
        "leg": 1,
        "tracking": "lost",
        "body": None,
        "camera": None,
        "previewBase64": None,
        "capturedMs": second["capturedMs"] + 1000,
    }
    assert client.post(url, json=loss).is_success
    assert client.post(url, json=first).json() == made.json()
    feed = client.get(path + "/" + sid + "?after=1").json()["frames"]
    assert [f["drone"]["sequence"] for f in feed] == [2, 3]
    assert feed[1]["class"] == "telemetry"
    snapshot = client.get(scene + "/snapshot").json()
    assert snapshot["scene"]["version"] == 3
    assert snapshot["sensors"][0]["kind"] == "drone" and snapshot["sensors"][0]["simulated"]
    assert len(snapshot["scans"]) == 1
    assert client.get(scene + "/previews/1").content == base64.b64decode(patch())
    assert (
        client.post(scene + "/versions", json={"op": "remove", "id": made.json()["id"]}).status_code
        == 409
    )
    assert (
        client.put(scene + "/sensors/" + sid, json={"kind": "phone", "name": "fake"}).status_code
        == 404
    )


def test_hostile(client: TestClient, live: tuple[str, str], db: Session) -> None:
    path, sid = live
    url = path + "/versions"
    for bad in [
        dict(camera=[0] * 7),
        dict(body=[1] * 7),
        dict(tracking="weak"),
        dict(previewBase64="!!!!"),
        dict(previewBase64=patch(float("nan"))),
        dict(previewBase64=patch(d=0)),
        dict(batteryPercent=True),
        dict(leg=-1),
        dict(deviceMs=1e24),
        dict(sequence=False),
        dict(previewBase64="AAAA"),
    ]:
        result = client.post(url, json=frame(sid, **bad))
        assert result.status_code == 422, result.text
    assert client.post(url, json=frame(sid, previewBase64="x" * 180000)).status_code == 413
    assert client.post(url, json=frame(sid, capturedMs=0)).status_code == 409
    assert client.post(url, json=frame(sid, capturedMs=2**52)).status_code == 409
    assert client.post(url, json=frame(str(uuid4()))).status_code == 404
    row = db.query(SceneScan).filter_by(sensor_id=UUID(sid)).one()
    row.stopped_at = utcnow()
    db.commit()
    assert client.post(url, json=frame(sid)).status_code == 409
    assert client.get(path + "/" + sid).json()["frames"] == []
