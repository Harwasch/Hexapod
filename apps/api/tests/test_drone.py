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
        response = locked.get(f"{ROOT}/{world.place}/snapshot", headers=world.alice)
        assert response.is_success and "droneScans" not in response.json()
    monkeypatch.setattr(get_settings(), "drone_scans", "on")
    for headers in (world.bob, OPERATOR):
        assert locked.post(path, json=payload, headers=headers).status_code == 404
    row = locked.post(path, json=payload, headers=world.alice)
    assert row.is_success, row.text
    sid = row.json()["sensorId"]
    snapshot = f"{ROOT}/{world.place}/snapshot"
    assert locked.get(snapshot, headers=world.alice).json()["droneScans"] is True
    assert locked.post(path + "/versions", json=frame(sid), headers=world.alice).is_success
    assert locked.get(path + "/" + sid, headers=world.bob).status_code == 404
    assert locked.get(path + "/" + sid).status_code == 401
    monkeypatch.setattr(get_settings(), "drone_scans", "off")
    assert locked.get(path + "/" + sid, headers=world.alice).status_code == 404
    assert locked.post(path + "/versions", json=frame(sid), headers=world.alice).status_code == 404
    hidden = locked.get(snapshot, headers=world.alice).json()
    assert "droneScans" not in hidden
    assert sid not in {sensor["id"] for sensor in hidden["sensors"]}
    assert not any(e.get("drone") for e in hidden["elements"])
    roster = locked.get(f"{ROOT}/{world.place}/sensors", headers=world.alice).json()
    assert sid not in {sensor["id"] for sensor in roster}
    past = locked.get(
        f"{ROOT}/{world.place}/history", params={"at": utcnow().isoformat()}, headers=world.alice
    ).json()
    assert sid not in {sensor["id"] for sensor in past["sensors"]}
    assert not any(e.get("drone") for e in past["elements"])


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
    assert (
        client.post(scene + "/token", json={"role": "sensor", "sensorId": sid}).status_code == 404
    )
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


