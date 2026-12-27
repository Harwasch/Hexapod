import base64
import io
import secrets
import struct
from typing import Any
from uuid import UUID, uuid4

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


def test_build_41_requires_a_single_scan(rooms: TestClient) -> None:
    build = {"quality": "fast", "keepImproving": True}
    empty = rooms.post(ROOT, json={"name": "Empty"}).json()["id"]
    assert rooms.post(f"{ROOT}/{empty}/build", json=build).status_code == 409

    scan = str(uuid4())
    grant = rooms.post(ROOT + "/phone", json={"name": "Old phone", "scanId": scan}).json()
    stopped = rooms.post(f"{ROOT}/phone/{scan}/stop").json()
    assert stopped["id"] == grant["sceneId"]
    result = rooms.post(f"{ROOT}/{stopped['id']}/build", json=build)
    assert result.status_code == 200
    assert result.json()["scanId"] == scan and result.json()["quality"] == "fast"


@pytest.mark.parametrize("second_stopped", [False, True])
def test_build_41_cannot_choose_another_phones_scan(
    rooms: TestClient, second_stopped: bool
) -> None:
    # Stand in for a worker keyframe on the first phone's place.
    first, place = start(rooms, [observation()])
    second, _ = start(rooms)
    matched = rooms.post(
        f"{ROOT}/phone/{second}/match", json={"keyframes": [observation(offset=1)]}
    ).json()
    assert matched["sceneId"] == place
    assert rooms.post(f"{ROOT}/phone/{first}/stop").json()["scanId"] == first
    if second_stopped:
        assert rooms.post(f"{ROOT}/phone/{second}/stop").status_code == 200
    path = f"{ROOT}/{place}"
    before = rooms.get(path + "/snapshot").json()
    response = rooms.post(path + "/build", json={"quality": "fast", "keepImproving": True})
    assert response.status_code == 409
    assert "scanId" in response.json()["detail"]
    assert rooms.get(path + "/snapshot").json() == before


def test_build_by_sensor_must_match_the_place_and_scan(rooms: TestClient) -> None:
    first, place = start(rooms, [observation()])
    path = f"{ROOT}/{place}"
    (device,) = rooms.get(path + "/sensors").json()
    assert rooms.post(f"{ROOT}/phone/{first}/stop").status_code == 200
    build = {"quality": "fast", "keepImproving": False, "sensorId": device["id"]}
    other, foreign = start(rooms, [observation(2)])
    assert rooms.post(f"{ROOT}/phone/{other}/stop").status_code == 200
    assert rooms.post(f"{ROOT}/{foreign}/build", json=build).status_code == 404
    second, target = start(rooms, [observation(offset=1)])
    assert target == place
    assert rooms.post(path + "/build", json={**build, "scanId": second}).status_code == 404
    result = rooms.post(path + "/build", json=build)
    assert result.status_code == 200 and result.json()["scanId"] == first
    assert rooms.get(path).json()["quality"] is None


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


def test_index_hides_empty_provisional_places_until_accepted(rooms: TestClient) -> None:
    scan, place = start(rooms, provisional=True)
    capture = rooms.put(
        f"/api/v1/captures/bundles/{scan}", json={"name": "Visit", "kind": "video"}
    ).json()
    params = {"captureId": capture["id"]}
    assert rooms.get(f"{ROOT}/{place}").json()["scanId"] == scan
    assert rooms.get(ROOT).json() == []
    assert rooms.get(ROOT, params=params).json() == []
    accepted = rooms.post(f"{ROOT}/phone/{scan}/match", json={"choice": "new"})
    assert accepted.json()["result"] == "new"
    assert [row["id"] for row in rooms.get(ROOT).json()] == [place]
    assert [row["id"] for row in rooms.get(ROOT, params=params).json()] == [place]


def test_pending_place_is_visible_with_published_elements(rooms: TestClient) -> None:
    _, place = start(rooms, provisional=True)
    path = f"{ROOT}/{place}/versions"
    element = {
        "id": "panel",
        "class": "wall",
        "layer": "tiles",
        "pose": IDENTITY,
        "bounds": [0, 0, 0, 1, 1, 1],
        "provenance": "observed",
        "evidenceRefs": ["frame"],
    }
    assert rooms.post(path, json={"op": "upsert", "element": element}).status_code == 200
    assert [row["id"] for row in rooms.get(ROOT).json()] == [place]
    assert rooms.post(path, json={"op": "remove", "id": "panel"}).status_code == 200
    assert rooms.get(ROOT).json() == []


