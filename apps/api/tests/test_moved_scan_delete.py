"""A scan that changed places is deleted from every place it was in, not only the last."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1 import draw as draw_api
from app.api.v1.places import baseline, cover_version
from app.config import get_settings
from app.models import Capture
from app.models.account import DeletionReceipt
from app.models.base import utcnow
from app.models.draw import DrawView
from app.models.enums import CaptureKind
from app.models.scene import Element, Revision, Scene, SceneEvent, ScenePreview, SceneScan, Sensor
from app.models.scene_library import LibraryEntry
from app.scripts import merge_places as merge
from app.services import blob_store, model_proposals, place_retention
from app.services.errors import ConflictError, NotFoundError
from app.storage import S3Storage
from app.worker import mesh_publish
from tests.test_delete_sweep import OLD, left, purge, put
from tests.test_places import ROOT, observation, start
from tests.test_places import rooms as rooms
from tests.test_scan_mesh import levels


@pytest.fixture(autouse=True)
def _offloaded(monkeypatch: pytest.MonkeyPatch, storage: S3Storage) -> Iterator[None]:
    from app.api.v1 import scenes

    monkeypatch.setattr(scenes, "realign_without_upload", lambda *_: None)
    monkeypatch.setattr(get_settings(), "preview_offload", True)
    monkeypatch.setattr(blob_store, "OFFLOAD_MIN_BYTES", 1)
    monkeypatch.setattr(blob_store, "get_storage", lambda: storage)
    yield


def ids(db: Session, place: str) -> set[str]:
    of = select(Revision.element_id).where(Revision.scene_id == UUID(place))
    return {i for i in db.scalars(of) if i}


def moved(rooms: TestClient, db: Session, tmp_path: Path) -> tuple[str, str, str, str, str]:
    """Two scans in a place, the second with a finished model, then moved to another.
    (kept scan, moved scan, its old sensor, old place, new place)"""
    first, source = start(rooms, [observation()])
    second, _ = start(rooms, [observation(offset=1)])
    _, target = start(rooms, [observation(offset=2)], choice="new")
    assert rooms.post(f"{ROOT}/phone/{second}/stop").status_code == 200
    scan = db.get_one(SceneScan, UUID(second))
    sensor = str(scan.sensor_id)
    capture = Capture(slug=f"hex-{second}", name="Room", kind=CaptureKind.VIDEO)
    db.add(capture)
    db.flush()
    scan.capture_id = capture.id
    db.commit()
    mesh_publish.publish(db, capture.id, uuid.uuid4(), levels(tmp_path / "a", [0]))
    db.commit()
    move(rooms, second, source, target)
    db.expire_all()
    return first, second, sensor, source, target


def move(rooms: TestClient, scan: str, source: str, target: str) -> None:
    done = rooms.post(f"{ROOT}/{source}/scans/{scan}/move", json={"sceneId": target})
    assert done.status_code == 200, done.text


def age(db: Session, scan: str) -> None:
    db.get_one(SceneScan, UUID(scan)).deleted_at = utcnow() - OLD
    db.commit()


def assert_gone(db: Session, scan: str, sensor: str, place: str) -> None:
    """Nothing of the scan, nor its old sensor, is left in the place it was moved from."""
    assert not [i for i in ids(db, place) if sensor in i]
    assert not [e.id for e in db.scalars(select(Element)) if sensor in e.id]
    assert db.get(Sensor, UUID(sensor)) is None
    assert not [e.id for e in db.scalars(select(SceneEvent)) if scan in str(e.payload)]


def test_a_deleted_scan_leaves_the_history_of_the_place_it_was_moved_from(
    rooms: TestClient, db: Session, storage: S3Storage, tmp_path: Path
) -> None:
    first, second, sensor, source, target = moved(rooms, db, tmp_path)
    before = ids(db, source)
    old = {i for i in before if sensor in i}
    assert {i.split(":")[0] for i in old} == {"kf", "real"}
    versions = list(
        db.scalars(
            select(Revision.version).where(
                Revision.scene_id == UUID(source), Revision.element_id.in_(old)
            )
        )
    )
    copies = [f"scenes/{source}/mcp/mesh/{v}.glb" for v in versions]
    put(storage, *copies, f"scenes/{source}/mcp/frames/1/image.jpg")
    stays = [f"scenes/{source}/mcp/frames/1/image.jpg"]
    age(db, second)

    counts = purge(db, storage)

    assert_gone(db, second, sensor, source)
    assert left(storage) == stays and counts["objectsRemaining"] == 0
    previews = select(ScenePreview.version).where(ScenePreview.scene_id == UUID(source))
    assert not set(db.scalars(previews)) & set(versions)
    # The other scan's part of the place, and both places, are as they were.
    assert ids(db, source) == before - old
    assert db.get(Scene, UUID(target)) is not None
    shown = rooms.get(f"{ROOT}/{source}/snapshot").json()
    assert [s["id"] for s in shown["scans"]] == [first] and len(shown["elements"]) == 1
    earlier = {"as_believed_at": shown["scans"][0]["startedAt"]}
    assert rooms.get(f"{ROOT}/{source}/snapshot", params=earlier).status_code == 200
    assert db.scalars(select(DeletionReceipt)).one().subject_id == UUID(second)


def test_deleting_its_last_place_clears_the_first_one_too(
    rooms: TestClient, db: Session, storage: S3Storage, tmp_path: Path
) -> None:
    first, second, sensor, source, target = moved(rooms, db, tmp_path)
    place_retention.delete_place(db, db.get_one(Scene, UUID(target)), utcnow() - OLD)
    db.commit()
    counts = purge(db, storage)
    assert counts["places"] == 1 and db.get(Scene, UUID(target)) is None
    assert_gone(db, second, sensor, source)
    assert left(storage) == []
    assert db.get(SceneScan, UUID(first)) is not None


def test_deleting_the_place_it_left_keeps_the_scan(
    rooms: TestClient, db: Session, storage: S3Storage, tmp_path: Path
) -> None:
    _, second, _, source, target = moved(rooms, db, tmp_path)
    place_retention.delete_place(db, db.get_one(Scene, UUID(source)), utcnow() - OLD)
    db.commit()
    before = ids(db, target)
    purge(db, storage)
    assert db.get(Scene, UUID(source)) is None
    scan = db.get_one(SceneScan, UUID(second))
    assert scan.capture_id is not None and ids(db, target) == before
    assert len(left(storage)) == 1


def test_a_scan_moved_twice_leaves_both(
    rooms: TestClient, db: Session, storage: S3Storage, tmp_path: Path
) -> None:
    _, second, sensor, source, target = moved(rooms, db, tmp_path)
    middle = str(db.get_one(SceneScan, UUID(second)).sensor_id)
    _, last = start(rooms, [observation(offset=3)], choice="new")
    move(rooms, second, target, last)
    db.expire_all()
    age(db, second)
    purge(db, storage)
    assert_gone(db, second, sensor, source)
    assert_gone(db, second, middle, target)
    assert left(storage) == []


def test_a_folded_place_loses_its_copy_and_cannot_be_unfolded(
    rooms: TestClient, db: Session, storage: S3Storage
) -> None:
    first, place = start(rooms, [observation()])
    second, old = start(rooms, [observation(offset=1)], choice="new")
    for scan in (first, second):
        assert rooms.post(f"{ROOT}/phone/{scan}/stop").status_code == 200
    sensor = str(db.get_one(SceneScan, UUID(second)).sensor_id)
    event = merge.apply(db, *next(iter(merge.plan(db))))
    db.commit()
    age(db, second)
    purge(db, storage)
    assert_gone(db, second, sensor, old)
    index = {row["id"]: row for row in rooms.get(ROOT).json()}
    assert old not in index or index[old]["mergedInto"] == place
    with pytest.raises(ConflictError, match="Unknown merge"):
        merge.undo(db, event)


def test_an_undone_fold_still_deletes_from_both_places(
    rooms: TestClient, db: Session, storage: S3Storage
) -> None:
    first, place = start(rooms, [observation()])
    second, old = start(rooms, [observation(offset=1)], choice="new")
    for scan in (first, second):
        assert rooms.post(f"{ROOT}/phone/{scan}/stop").status_code == 200
    event = merge.apply(db, *next(iter(merge.plan(db))))
    db.commit()
    there = str(db.get_one(SceneScan, UUID(second)).sensor_id)
    merge.undo(db, event)
    db.commit()
    back = str(db.get_one(SceneScan, UUID(second)).sensor_id)
    assert back != there
    age(db, second)
    purge(db, storage)
    assert_gone(db, second, there, place)
    assert_gone(db, second, back, old)


def test_the_window_is_still_seven_days(
    rooms: TestClient, db: Session, storage: S3Storage, tmp_path: Path
) -> None:
    _, second, _, source, _ = moved(rooms, db, tmp_path)
    db.get_one(SceneScan, UUID(second)).deleted_at = utcnow() - timedelta(days=6)
    db.commit()
    before = ids(db, source)
    purge(db, storage)
    assert ids(db, source) == before


def reads(rooms: TestClient, place: str, at: str) -> dict[str, Any]:
    """Everything a viewer can ask a place about its past and present."""
    url = f"{ROOT}/{place}"

    def get(path: str, **params: str) -> Any:
        answer = rooms.get(url + path, params=params)
        assert answer.status_code == 200, answer.text
        return answer.json()

    index = {row["id"]: row for row in rooms.get(ROOT).json()}
    history = get("/history", at=at)
    del history["end"]  # the time of asking
    return {
        "now": get("/snapshot"),
        "then": get("/snapshot", as_believed_at=at),
        "at": get("/snapshot", at=at),
        "history": history,
        "events": get("/events"),
        "cover": index[place]["thumbnailVersion"],
    }


def test_a_deleted_scan_is_hidden_at_once_where_it_was_and_comes_back(
    rooms: TestClient, db: Session, storage: S3Storage, tmp_path: Path
) -> None:
    first, second, sensor, source, target = moved(rooms, db, tmp_path)
    left_at = db.scalars(select(SceneEvent.time).where(SceneEvent.kind == "departed")).one()
    then = (left_at - timedelta(milliseconds=1)).isoformat()
    of_scan = select(ScenePreview.version).join(
        Revision,
        (Revision.scene_id == ScenePreview.scene_id) & (Revision.version == ScenePreview.version),
    )
    versions = list(
        db.scalars(
            of_scan.where(Revision.scene_id == UUID(source), Revision.element_id.contains(sensor))
        )
    )
    assert len(versions) == 2
    before = reads(rooms, source, then)
    assert second in str(before["then"]) and sensor in str(before["history"])

    assert rooms.delete(f"{ROOT}/{target}/scans/{second}").status_code == 204

    after = reads(rooms, source, then)
    assert sensor not in str(after) and second not in str(after)
    assert [s["id"] for s in after["then"]["scans"]] == [first]
    assert [e["kind"] for e in after["events"]] == [e["kind"] for e in before["events"]]
    for version in versions:
        for kind in ("previews", "thumbnail"):
            assert rooms.get(f"{ROOT}/{source}/{kind}/{version}").status_code == 404
    assert second not in str(rooms.get(f"{ROOT}/{target}/events").json())

    assert rooms.post(f"{ROOT}/{target}/scans/{second}/restore").status_code == 200
    assert reads(rooms, source, then) == before
    assert rooms.get(f"{ROOT}/{source}/previews/{versions[0]}").status_code == 200


def test_deleting_its_last_place_hides_it_in_the_first(
    rooms: TestClient, db: Session, tmp_path: Path
) -> None:
    _, second, sensor, source, target = moved(rooms, db, tmp_path)
    left_at = db.scalars(select(SceneEvent.time).where(SceneEvent.kind == "departed")).one()
    then = (left_at - timedelta(milliseconds=1)).isoformat()
    before = reads(rooms, source, then)
    assert rooms.delete(f"{ROOT}/{target}").status_code == 204
    after = str(reads(rooms, source, then))
    assert sensor not in after and second not in after
    assert rooms.post(f"{ROOT}/{target}/restore").status_code == 200
    assert reads(rooms, source, then) == before


def test_a_folded_places_copy_is_hidden_and_never_matched(rooms: TestClient, db: Session) -> None:
    """A fold leaves the first place's own copy current, not only in its history."""
    first, place = start(rooms, [observation()])
    second, old = start(rooms, [observation(offset=1)], choice="new")
    for scan in (first, second):
        assert rooms.post(f"{ROOT}/phone/{scan}/stop").status_code == 200
    merge.apply(db, *next(iter(merge.plan(db))))
    db.commit()
    assert baseline(db, UUID(old)) and cover_version(db, UUID(old))
    assert rooms.get(f"{ROOT}/{old}/snapshot").json()["elements"]
    assert rooms.delete(f"{ROOT}/{place}/scans/{second}").status_code == 204
    db.expire_all()
    assert rooms.get(f"{ROOT}/{old}/snapshot").json()["elements"] == []
    assert baseline(db, UUID(old)) == [] and cover_version(db, UUID(old)) is None
    index = {row["id"]: row for row in rooms.get(ROOT).json()}
    assert old not in index or index[old]["thumbnailVersion"] is None


