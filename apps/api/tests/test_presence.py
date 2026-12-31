"""When each camera was on (app/services/presence.py), read back by /activity."""

import asyncio
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.api.v1 import scenes
from app.config import Settings
from app.models.scene import Scene, Sensor, SensorPresence
from app.services import presence
from app.services.presence import Cameras, sensors

T0 = datetime(2026, 12, 20, 9, tzinfo=UTC)


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


@pytest.fixture
def room(db: Session) -> tuple[Scene, Sensor, Sensor]:
    head = Scene(id=uuid.uuid4(), name="Room")
    camera = Sensor(scene_id=head.id, name="Door", kind="tapo", simulated=True)
    phone = Sensor(scene_id=head.id, name="iPhone", kind="phone", simulated=True)
    db.add(head)
    db.flush()
    db.add_all([camera, phone])
    db.commit()
    return head, camera, phone


def spans(db: Session, head: Scene, **window: Any) -> list[tuple[float, float]]:
    rows = sensors(db, head.id, window.get("start"), window.get("end"))
    return [
        ((x.start - T0).total_seconds(), (x.end - T0).total_seconds())
        for row in rows
        for x in row.spans
    ]


def test_a_camera_seen_again_soon_was_on_in_between(
    db: Session, room: tuple[Scene, Sensor, Sensor]
) -> None:
    head, camera, phone = room
    cameras = Cameras()
    for second in (0, 2, 4, 30, 60, 600, 630):
        cameras.saw(db, [camera.id, phone.id], at(second))
    # One row for each stretch, none for the phone; its scans say when it was on.
    assert spans(db, head) == [(0, 60), (600, 630)]
    assert [row.id for row in sensors(db, head.id, None, None)] == [camera.id]
    assert spans(db, head, start=at(100)) == [(600, 630)]
    assert spans(db, head, end=at(100)) == [(0, 60)]


def test_two_api_machines_and_a_restart_carry_on_the_same_stretch(
    db: Session, room: tuple[Scene, Sensor, Sensor]
) -> None:
    head, camera, _ = room
    Cameras().saw(db, [camera.id], at(0))
    Cameras().saw(db, [camera.id], at(5))
    Cameras().saw(db, [camera.id], at(60))
    assert spans(db, head) == [(0, 60)]


def test_polls_every_two_seconds_write_every_twenty(
    db: Session, room: tuple[Scene, Sensor, Sensor], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, camera, _ = room
    execute = Mock(wraps=db.execute)
    monkeypatch.setattr(db, "execute", execute)
    cameras = Cameras()
    for second in range(0, 60, 2):
        cameras.saw(db, [camera.id], at(second))
    assert execute.call_count == 3


def test_unknown_and_removed_cameras_leave_nothing(
    db: Session, room: tuple[Scene, Sensor, Sensor]
) -> None:
    _, camera, _ = room
    camera.retired = True
    db.commit()
    Cameras().saw(db, [camera.id, uuid.uuid4()], at(0))
    assert db.scalar(select(func.count()).select_from(SensorPresence)) == 0


def test_the_roster_still_answers_when_the_note_fails(
    db: Session, room: tuple[Scene, Sensor, Sensor], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, camera, _ = room

    def broken(*_: Any, **__: Any) -> None:
        raise OperationalError("insert", {}, Exception("gone"))

    with monkeypatch.context() as patch:
        patch.setattr(db, "execute", broken)
        Cameras().saw(db, [camera.id], at(0))


@pytest.fixture
def cameras(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(presence, "CAMERAS", Cameras())
    yield


def test_the_roster_poll_is_what_activity_reads_back(
    client: TestClient, db: Session, room: tuple[Scene, Sensor, Sensor], cameras: None
) -> None:
    head, camera, _ = room

    async def present() -> list[tuple[uuid.UUID, uuid.UUID]]:
        return [(head.id, camera.id)]

    app: Any = client.app
    app.dependency_overrides[scenes.room_sensors] = present
    assert client.get("/api/v1/scenes/active").json() == [str(head.id)]
    [row] = client.get(f"/api/v1/scenes/{head.id}/activity").json()["sensors"]
    assert row["id"] == str(camera.id) and len(row["spans"]) == 1


def test_callers_that_ask_together_share_one_room_read(monkeypatch: pytest.MonkeyPatch) -> None:
    config, other = Settings(), Settings()
    reads: list[Settings] = []
    clock = [100.0]

    async def read(settings: Settings) -> list[tuple[UUID, UUID]]:
        reads.append(settings)
        await asyncio.sleep(0)
        return [(uuid4(), uuid4())]

    monkeypatch.setattr(scenes, "read_rooms", read)
    monkeypatch.setattr(scenes, "monotonic", lambda: clock[0])
    rooms = scenes.RoomReads()

    async def check() -> None:
        gone = asyncio.create_task(rooms(config))
        await asyncio.sleep(0)
        gone.cancel()
        first, second = await asyncio.gather(rooms(config), rooms(config))
        assert first == second and len(reads) == 1
        place, camera = first[0]
        assert rooms.recent(place) == {camera}
        assert not rooms.recent(uuid4())
        await rooms(other)
        assert reads == [config, other]
        await rooms(other)
        clock[0] += scenes.ROOMS_S
        assert not rooms.recent(place)
        await rooms(other)
        assert len(reads) == 3

    asyncio.run(check())
