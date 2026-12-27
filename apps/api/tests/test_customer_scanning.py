"""A signed-in customer scans with the phone app: what they make is theirs, and standing in
the same room as somebody else's scan shows them nothing of it."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Capture
from app.models.scene import Scene, SceneScan
from app.services import epochs
from tests.test_places import HERE, ROOT, observation
from tests.test_places import rooms as rooms
from tests.test_scan_lockdown import OPERATOR, World
from tests.test_scan_lockdown import locked as locked
from tests.test_scan_lockdown import world as world

BUNDLE = {"name": "Room", "kind": "video", "metadata": {"bundleVersion": 1}}


def phone(who: dict[str, str]) -> dict[str, str]:
    return {**who, "X-Hex-Phone-Instance": str(uuid.uuid4())}


def start(
    client: TestClient, who: dict[str, str], scan: str, **more: object
) -> tuple[int, dict[str, object]]:
    body = {"name": "Room", "scanId": scan, "location": HERE, "keyframes": [observation(0)]}
    answer = client.post(f"{ROOT}/phone", json={**body, **more}, headers=who)
    return answer.status_code, answer.json()


def test_a_customers_scan_and_upload_are_theirs(
    locked: TestClient, db: Session, world: World
) -> None:
    alice, scan = phone(world.alice), str(uuid.uuid4())
    # The founder has a scan of this very room. It is neither joined nor offered.
    status, made = start(locked, alice, scan)
    assert status == 201, made
    assert made["sceneId"] != world.founder_place and not made.get("suggestion")
    place = db.get(Scene, uuid.UUID(str(made["sceneId"])))
    assert place is not None and place.owner_id == world.alice_id
    # A lost reply is retried and answers the same place.
    assert start(locked, alice, scan)[1]["sceneId"] == made["sceneId"]
    history = locked.post("/api/v1/places/phone/history", json={}, headers=alice).json()
    assert scan in str(history)
    url = f"/api/v1/captures/bundles/{scan}"
    begun = locked.put(url, json=BUNDLE, headers=alice)
    assert begun.status_code == 200, begun.text
    capture = db.get(Capture, uuid.UUID(begun.json()["id"]))
    assert capture is not None and capture.owner_id == world.alice_id
    assert locked.get(f"/api/v1/captures/{capture.id}", headers=alice).status_code == 200
    assert locked.post(f"{ROOT}/phone/{scan}/stop", headers=alice).status_code == 200
    # Nobody else, with the scan's id in hand, reaches any of it.
    for other in (phone(world.bob), OPERATOR):
        assert start(locked, other, scan)[0] == 404
        assert locked.put(url, json=BUNDLE, headers=other).status_code == 404
        diff = locked.post(f"{url}/diff", json={"scanId": scan, "files": []}, headers=other)
        assert diff.status_code == 404
        assert locked.post(f"{ROOT}/phone/{scan}/stop", headers=other).status_code == 404
        offered = locked.post(
            "/api/v1/places/phone/history", json={"scanIds": [scan]}, headers=other
        )
        assert offered.status_code == 200 and scan not in offered.text


def test_a_customer_cannot_scan_into_anothers_place(locked: TestClient, world: World) -> None:
    for place in (world.founder_place, world.place):
        assert start(locked, phone(world.bob), str(uuid.uuid4()), placeId=place)[0] == 404


def test_a_customers_place_is_never_offered_to_another_customer(
    locked: TestClient, db: Session, world: World
) -> None:
    status, mine = start(locked, phone(world.alice), str(uuid.uuid4()))
    assert status == 201
    status, theirs = start(locked, phone(world.bob), str(uuid.uuid4()))
    assert status == 201 and theirs["sceneId"] != mine["sceneId"]
    assert not theirs.get("suggestion")


def test_the_daily_scan_cap_counts_new_scans_not_retries(
    locked: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "customer_daily_scans", 1)
    alice, scan = phone(world.alice), str(uuid.uuid4())
    assert start(locked, alice, scan)[0] == 201
    assert start(locked, alice, scan)[0] == 201
    assert start(locked, alice, str(uuid.uuid4()))[0] == 429


def test_a_capture_joins_only_its_owners_sites(db: Session, world: World) -> None:
    capture = Capture(name="Bob", slug="bob-near-alice", kind="video")
    capture.metadata_ = {"siteId": str(world.site)}
    db.add(capture)
    db.commit()
    assert epochs.requested_site(db, capture) is None
    capture.owner_id = world.alice_id
    db.commit()
    assert epochs.requested_site(db, capture) is not None
    assert db.get(SceneScan, uuid.UUID(world.scan)) is not None