def test_pictures_judged_or_drawn_from_a_deleted_scan_are_hidden(
    rooms: TestClient, db: Session, storage: S3Storage, tmp_path: Path
) -> None:
    first, second, sensor, source, target = moved(rooms, db, tmp_path)
    run = uuid.uuid4()
    root = f"scenes/{source}/agent/judge/{run}"
    kept = str(db.get_one(SceneScan, UUID(first)).sensor_id)
    pairs = [
        {"ref": f"kf:{sid}:1", "photo": f"{root}/{i}-photo.jpg", "render": f"{root}/{i}-render.jpg"}
        for i, sid in enumerate((kept, sensor))
    ]
    overlay = f"scenes/{source}/mcp/feedback/{run}/0.png"
    judged = {"at": "", "renders": pairs, "overlays": [overlay], "regions": []}
    for key, data in ((f"judge/{run}", judged), ("feedback", {"run": str(run)})):
        db.add(LibraryEntry(scene_id=UUID(source), kind="agent", key=key, version=1, data=data))
    for sid in (kept, sensor):
        db.add(drawn(UUID(source), UUID(sid)))
    db.commit()

    def seen() -> tuple[int, int, int]:
        db.expire_all()
        rows = list(db.scalars(select(DrawView).where(DrawView.scene_id == UUID(source))))
        return (
            len(model_proposals.renders(db, storage, UUID(source), run)),
            len(model_proposals.feedback(db, storage, UUID(source))["overlays"]),
            len(draw_api.shown(db, UUID(source), rows)),
        )

    assert seen() == (2, 1, 2)
    assert rooms.delete(f"{ROOT}/{target}/scans/{second}").status_code == 204
    assert seen() == (1, 0, 1)
    hidden = db.scalars(
        select(DrawView.id).where(DrawView.source_sensor_ids.contains([UUID(sensor)]))
    ).one()
    with pytest.raises(NotFoundError):
        draw_api.find_shown(db, UUID(source), hidden)
    assert rooms.post(f"{ROOT}/{target}/scans/{second}/restore").status_code == 200
    assert seen() == (2, 1, 2)


def drawn(place: UUID, sensor: UUID) -> DrawView:
    now = utcnow()
    return DrawView(
        scene_id=place,
        idempotency_key=uuid.uuid4(),
        request={},
        camera={},
        status="done",
        stage="done",
        created_at=now,
        deadline=now,
        reserved_micros=0,
        skipped=[],
        source_sensor_ids=[sensor],
    )