def test_path_between_pictures(
    client: TestClient, live: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    path, sid = live
    url = path + "/versions"
    now = utcnow()
    monkeypatch.setattr(drone, "utcnow", lambda: now)

    def at(ms: int, x: float) -> dict[str, Any]:
        return {"deviceMs": ms, "body": [x, 1, 0, 0, 0, 0, 1]}

    first = frame(sid)
    # Nothing came before the first picture, so there is no way to show yet.
    made = client.post(url, json=first | {"path": [at(4800, 9)]}).json()
    assert "path" not in made["drone"]
    now += timedelta(seconds=1)
    moved = [0.5, 1, 0, 0, 0, 0, 1]
    second = first | {
        "sequence": 2,
        "deviceMs": 6000,
        "capturedMs": first["capturedMs"] + 1000,
        "camera": moved,
        "body": moved,
        "path": [at(4900, 9), at(5400, 0.2), at(5800, 0.4)],
    }
    points = client.post(url, json=second).json()["drone"]["path"]
    # Older than the picture before is already drawn. The rest is relative to this camera.
    assert [p["deviceMs"] for p in points] == [5400, 5800]
    assert points[0]["bodyFromCamera"] == pytest.approx([-0.3, 0, 0, 0, 0, 0, 1])
    now += timedelta(seconds=1)
    swapped = second | {"sequence": 3, "leg": 1, "deviceMs": 7000, "path": [at(6500, 0.3)]}
    swapped["capturedMs"] += 1000
    assert "path" not in client.post(url, json=swapped).json()["drone"]
    for bad in (
        [],
        [at(7000, 0)],
        [at(6900, 0), at(6900, 0)],
        [at(2999, 0)],
        [{"deviceMs": 6500, "body": [1] * 7}],
        [at(6000 + n, 0) for n in range(21)],
    ):
        assert client.post(url, json=swapped | {"sequence": 4, "path": bad}).status_code == 422
    lost = {"tracking": "lost", "body": None, "camera": None, "previewBase64": None}
    assert client.post(url, json=swapped | lost | {"sequence": 4}).status_code == 422


def test_way_ahead(
    client: TestClient, live: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    path, sid = live
    url = path + "/versions"
    now = utcnow()
    monkeypatch.setattr(drone, "utcnow", lambda: now)
    here = [0.5, 1, 0, 0, 0, 0, 1]
    first = frame(sid) | {"camera": here, "body": here}
    plan = {"ahead": [[1.5, 1, 0], [1.5, 1, -2]], "secondsLeft": 88}
    drawn = client.post(url, json=first | plan).json()["drone"]
    # Relative to the camera, like the drone itself.
    assert drawn["ahead"] == [pytest.approx([1, 0, 0]), pytest.approx([1, 0, -2])]
    assert drawn["secondsLeft"] == 88
    now += timedelta(seconds=1)
    later = first | {"sequence": 2, "deviceMs": 6000, "capturedMs": first["capturedMs"] + 1000}
    refused: tuple[dict[str, Any], ...] = (
        {"ahead": []},
        {"ahead": [[0, 0]]},
        {"ahead": [[0, 2001, 0]]},
        {"ahead": [[0, 0, 0]] * 13},
        {"secondsLeft": -1},
        plan | {"flight": "landing"},
    )
    for bad in refused:
        assert client.post(url, json=later | bad).status_code == 422
    plain = client.post(url, json=later).json()["drone"]
    assert "ahead" not in plain and "secondsLeft" not in plain


def test_hostile(client: TestClient, live: tuple[str, str], db: Session) -> None:
    path, sid = live
    url = path + "/versions"
    attacks: list[dict[str, Any]] = [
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
    ]
    for bad in attacks:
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


def test_file_clocks() -> None:
    from app.services.drone_match import Recording, match
    from app.services.errors import InvalidInputError

    pts = list(range(0, 200000, 40000))
    log = [t + 250000 for t in pts]
    log[2] += 100
    sample = Recording(
        leg=0, sha256="0" * 64, pts_us=pts, log_us=log, anchors=[(0, 0), (2, 2), (4, 4)]
    )
    aligned = match(sample)
    assert (aligned.offset_us, aligned.worst_us, aligned.log_indices) == (
        250000,
        100,
        list(range(5)),
    )
    changes: list[dict[str, Any]] = [
        dict(anchors=[(1, 1), (2, 2), (4, 4)]),
        dict(log_us=log[::-1]),
        dict(anchors=[(0, 0), (2, 2), (4, 40)]),
        dict(log_us=[*log[:-1], log[-1] + 40001]),
        dict(
            log_us=[*log[:1], log[0] + 20000, log[0] + 60000, *log[2:]],
            anchors=[(0, 0), (2, 3), (4, 5)],
        ),
    ]
    for change in changes:
        with pytest.raises(InvalidInputError):
            match(sample.model_copy(update=change))


def test_match_upload_and_build(
    client: TestClient,
    live: tuple[str, str],
    db: Session,
    storage: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import Mock

    import boto3

    from app.models import Job
    from app.services import worker_wake
    from app.storage import get_storage
    from tests.conftest import WORKER_BUCKET

    monkeypatch.setattr(worker_wake, "schedule", Mock())
    client.app.dependency_overrides[get_storage] = lambda: storage  # type: ignore[attr-defined]
    path, sid = live
    scan = db.query(SceneScan).filter_by(sensor_id=UUID(sid)).one()
    assert client.post(path + "/versions", json=frame(sid)).is_success
    clip = dict(
        leg=0,
        sha256="1" * 64,
        ptsUs=[0, 40000, 80000],
        logUs=[4960000, 5000000, 5040000],
        anchors=[[0, 0], [1, 1], [2, 2]],
    )
    second = clip | {"leg": 1, "sha256": "2" * 64}
    payload = dict(scanId=str(scan.id), sensorId=sid, clips=[clip, second])
    url = path + "/match"
    begin = f"/api/v1/captures/bundles/{scan.id}"
    info = {"name": "Drone", "kind": "video"}
    assert client.put(begin, json=info).status_code == 409
    assert client.post(url, json=payload | {"clips": [second]}).status_code == 409
    assert client.post(url, json=payload | {"clips": [clip, clip]}).status_code == 422
    assert client.post(url, json=payload | {"clips": [second, clip]}).status_code == 422
    assert client.post(url, json=payload | {"clips": [clip | {"anchors": []}]}).status_code == 422
    result = client.post(url, json=payload)
    assert result.is_success, result.text
    assert client.post(url, json=payload).json() == result.json()
    assert client.post(url, json=payload | {"clips": [clip]}).status_code == 409
    cid = result.json()["captureId"]
    assert client.put(begin, json=info).json()["id"] == cid
    base = f"/api/v1/captures/{cid}"
    file = client.put(
        base + "/bundle-upload",
        json={"filename": "capture.hexcap", "contentType": "application/x-hex-capture", "bytes": 3},
    ).json()
    tag = boto3.client("s3", region_name="us-east-1").upload_part(
        Bucket=WORKER_BUCKET,
        Key=file["storageKey"],
        UploadId=file["uploadId"],
        PartNumber=1,
        Body=b"abc",
    )["ETag"]
    done = client.post(
        base + f"/files/{file['id']}/complete", json={"parts": [{"partNumber": 1, "etag": tag}]}
    )
    assert done.is_success, done.text
    build = client.post(path.removesuffix("/drone") + "/build", json={"scanId": str(scan.id)})
    assert build.is_success, build.text
    job = db.query(Job).one()
    assert job.recipe == "photo-mesh" and str(job.capture_id) == cid


def test_off_before_parsing(client: TestClient) -> None:
    path = f"{ROOT}/{uuid4()}/drone"
    for suffix in ("", "/versions", "/match"):
        assert client.post(path + suffix, json={}).status_code == 404
    assert client.get(path + "/unknown").status_code == 404
