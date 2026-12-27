from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.account import FOUNDER_ACCOUNT_ID
from app.services import phone_history
from tests.test_places import HERE, ROOT, observation
from tests.test_places import rooms as rooms

URL = "/api/v1/places/phone/history"


@pytest.fixture
def phone(rooms: TestClient, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    from tests.test_phone_app_access import PHONE, settings

    config = settings()
    for field in ("api_write_token", "api_phone_key_hash"):
        monkeypatch.setattr(get_settings(), field, getattr(config, field))
    return dict(PHONE)


def visit(rooms: TestClient, headers: dict[str, str], **extra: Any) -> str:
    scan = str(uuid4())
    body = {"name": "Room", "scanId": scan, "location": HERE, **extra}
    assert rooms.post(ROOT + "/phone", json=body, headers=headers).status_code == 201
    return scan


def test_history_is_scoped_to_the_installation(rooms: TestClient, phone: dict[str, str]) -> None:
    mine = {**phone, "X-Hex-Phone-Instance": str(uuid4())}
    theirs = {**phone, "X-Hex-Phone-Instance": str(uuid4())}
    first = visit(rooms, mine, keyframes=[observation()])
    second = visit(rooms, mine, keyframes=[observation(offset=1)])
    other = visit(rooms, theirs, keyframes=[observation(offset=1)])
    legacy = visit(rooms, phone, keyframes=[observation(7)])
    bundle = uuid4()
    capture = rooms.put(
        f"/api/v1/captures/bundles/{bundle}", json={"name": "Walk", "kind": "video"}, headers=mine
    ).json()
    # The scan's own archive folds into the scan's row.
    linked = rooms.put(
        f"/api/v1/captures/bundles/{second}", json={"name": "Room", "kind": "video"}, headers=mine
    ).json()
    reply = rooms.post(URL, json={"scanIds": [], "captureIds": []}, headers=mine)
    assert reply.status_code == 200
    body = reply.json()
    assert body["nextCursor"] is None
    keys = [r.get("scanId") or r.get("captureId") for r in body["scans"]]
    assert keys == [capture["id"], second, first]
    assert other not in reply.text and legacy not in reply.text and linked["id"] not in keys
    row = body["scans"][1]
    assert row["placeId"] and row["name"] == "Room" and row["simulated"] is False
    # Offered legacy ids are looked up and authorized one by one.
    offered = rooms.post(URL, json={"scanIds": [legacy], "captureIds": []}, headers=mine).json()
    assert legacy in [r.get("scanId") for r in offered["scans"]]
    # A shared key with no installation and no ids gets nothing, never everyone.
    empty = rooms.post(URL, json={"scanIds": [], "captureIds": []}, headers=phone).json()
    assert empty == {"scans": [], "nextCursor": None}
    assert mine["X-Hex-Phone-Instance"] not in reply.text


def test_cursor_pages_newest_first_until_exhausted(
    rooms: TestClient, phone: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(phone_history, "PAGE", 2)
    mine = {**phone, "X-Hex-Phone-Instance": str(uuid4())}
    monkeypatch.setattr(get_settings(), "api_phone_daily_captures", 50)
    made = [visit(rooms, mine, keyframes=[observation(seed)]) for seed in range(5)]
    seen: list[str] = []
    cursor = None
    while True:
        page = rooms.post(
            URL, json={"scanIds": [], "captureIds": [], "cursor": cursor}, headers=mine
        )
        assert page.status_code == 200
        seen += [r["scanId"] for r in page.json()["scans"]]
        cursor = page.json()["nextCursor"]
        if not cursor:
            break
    assert seen == made[::-1]
    bad = rooms.post(URL, json={"scanIds": [], "captureIds": [], "cursor": "%%"}, headers=mine)
    assert bad.status_code == 422


def test_deleted_visits_leave_history(rooms: TestClient, phone: dict[str, str]) -> None:
    from tests.test_phone_app_access import ADMIN

    mine = {**phone, "X-Hex-Phone-Instance": str(uuid4())}
    scan = visit(rooms, mine, keyframes=[observation()])
    place = rooms.post(URL, json={}, headers=mine).json()["scans"][0]["placeId"]
    assert rooms.delete(f"/api/v1/places/{place}", headers=ADMIN).status_code == 204
    assert rooms.post(URL, json={"scanIds": [scan]}, headers=mine).json()["scans"] == []


def test_upload_diff_lists_live_items_and_never_another_phones(
    rooms: TestClient, phone: dict[str, str]
) -> None:
    from tests.test_phone_app_access import ADMIN

    mine = {**phone, "X-Hex-Phone-Instance": str(uuid4())}
    theirs = {**phone, "X-Hex-Phone-Instance": str(uuid4())}
    scan = visit(rooms, mine, keyframes=[observation()])
    place = rooms.post(URL, json={}, headers=mine).json()["scans"][0]["placeId"]
    sensor = rooms.get(f"{ROOT}/{place}/snapshot", headers=ADMIN).json()["scans"][0]["sensorId"]
    frame = observation(2)
    for key, layer, kind in (
        (f"kf:{sensor}:1300", "photo", "keyframe"),
        (f"mesh:{sensor}:7", "mesh", "chunk"),
    ):
        live = {
            "op": "upsert",
            "expectedVersion": 0,
            "previewBase64": frame["patch"],
            "element": {
                "id": key,
                "class": kind,
                "layer": layer,
                "pose": frame["pose"],
                "bounds": [0, 0, 0, 1, 1, 1],
                "provenance": "observed",
                "evidenceRefs": [sensor],
            },
        }
        assert rooms.post(f"{ROOT}/{place}/versions", json=live, headers=ADMIN).status_code == 200
    url = f"/api/v1/captures/bundles/{scan}/diff"
    body = {"scanId": scan, "files": [{"path": "frames.jsonl", "bytes": 10}]}
    reply = rooms.post(url, json=body, headers=mine)
    assert reply.status_code == 200
    data = reply.json()
    assert data["have"] == []
    assert sorted(k["id"] for k in data["live"]["keyframes"]) == [
        f"kf:{sensor}:1300",
        f"kf:{sensor}:start0",
    ]
    assert data["live"]["depthFrames"] == [1300]
    assert data["live"]["meshChunks"][0]["anchor"] == 7
    foreign = rooms.post(url, json=body, headers=theirs).json()
    assert foreign == {
        "videoPieces": True,
        "have": [],
        "live": {"keyframes": [], "meshChunks": [], "depthFrames": []},
    }


def test_offered_ids_cannot_override_installation_or_phone_origin() -> None:
    from unittest.mock import MagicMock

    from app.models import Capture
    from app.models.base import utcnow
    from app.models.scene import Scene, SceneScan
    from app.schemas.scene import HistoryQuery
    from app.services.phone_access import ORIGIN

    now = utcnow()
    place = Scene(id=uuid4(), phone_owned=True, name="Other phone")
    scan = SceneScan(id=uuid4(), device_hash="other", started_at=now)
    foreign = Capture(id=uuid4(), slug="other", created_at=now, metadata_={"origin": ORIGIN})
    private = Capture(id=uuid4(), slug="private", created_at=now, metadata_={})
    query = HistoryQuery(scan_ids=[scan.id], capture_ids=[foreign.id, private.id])
    for device in ("mine", None):
        db = MagicMock()
        db.execute.return_value.tuples.side_effect = [
            [(scan, place, False)],
            [(foreign, "other"), (private, None)],
        ]
        assert phone_history.rows(db, device, query, phone=True, owner=FOUNDER_ACCOUNT_ID) == []


def test_legacy_offered_id_is_claimed_once_and_never_replayed(
    rooms: TestClient, phone: dict[str, str], db: Session
) -> None:
    from app.models import CaptureDevice
    from app.models.scene import SceneScan

    mine = {**phone, "X-Hex-Phone-Instance": str(uuid4())}
    theirs = {**phone, "X-Hex-Phone-Instance": str(uuid4())}
    # Made before installation binding: the shared key with no header.
    legacy = visit(rooms, phone, keyframes=[observation(3)])
    archive = rooms.put(
        f"/api/v1/captures/bundles/{legacy}", json={"name": "Room", "kind": "video"}, headers=phone
    ).json()["id"]
    lone = rooms.put(
        f"/api/v1/captures/bundles/{uuid4()}", json={"name": "Walk", "kind": "video"}, headers=phone
    ).json()["id"]
    offer = {"scanIds": [legacy], "captureIds": [lone]}
    # No installation named: an offered UUID alone proves nothing.
    assert rooms.post(URL, json=offer, headers=phone).json()["scans"] == []
    first = rooms.post(URL, json=offer, headers=mine).json()["scans"]
    assert {r.get("scanId") or r.get("captureId") for r in first} == {legacy, lone}
    db.expire_all()
    scan = db.get(SceneScan, UUID(legacy))
    assert scan is not None and scan.device_hash is not None
    for capture in (archive, lone):
        bound = db.get(CaptureDevice, UUID(capture))
        assert bound is not None and bound.device_hash == scan.device_hash
    # A second phone replaying the same UUIDs after the claim gets nothing.
    assert rooms.post(URL, json=offer, headers=theirs).json()["scans"] == []
    assert rooms.post(URL, json=offer, headers=phone).json()["scans"] == []
    # The claimant keeps it without offering anything, and its upload too.
    again = rooms.post(URL, json={}, headers=mine).json()["scans"]
    assert {r.get("scanId") or r.get("captureId") for r in again} == {legacy, lone}
    url = f"/api/v1/captures/bundles/{legacy}"
    assert rooms.put(url, json={"name": "Room", "kind": "video"}, headers=theirs).status_code == 404


def test_losing_archive_claim_cannot_bind_legacy_visit(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import MagicMock

    from app.models.scene import SceneScan

    db = MagicMock()
    db.scalar.return_value = None
    scan = SceneScan(id=uuid4(), capture_id=uuid4())
    monkeypatch.setattr(phone_history, "claim_capture", lambda *_: False)
    assert not phone_history.claim_scan(db, scan, "mine")
    assert scan.device_hash is None