def test_invalid_frame_rolls_back(rooms: TestClient) -> None:
    value = {
        "name": "Test",
        "scanId": str(uuid4()),
        "keyframes": [{"pose": IDENTITY, "patch": "x" * 40}],
    }
    assert rooms.post(ROOT + "/phone", json=value).status_code == 422
    assert not rooms.get(ROOT).json()


def test_move_is_atomic_and_knowledge_time_preserves_both_sides(rooms: TestClient) -> None:
    first, source = start(rooms, [observation()])
    second, _ = start(rooms, [observation(offset=1)])
    _, other = start(rooms, [observation(2)])
    _, target = start(rooms, [observation(offset=2)], choice="new")
    url = f"{ROOT}/{source}/scans/{second}/move"
    assert rooms.post(url, json={"sceneId": target}).status_code == 409
    stopped = rooms.post(f"{ROOT}/phone/{second}/stop").json()
    path = f"{ROOT}/{source}"
    dest = f"{ROOT}/{target}"
    before = rooms.get(path + "/snapshot").json()
    assert rooms.post(url, json={"sceneId": other}).status_code == 409
    assert rooms.get(path + "/snapshot").json() == before
    moved = rooms.post(url, json={"sceneId": target})
    assert moved.status_code == 200
    assert moved.json()["pose"] == pytest.approx([1, *IDENTITY[1:]], abs=1e-6)
    after = rooms.get(path + "/snapshot").json()
    assert [s["id"] for s in after["scans"]] == [first]
    assert (
        len(after["elements"]) == 1 and len(rooms.get(dest + "/snapshot").json()["elements"]) == 2
    )
    assert rooms.get(path + "/previews/2").status_code == 200
    # The old publisher may still be parked in Observe. A late worker
    # write must not resurrect evidence after its sensor was retired.
    late = next(e for e in before["elements"] if e["version"] == 2).copy()
    for field in ("version", "createdAt", "supersededAt"):
        late.pop(field)
    assert rooms.post(path + "/versions", json={"op": "upsert", "element": late}).status_code == 409
    params = {"as_believed_at": stopped["stoppedAt"]}
    previous = rooms.get(path + "/snapshot", params=params).json()
    assert previous["scans"] == before["scans"] and previous["elements"] == before["elements"]
    assert len(rooms.get(dest + "/snapshot", params=params).json()["scans"]) == 1
    assert rooms.delete(path).status_code == 204
    assert rooms.delete(dest).status_code == 204


def test_rebase_metric_splat() -> None:
    import gzip

    from app.services.place_transfer import rebase_tile
    from app.services.relocalize import matrix

    header = struct.pack("<4sIIBBBB", b"NGSP", 2, 1, 0, 12, 0, 0)
    raw = header + bytes(9) + bytes(range(7)) + bytes([128] * 3)
    blob = rebase_tile(gzip.compress(raw), matrix([1, 0, -1, *IDENTITY[3:]]))
    result = gzip.decompress(blob)
    assert result[16:25] == bytes.fromhex("001000 000000 00f0ff")
    assert result[25:32] == raw[25:32]


def test_checked_object_follows_its_only_scan(rooms: TestClient) -> None:
    scan, source = start(rooms, [observation()])
    _, target = start(rooms, [observation(offset=1)], choice="new")
    url = ROOT + "/" + source
    (device,) = rooms.get(url + "/sensors").json()
    key = str(uuid4())
    chair = dict(
        name="chair",
        primitive="box",
        version=1,
        minSize=[0.1] * 3,
        maxSize=[2] * 3,
        articulation=[],
        physics={},
    )
    instance = dict(
        id=key,
        version=1,
        className="chair",
        classVersion=1,
        stage="big",
        pose=IDENTITY,
        size=[1] * 3,
        bounds=[-0.5] * 3 + [0.5] * 3,
        parts=[],
        color=123,
        appearance=[0.1, 0.3, 0.8],
        match="new class",
        confidence=0.9,
        before=0.5,
        score=0.6,
        properties={},
        simulated=True,
        evidence=[dict(frame=device["id"] + ":15", score=0.6, jpeg="/9j/AA==")],
    )
    assert rooms.post(url + "/library/classes", json=chair).status_code == 201
    assert rooms.post(url + "/library/instances", json=instance).status_code == 201
    rooms.post(f"{ROOT}/phone/{scan}/stop")
    assert rooms.post(f"{url}/scans/{scan}/move", json={"sceneId": target}).status_code == 200
    (placed,) = [
        row
        for row in rooms.get(ROOT + "/" + target + "/elements").json()
        if row["class"] == "chair"
    ]
    assert (placed["id"], placed["layer"]) == ("library:" + key, "library/big")
    (checked,) = rooms.get(ROOT + "/" + target + "/library").json()["instances"]
    assert checked["id"] == key and checked["pose"] == pytest.approx([1, *IDENTITY[1:]], abs=1e-6)
    assert rooms.get(url + "/elements").json() == []
    assert rooms.get(url + "/library").json()["instances"] == []
    assert rooms.get(url + "/library/instances/1/" + key).json() == instance


