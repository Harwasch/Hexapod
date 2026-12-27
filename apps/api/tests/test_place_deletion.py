from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.base import utcnow
from app.models.scene import Element, Revision, Scene, SceneScan
from app.services import place_retention
from tests.test_places import ROOT, observation, start
from tests.test_places import rooms as rooms

PLACES = "/api/v1/places"


def mesh(sensor: str, anchor: int) -> dict[str, Any]:
    return {
        "op": "upsert",
        "expectedVersion": 0,
        "previewBase64": "AQEAAAAAAAAAAA==",
        "element": {
            "id": f"mesh:{sensor}:{anchor}",
            "class": "chunk",
            "layer": "mesh",
            "pose": [0, 0, 0, 0, 0, 0, 1],
            "bounds": [0, 0, 0, 1, 1, 1],
            "provenance": "observed",
            "evidenceRefs": [sensor],
        },
    }


def two_visits(rooms: TestClient) -> tuple[str, str, str, dict[str, Any]]:
    first, place = start(rooms, [observation()])
    second, same = start(rooms, [observation(offset=1)])
    assert same == place
    snapshot = rooms.get(f"{ROOT}/{place}/snapshot").json()
    sensor = next(s["sensorId"] for s in snapshot["scans"] if s["id"] == second)
    assert rooms.post(f"{ROOT}/{place}/versions", json=mesh(sensor, 7)).status_code == 200
    for scan in (first, second):
        assert rooms.post(f"{ROOT}/phone/{scan}/stop").status_code == 200
    return place, first, second, rooms.get(f"{ROOT}/{place}/snapshot").json()


def test_deleting_a_visit_hides_its_evidence_until_restored(rooms: TestClient) -> None:
    place, first, second, before = two_visits(rooms)
    assert len(before["elements"]) == 3
    assert rooms.delete(f"{PLACES}/{place}/scans/{second}").status_code == 204
    after = rooms.get(f"{ROOT}/{place}/snapshot").json()
    assert [s["id"] for s in after["scans"]] == [first]
    assert len(after["elements"]) == 1 and len(after["sensors"]) == 1
    hidden = [e for e in before["elements"] if e not in after["elements"]]
    for element in hidden:
        assert rooms.get(f"{ROOT}/{place}/previews/{element['version']}").status_code == 404
        assert rooms.get(f"{ROOT}/{place}/thumbnail/{element['version']}").status_code == 404
    assert len(rooms.get(f"{ROOT}/{place}/sensors").json()) == 1
    assert rooms.get(f"{ROOT}/{place}").json()["visitCount"] == 1
    assert rooms.post(f"{ROOT}/phone/{second}/stop").status_code == 404
    # Late live writes from the deleted visit are refused.
    sensor = next(s["sensorId"] for s in before["scans"] if s["id"] == second)
    assert rooms.post(f"{ROOT}/{place}/versions", json=mesh(sensor, 8)).status_code == 409
    restored = rooms.post(f"{PLACES}/{place}/scans/{second}/restore")
    assert restored.status_code == 200
    assert rooms.get(f"{ROOT}/{place}/snapshot").json()["elements"] == before["elements"]


def test_deleting_a_place_hides_it_everywhere(rooms: TestClient) -> None:
    place, _, _, before = two_visits(rooms)
    assert rooms.delete(f"{PLACES}/{place}").status_code == 204
    assert rooms.get(f"{ROOT}/{place}/snapshot").status_code == 404
    assert rooms.get(ROOT).json() == []
    assert rooms.get(f"{ROOT}/{place}/thumbnail/1").status_code == 404
    sensor = before["sensors"][0]["id"]
    assert rooms.get(f"{ROOT}/{place}/sensors/{sensor}").status_code == 404
    # It no longer attracts matches or direct joins.
    assert start(rooms, [observation(offset=1)])[1] != place
    body = {"name": "Visit", "scanId": str(uuid4()), "placeId": place}
    assert rooms.post(ROOT + "/phone", json=body).status_code == 404
    assert rooms.post(f"{PLACES}/{place}/restore").status_code == 200
    assert rooms.get(f"{ROOT}/{place}/snapshot").json()["scans"] == before["scans"]


def test_restore_window_and_purge(rooms: TestClient, db: Session) -> None:
    place, first, second, _ = two_visits(rooms)
    assert rooms.delete(f"{PLACES}/{place}/scans/{second}").status_code == 204
    old = utcnow() - timedelta(days=8)
    row = db.get(SceneScan, UUID(second))
    assert row
    sensor = row.sensor_id
    from app.models.scene import SceneEvent

    event = SceneEvent(
        scene_id=UUID(place),
        sensor_id=sensor,
        time=old,
        kind="change",
        element_refs=[],
        payload={},
        version=4,
    )
    db.add(event)
    row.deleted_at = old
    db.commit()
    gone = rooms.post(f"{PLACES}/{place}/scans/{second}/restore")
    assert gone.status_code == 410 and gone.json()["code"] == "purge_due"
    dry = place_retention.purge(db)
    assert dry == {"places": 0, "scans": 1, "elements": 2}
    db.rollback()
    assert db.get(SceneScan, UUID(second))
    place_retention.purge(db, write=True)
    db.commit()
    assert db.get(SceneScan, UUID(second)) is None
    db.refresh(event)
    assert event.sensor_id is None
    left = db.scalars(select(Element.id).where(Element.scene_id == UUID(place))).all()
    assert left and not [i for i in left if str(sensor) in i]
    assert not db.scalars(
        select(Revision.element_id).where(Revision.element_id.like(f"%{sensor}%"))
    ).all()
    assert len(rooms.get(f"{ROOT}/{place}/snapshot").json()["scans"]) == 1
    # Places go whole.
    assert rooms.delete(f"{PLACES}/{place}").status_code == 204
    head = db.get(Scene, UUID(place))
    assert head
    head.deleted_at = old
    db.commit()
    # An older parent must not cascade through a younger visit.
    assert place_retention.purge(db, write=True)["places"] == 0
    remaining = db.get(SceneScan, UUID(first))
    assert remaining
    remaining.deleted_at = old
    db.commit()
    assert place_retention.purge(db, write=True)["places"] == 1
    db.commit()
    assert db.get(Scene, UUID(place)) is None


def test_delete_and_restore_are_owner_only(rooms: TestClient, monkeypatch: Any) -> None:
    from app.config import get_settings
    from tests.test_phone_app_access import PHONE, settings

    place, _, second, _ = two_visits(rooms)
    config = settings()
    for field in ("api_write_token", "api_phone_key_hash"):
        monkeypatch.setattr(get_settings(), field, getattr(config, field))
    for method, url in (
        ("delete", f"{PLACES}/{place}"),
        ("delete", f"{PLACES}/{place}/scans/{second}"),
        ("post", f"{PLACES}/{place}/restore"),
        ("post", f"{PLACES}/{place}/scans/{second}/restore"),
    ):
        assert getattr(rooms, method)(url, headers=PHONE).status_code == 401
        assert getattr(rooms, method)(url).status_code == 401


def test_running_registered_scan_cannot_be_trashed() -> None:
    from unittest.mock import Mock

    import pytest

    from app.services.errors import ConflictError

    with pytest.raises(ConflictError):
        place_retention.delete_scan(Mock(), SceneScan(result="matched"))
