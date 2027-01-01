"""The app that isn't signed in draws the finished model of the places made on that phone.

It holds only the phone key every copy of the app carries, so the key alone opens nothing:
the installation must be one the place was made on or paired with.
"""

from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.account import Account
from app.models.base import utcnow
from app.models.scene import Scene, ScenePreview
from tests.test_phone_history import phone as phone
from tests.test_places import HERE, ROOT, observation
from tests.test_places import rooms as rooms
from tests.test_scan_lockdown import locked as locked

HEADER = "X-Hex-Phone-Instance"


@pytest.fixture
def key(locked: TestClient, phone: dict[str, str]) -> dict[str, str]:
    assert get_settings().scan_lockdown == "full"
    return phone


def make(rooms: TestClient, headers: dict[str, str], **extra: object) -> str:
    body = {
        "name": "Room",
        "scanId": str(uuid4()),
        "location": HERE,
        "keyframes": [observation()],
        **extra,
    }
    made = rooms.post("/api/v1/places/phone", json=body, headers=headers)
    assert made.status_code == 201, made.text
    place: str = made.json().get("sceneId") or made.json()["placeId"]
    return place


def reads(place: str) -> list[str]:
    return [f"{ROOT}/{place}/snapshot", f"{ROOT}/{place}/previews/1", f"{ROOT}/{place}/activity"]


def statuses(rooms: TestClient, place: str, headers: dict[str, str]) -> list[int]:
    return [rooms.get(url, headers=headers).status_code for url in reads(place)]


def give_model(db: Session, place: str) -> None:
    if db.get(ScenePreview, (UUID(place), 1)) is None:
        db.add(ScenePreview(scene_id=UUID(place), version=1, content=b"glTF", size_bytes=4))
        db.commit()


def test_a_phone_reads_the_places_made_on_it(
    locked: TestClient, key: dict[str, str], db: Session
) -> None:
    mine = {**key, HEADER: str(uuid4())}
    place = make(locked, mine)
    give_model(db, place)
    assert statuses(locked, place, mine) == [200, 200, 200]
    # As the app spells it.
    assert locked.get(f"{ROOT}/{place.upper()}/snapshot", headers=mine).status_code == 200


def test_the_shared_key_alone_or_another_phone_reads_nothing(
    locked: TestClient, key: dict[str, str], db: Session
) -> None:
    mine, theirs = ({**key, HEADER: str(uuid4())} for _ in range(2))
    place = make(locked, mine)
    give_model(db, place)
    make(locked, theirs)
    for headers in (key, theirs, {**mine, "Authorization": "Bearer wrong"}, {HEADER: mine[HEADER]}):
        assert statuses(locked, place, headers) == [401, 401, 401]
    # Naming a place to scan into it proves nothing about being allowed to see it.
    make(locked, theirs, placeId=place, keyframes=[observation(offset=1)])
    assert statuses(locked, place, theirs) == [401, 401, 401]
    assert locked.get(reads(place)[0], headers={**mine, HEADER: "x"}).status_code == 401


def test_it_opens_only_those_reads_and_only_while_the_place_is_theirs(
    locked: TestClient, key: dict[str, str], db: Session
) -> None:
    mine = {**key, HEADER: str(uuid4())}
    place = make(locked, mine)
    give_model(db, place)
    for path in ("", "/sensors", "/elements", "/events", "/history", "/alerts", "/agent"):
        assert locked.get(f"{ROOT}/{place}{path}", headers=mine).status_code == 401, path
    assert locked.get(ROOT, headers=mine).status_code == 401
    assert locked.patch(f"{ROOT}/{place}", headers=mine, json={}).status_code in (401, 403)
    assert locked.delete(f"{ROOT}/{place}", headers=mine).status_code in (401, 403)

    row = db.get_one(Scene, UUID(place))
    row.phone_owned = False
    db.commit()
    assert statuses(locked, place, mine) == [401, 401, 401]
    row.phone_owned, row.deleted_at = True, utcnow()
    db.commit()
    assert statuses(locked, place, mine) == [401, 401, 401]
    # A customer's place stays theirs, even one this phone made before.
    someone = Account(id=uuid4())
    db.add(someone)
    db.flush()
    row.deleted_at, row.owner_id = None, someone.id
    db.commit()
    assert statuses(locked, place, mine) == [404, 404, 404]
