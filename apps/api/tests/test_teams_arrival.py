"""What people hold before Teams is switched on still works after it.

Everything here is made with the switch off, then the release's own steps run: match every
sign-in with its owner, switch on. Nothing is issued again.
"""

import hashlib
import uuid
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.scene import Scene, ScenePreview
from app.services import organizations
from tests.test_guest_scans import GUESTS, begin, finish, record
from tests.test_guest_scans import on as on
from tests.test_guest_scans import stored as stored
from tests.test_phone_history import phone as phone
from tests.test_phone_place_reads import HEADER, give_model, make, statuses
from tests.test_phone_place_reads import key as key
from tests.test_places import ROOT
from tests.test_places import rooms as rooms
from tests.test_scan_lockdown import OPERATOR, World, bearer
from tests.test_scan_lockdown import buckets as buckets
from tests.test_scan_lockdown import locked as locked
from tests.test_scan_lockdown import world as world

Switch = Callable[[], None]


@pytest.fixture
def switch(locked: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> Switch:
    settings = locked.app.state.settings  # type: ignore[attr-defined]
    assert not settings.organizations

    def on() -> None:
        organizations.sync(db, settings, write=True)
        db.commit()
        monkeypatch.setattr(settings, "organizations", True)
        monkeypatch.setattr(get_settings(), "organizations", True)
        organizations.check_sync(db, settings)

    return on


def test_the_phone_app_keeps_its_places(
    locked: TestClient, key: dict[str, str], db: Session, switch: Switch
) -> None:
    mine = {**key, HEADER: str(uuid.uuid4())}
    place = make(locked, mine)
    give_model(db, place)
    switch()
    assert statuses(locked, place, mine) == [200, 200, 200]
    assert statuses(locked, place, {**mine, HEADER: str(uuid.uuid4())}) == [401, 401, 401]
    # Another scan into the same place, and a new one.
    make(locked, mine, placeId=place)
    assert statuses(locked, make(locked, mine), mine)[0] == 200


def test_saved_keys_and_sign_ins_keep_their_places(
    locked: TestClient, world: World, db: Session, monkeypatch: pytest.MonkeyPatch, switch: Switch
) -> None:
    live = "live-service-key-" + "x" * 32
    digest = hashlib.sha256(live.encode()).hexdigest()
    monkeypatch.setattr(get_settings(), "api_service_keys", f"live={digest}")
    callers = {"saved key": OPERATOR, "live services": bearer(live), "customer": world.alice}
    before = {
        who: sorted(p["id"] for p in locked.get(ROOT, headers=h).json())
        for who, h in callers.items()
    }
    switch()
    after = {
        who: sorted(p["id"] for p in locked.get(ROOT, headers=h).json())
        for who, h in callers.items()
    }
    assert before == after and world.founder_place in after["saved key"]
    assert after["customer"] == [world.place]
    assert set(after["live services"]) == {world.founder_place, world.place}
    for place in after["live services"]:
        assert locked.get(f"{ROOT}/{place}/snapshot", headers=callers["live services"]).is_success
    assert locked.get(f"{ROOT}/{world.founder_place}/snapshot", headers=OPERATOR).is_success
    assert locked.get(f"{ROOT}/{world.place}/snapshot", headers=world.bob).status_code == 404


def test_a_visitors_scan_can_still_be_saved(
    stored: TestClient, db: Session, world: World, switch: Switch
) -> None:
    place, guest, key = begin(stored)
    capture = record(stored, db, place, guest)
    switch()
    finish(db, capture)
    assert stored.get(f"{ROOT}/{place}/snapshot", headers=guest).is_success
    assert stored.post(GUESTS + "/claim", headers=world.alice, json={"key": key}).is_success
    db.expire_all()
    assert db.get_one(Scene, uuid.UUID(place)).owner_id == world.alice_id
    assert stored.get(f"{ROOT}/{place}/snapshot", headers=world.alice).is_success
    # And one begun afterwards.
    later, visitor, _ = begin(stored)
    record(stored, db, later, visitor)


def test_a_customers_browser_keeps_a_finished_model(
    locked: TestClient, world: World, db: Session, switch: Switch
) -> None:
    place = uuid.UUID(world.place)
    key = f"places/{place}/previews/9001"
    db.add(ScenePreview(scene_id=place, version=9001, content=b"", object_key=key))
    db.commit()
    switch()
    kept = {"If-None-Match": f'"{key}"'}
    mine = locked.get(f"{ROOT}/{place}/previews/9001", headers=world.alice | kept)
    assert mine.status_code == 304 and mine.headers["cache-control"] == "private, no-cache"
    assert "X-Organization" in mine.headers["vary"]
    refused = locked.get(f"{ROOT}/{place}/previews/9001", headers=world.bob | kept)
    assert refused.status_code == 404 and "no-store" in refused.headers["cache-control"]
    listing = locked.get(ROOT, headers=world.alice)
    assert listing.headers["cache-control"] == "private, no-store"