def test_move_restores_the_previous_visits_object(rooms: TestClient) -> None:
    _, source = start(rooms, [observation()])
    scan, _ = start(rooms, [observation()])
    _, target = start(rooms, [observation()], choice="new")
    url = ROOT + "/" + source
    scans = rooms.get(url + "/snapshot").json()["scans"]
    for index, record in enumerate(scans):
        panel = {
            "id": "panel",
            "class": "wall",
            "layer": "tiles",
            "pose": [index, *IDENTITY[1:]],
            "bounds": [0, 0, 0, 1, 1, 1],
            "provenance": "observed",
            "evidenceRefs": [record["sensorId"] + ":8"],
        }
        assert (
            rooms.post(url + "/versions", json={"op": "upsert", "element": panel}).status_code
            == 200
        )
    rooms.post(f"{ROOT}/phone/{scan}/stop")
    assert rooms.post(f"{url}/scans/{scan}/move", json={"sceneId": target}).status_code == 200
    (restored,) = rooms.get(url + "/elements").json()[-1:]
    assert restored["id"] == "panel" and restored["pose"] == IDENTITY


def test_simulation_and_phone_admission_are_separate(
    rooms: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_phone_app_access import ADMIN, PHONE, settings

    frame = observation()
    _, operator = start(rooms, [frame])
    _, sim = start(rooms, [frame], simulated=True)
    assert sim != operator
    config = settings()
    for field in ("api_write_token", "api_phone_key_hash"):
        monkeypatch.setattr(get_settings(), field, getattr(config, field))
    monkeypatch.setattr(get_settings(), "api_phone_daily_captures", 2)

    def create() -> Any:
        return rooms.post(
            ROOT + "/phone",
            headers=PHONE,
            json={"scanId": str(uuid4()), "name": "Visit", "location": HERE, "keyframes": [frame]},
        )

    one = create()
    assert one.status_code == 201
    place = one.json()["sceneId"]
    assert place not in (sim, operator)
    assert create().json()["sceneId"] == place
    assert create().status_code == 409
    record = rooms.get(ROOT + "/" + place + "/snapshot", headers=ADMIN).json()["scans"][0]
    assert (
        rooms.post(
            f"{ROOT}/{place}/scans/{record['id']}/move", headers=PHONE, json={"sceneId": operator}
        ).status_code
        == 401
    )


def test_direct_visit_and_web_observation(rooms: TestClient) -> None:
    _, place = start(rooms, [observation()])
    scan, same = start(rooms, location=None, placeId=place, provisional=True)
    assert same == place
    reply = rooms.post(
        f"/api/v1/places/phone/{scan}/match", json={"keyframes": [observation(offset=1)]}
    )
    assert reply.json()["sceneId"] == place and reply.json()["pose"][0] == pytest.approx(-1)
    body = {"name": "Retry", "scanId": scan, "placeId": str(uuid4())}
    assert rooms.post(ROOT + "/phone", json=body).status_code == 409
    url = f"/api/v1/places/{place}/observations"
    assert rooms.post(url, json={"keyframes": []}).status_code == 422
    assert rooms.post(url, json={"keyframes": [observation(9)]}).status_code == 201
    snap = rooms.get(f"{ROOT}/{place}/snapshot").json()
    assert len(snap["scans"]) == len(snap["elements"]) == 3
    assert snap["scans"][-1]["method"] == "place-frame"


def test_joining_a_place_is_not_charged_to_the_new_place_budget(
    rooms: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_phone_app_access import PHONE, settings

    config = settings()
    for field in ("api_write_token", "api_phone_key_hash"):
        monkeypatch.setattr(get_settings(), field, getattr(config, field))
    monkeypatch.setattr(get_settings(), "api_phone_daily_captures", 2)

    def create(**extra: Any) -> Any:
        body = {"scanId": str(uuid4()), "name": "Visit", "location": HERE, **extra}
        return rooms.post(ROOT + "/phone", headers=PHONE, json=body)

    first = create(keyframes=[observation()])
    assert first.status_code == 201
    place = first.json()["sceneId"]
    for _ in range(2):
        joined = create(placeId=place, keyframes=[observation(offset=1)])
        assert joined.status_code == 201 and joined.json()["sceneId"] == place
    assert create(keyframes=[observation(3)]).status_code == 201
    assert create(keyframes=[observation(5)]).status_code == 409
    assert create(placeId=place, keyframes=[observation(offset=1)]).status_code == 201


def test_one_phone_is_one_sensor_across_scans(rooms: TestClient, db: Any) -> None:
    from app.models import CaptureDevice

    instance = str(uuid4())
    phone = {"X-Hex-Phone-Instance": instance}
    other = {"X-Hex-Phone-Instance": str(uuid4())}

    def scan(headers: dict[str, str], **extra: Any) -> Any:
        body = {"name": "Room", "scanId": str(uuid4()), "location": HERE, **extra}
        reply = rooms.post(ROOT + "/phone", json=body, headers=headers)
        assert reply.status_code == 201
        return reply

    first = scan(phone, keyframes=[observation()])
    place = first.json()["sceneId"]
    texts = [first.text]
    for headers in (phone, phone, other, {}):
        reply = scan(headers, keyframes=[observation(offset=1)])
        assert reply.json()["sceneId"] == place
        texts.append(reply.text)
    snapshot = rooms.get(f"{ROOT}/{place}/snapshot")
    roster = snapshot.json()["sensors"]
    assert len(roster) == 3
    (mine,) = [r for r in roster if len(r["aliases"]) == 2]
    assert mine["deviceId"] and len({r["deviceId"] for r in roster}) == 3
    texts.append(snapshot.text)
    poll = rooms.get(f"{ROOT}/{place}/sensors").json()
    assert len(poll) == 5
    assert {r["deviceId"] for r in poll} == {r["deviceId"] for r in roster}
    assert not any(instance in text for text in texts)
    bundle = rooms.put(
        f"/api/v1/captures/bundles/{uuid4()}",
        json={"name": "Visit", "kind": "video"},
        headers=phone,
    )
    assert bundle.status_code == 200 and instance not in bundle.text
    stored = db.get(CaptureDevice, UUID(bundle.json()["id"]))
    assert stored and len(stored.device_hash) == 64 and instance not in stored.device_hash
    bad = rooms.post(
        ROOT + "/phone",
        json={"name": "Room", "scanId": str(uuid4())},
        headers={"X-Hex-Phone-Instance": "not-a-uuid"},
    )
    assert bad.status_code == 422 and "not-a-uuid" not in bad.text


def test_moving_a_visit_rebases_its_mesh_packet_without_changing_the_bytes() -> None:
    from unittest.mock import Mock

    from app.models.base import utcnow
    from app.models.scene import ScenePreview
    from app.schemas.scene import ElementRead
    from app.services.place_transfer import belongs, rebase
    from app.services.relocalize import matrix

    sensor, replacement = uuid4(), uuid4()
    packet = b"mesh packet"
    db = Mock()
    db.get.return_value = ScenePreview(content=packet)
    row = ElementRead(
        id=f"mesh:{sensor}:7",
        layer="mesh",
        class_name="chunk",
        pose=IDENTITY,
        bounds=[0, 0, 0, 1, 1, 1],
        provenance="observed",
        evidence_refs=[str(sensor)],
        version=3,
        created_at=utcnow(),
        superseded_at=None,
    )
    assert belongs(row, sensor) and not belongs(row, replacement)
    write = rebase(db, uuid4(), uuid4(), sensor, replacement, matrix([1, *IDENTITY[1:]]), row, [])
    assert write.element and write.element.id == f"mesh:{replacement}:7"
    assert write.element.pose == [1, *IDENTITY[1:]]
    assert write.preview_base64 and base64.b64decode(write.preview_base64) == packet


def test_start_signal_excludes_private_candidates_and_stopped_scans(rooms: TestClient) -> None:
    start(rooms, provisional=True)
    first, place = start(rooms, [observation()], choice="new", provisional=True)
    revisit, _ = start(rooms, [observation()], placeId=place, provisional=True)
    path = ROOT + "/starts"
    assert rooms.get(path).json() == [[place, revisit], [place, first]]
    rooms.post(f"{ROOT}/phone/{revisit}/stop")
    assert rooms.get(path).json() == [[place, first]]


def test_pending_grant_keeps_its_phone_identity_on_retry_and_match(rooms: TestClient) -> None:
    scan = str(uuid4())
    body = {"name": "Revisit", "scanId": scan, "provisional": True}
    grant = rooms.post(ROOT + "/phone", json=body).json()
    assert grant["result"] == "pending"
    phone = UUID(grant["identity"].removeprefix("preview:"))
    assert grant["identity"] == f"preview:{phone}"
    assert rooms.post(ROOT + "/phone", json=body).json()["identity"] == grant["identity"]
    matched = rooms.post(f"{ROOT}/phone/{scan}/match", json={"choice": "new"}).json()
    assert matched["identity"] == f"sensor:{phone}"
