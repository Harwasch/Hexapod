"""A signed-in person makes a place on the website, pairs a phone and scans into it."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import CaptureFile, Job
from app.models.account import FOUNDER_ACCOUNT_ID
from app.models.enums import UploadStatus
from app.models.scene import Scene
from app.services import capture_bundles
from tests.test_customer_scanning import BUNDLE, phone, start
from tests.test_places import ROOT
from tests.test_places import rooms as rooms
from tests.test_scan_lockdown import OPERATOR, World, bearer, token
from tests.test_scan_lockdown import locked as locked
from tests.test_scan_lockdown import world as world

PLACES = "/api/v1/places"
REDEEM = PLACES + "/pairing/redeem"


@pytest.fixture
def me(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """The founder, signed in on the website instead of holding the saved key."""
    monkeypatch.setattr(get_settings(), "founder_emails", "owner@example.com")
    return bearer(token("owner-subject", email="owner@example.com"))


def create(client: TestClient, who: dict[str, str]) -> dict[str, Any]:
    reply = client.post(PLACES + "/pairing", json={"name": "LR3"}, headers=who)
    assert reply.status_code == 201, reply.text
    body: dict[str, Any] = reply.json()
    return body


def listed(client: TestClient, who: dict[str, str]) -> list[str]:
    return [row["id"] for row in client.get(ROOT, headers=who).json()]


def test_the_founders_sign_in_makes_a_place(
    locked: TestClient, db: Session, me: dict[str, str]
) -> None:
    place = create(locked, me)["placeId"]
    row = db.get(Scene, uuid.UUID(place))
    assert row is not None and row.owner_id == FOUNDER_ACCOUNT_ID
    # The same place whichever way they come in.
    assert place in listed(locked, me) and place in listed(locked, OPERATOR)
    assert locked.post(f"{PLACES}/{place}/pairing", headers=me).status_code == 201


def test_a_customers_new_place_is_theirs_alone(
    locked: TestClient, db: Session, world: World
) -> None:
    made = create(locked, world.alice)
    place = made["placeId"]
    row = db.get(Scene, uuid.UUID(place))
    assert row is not None and row.owner_id == world.alice_id
    assert place in listed(locked, world.alice)
    for other in (world.bob, OPERATOR):
        assert place not in listed(locked, other)
        assert locked.post(f"{PLACES}/{place}/pairing", headers=other).status_code == 404
        # Somebody else's account neither learns the place from its code nor uses it up.
        spent = locked.post(REDEEM, json={"code": made["code"]}, headers=phone(other))
        assert spent.status_code == 404 and place not in spent.text
    mine = locked.post(REDEEM, json={"code": made["code"]}, headers=phone(world.alice))
    assert mine.status_code == 200 and mine.json()["placeId"] == place


def test_signed_out_makes_no_place(locked: TestClient) -> None:
    assert locked.post(PLACES + "/pairing", json={"name": "X"}).status_code == 401


def test_the_place_cap_counts_places_made_on_the_website(
    locked: TestClient, world: World, me: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    held = len(listed(locked, world.alice))
    monkeypatch.setattr(get_settings(), "customer_max_places", held + 1)
    create(locked, world.alice)
    over = locked.post(PLACES + "/pairing", json={"name": "X"}, headers=world.alice)
    assert over.status_code == 429
    # The founder is not capped.
    monkeypatch.setattr(get_settings(), "customer_max_places", 0)
    create(locked, me)


@pytest.mark.parametrize("who", ["founder", "customer"])
def test_a_signed_in_phone_scans_into_it_and_the_build_starts(
    locked: TestClient, db: Session, world: World, me: dict[str, str], who: str
) -> None:
    headers = phone(me if who == "founder" else world.alice)
    place = create(locked, headers)["placeId"]
    scan = str(uuid.uuid4())
    status, grant = start(locked, headers, scan, placeId=place)
    assert status == 201 and grant["sceneId"] == place
    begun = locked.put(f"/api/v1/captures/bundles/{scan}", json=BUNDLE, headers=headers)
    assert begun.status_code == 200, begun.text
    capture = uuid.UUID(begun.json()["id"])
    assert locked.post(f"{ROOT}/phone/{scan}/stop", headers=headers).status_code == 200
    db.add(
        CaptureFile(
            capture_id=capture,
            filename="capture.hexcap",
            content_type=capture_bundles.CONTENT_TYPE,
            bytes=3,
            storage_key=f"captures/{capture}/source/capture.hexcap",
            status=UploadStatus.COMPLETE,
        )
    )
    db.commit()
    built = locked.post(
        f"{ROOT}/{place}/build",
        headers=headers,
        json={"scanId": scan},
    )
    assert built.status_code == 200, built.text
    assert db.scalar(select(Job.capture_id).where(Job.capture_id == capture)) == capture
