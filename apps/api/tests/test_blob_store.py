"""Finished models live in object storage under their place's prefix when that is on."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.base import utcnow
from app.models.scene import Scene, ScenePreview
from app.services import blob_store, place_frames
from app.storage.null import NullStorage
from app.storage.s3 import S3Storage
from app.worker import mesh_publish
from app.worker.config import default_worker_id
from tests.test_phone_app_access import ADMIN
from tests.test_scan_mesh import BLOCKS, block_files, client, levels, mesh_place, with_blocks
from tests.worker_stages import tiny_glb

__all__ = ["client"]

BIG = b"glTF" + b"G" * blob_store.OFFLOAD_MIN_BYTES
SMALL = b"tiny"


@pytest.fixture(autouse=True)
def offload_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(blob_store, "enabled", lambda: True)


def place(db: Session) -> Scene:
    scene = Scene(id=uuid4(), name="Yard")
    db.add(scene)
    db.flush()
    return scene


def test_large_preview_goes_to_its_place_prefix(db: Session, storage: S3Storage) -> None:
    scene = place(db)
    row = blob_store.add_model(db, scene.id, 7, BIG, storage=storage)
    db.commit()
    assert row.object_key == f"places/{scene.id}/previews/7"
    assert row.content == b""
    assert row.size_bytes == len(BIG)
    assert storage.get_object(row.object_key) == BIG
    assert blob_store.read(row, storage=storage) == BIG
    url = blob_store.presigned_url(row, storage=storage)
    assert url is not None and f"places/{scene.id}/previews/7" in url


def test_small_preview_stays_inline(db: Session, storage: S3Storage) -> None:
    scene = place(db)
    row = blob_store.add_model(db, scene.id, 1, SMALL, storage=storage)
    db.commit()
    assert row.object_key is None
    assert blob_store.read(row, storage=storage) == SMALL
    assert blob_store.presigned_url(row, storage=storage) is None
    assert storage.list_objects(blob_store.place_prefix(scene.id)).objects == ()


def test_without_storage_everything_stays_inline(db: Session) -> None:
    scene = place(db)
    row = blob_store.add_model(db, scene.id, 1, BIG, storage=NullStorage())
    assert row.object_key is None and row.content == BIG


def test_copy_is_a_new_object_under_the_other_place(db: Session, storage: S3Storage) -> None:
    source, dest = place(db), place(db)
    original = blob_store.add_model(db, source.id, 3, BIG, storage=storage)
    copy = blob_store.copy_preview(db, original, dest.id, 9, storage=storage)
    db.commit()
    assert copy.object_key == f"places/{dest.id}/previews/9"
    assert storage.get_object(copy.object_key) == BIG
    # Deleting the source leaves the copy readable.
    blob_store.delete_previews(db, source.id, storage=storage)
    db.commit()
    assert storage.get_object(copy.object_key) == BIG


def test_delete_removes_objects_only_after_commit(db: Session, storage: S3Storage) -> None:
    scene = place(db)
    blob_store.add_model(db, scene.id, 1, BIG, storage=storage)
    blob_store.add_model(db, scene.id, 2, SMALL, storage=storage)
    db.commit()
    key = blob_store.preview_key(scene.id, 1)

    assert blob_store.delete_previews(db, scene.id, [1, 2], storage=storage) == 2
    db.rollback()
    assert storage.head_object(key) is not None
    assert db.scalars(select(ScenePreview.version).where(ScenePreview.scene_id == scene.id)).all()

    assert blob_store.delete_previews(db, scene.id, [1], storage=storage) == 1
    db.commit()
    assert storage.head_object(key) is None
    assert blob_store.delete_previews(db, scene.id, [], storage=storage) == 0


def test_delete_place_objects_clears_the_prefix(db: Session, storage: S3Storage) -> None:
    scene, other = place(db), place(db)
    for version in (1, 2, 3):
        blob_store.add_model(db, scene.id, version, BIG, storage=storage)
    blob_store.add_model(db, other.id, 1, BIG, storage=storage)
    db.commit()
    assert blob_store.delete_place_objects(scene.id, storage=storage) == 3
    assert storage.list_objects(blob_store.place_prefix(scene.id)).objects == ()
    assert len(storage.list_objects(blob_store.place_prefix(other.id)).objects) == 1


def test_a_published_model_is_served_from_storage_and_can_redirect(
    db: Session,
    storage: S3Storage,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    client: TestClient,
) -> None:
    monkeypatch.setattr(blob_store, "get_storage", lambda: storage)
    monkeypatch.setattr(blob_store, "OFFLOAD_MIN_BYTES", 1)
    head, _scan, capture = mesh_place(db)
    mesh_publish.publish(db, capture.id, uuid4(), levels(tmp_path / "a", [0]))
    db.commit()
    row = db.scalars(select(ScenePreview).where(ScenePreview.scene_id == head.id)).one()
    assert row.object_key == f"places/{head.id}/previews/{row.version}"
    assert row.content == b""
    url = f"/api/v1/scenes/{head.id}/previews/{row.version}"
    served = client.get(url, headers=ADMIN)
    assert served.status_code == 200 and served.content == tiny_glb(10)

    client.app.state.settings.preview_redirect = True  # type: ignore[attr-defined]
    moved = client.get(url, headers=ADMIN, follow_redirects=False)
    assert moved.status_code == 307
    assert row.object_key in moved.headers["location"]
    assert moved.headers["cache-control"] == "private, no-store"


def test_a_stored_model_in_blocks_is_read_in_parts_only(
    db: Session,
    storage: S3Storage,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    client: TestClient,
) -> None:
    monkeypatch.setattr(blob_store, "get_storage", lambda: storage)
    monkeypatch.setattr(blob_store, "OFFLOAD_MIN_BYTES", 1)
    head, _scan, capture = mesh_place(db)
    mesh_publish.publish(db, capture.id, uuid4(), with_blocks(levels(tmp_path / "a", [0])))
    db.commit()
    (element,) = block_files(db, head.id)
    row = db.get(ScenePreview, (head.id, element.version))
    assert row is not None and row.object_key and row.size_bytes == len(BLOCKS)
    assert storage.get_object(row.object_key) == BLOCKS

    def unread(*_: object, **__: object) -> bytes:
        raise AssertionError("the whole model was read")

    monkeypatch.setattr(blob_store, "read", unread)
    url = element.url or ""
    part = client.get(url, headers={**ADMIN, "Range": "bytes=100-199"})
    assert part.status_code == 206 and part.content == BLOCKS[100:200]
    assert part.headers["content-range"] == f"bytes 100-199/{len(BLOCKS)}"
    # With links to the bucket on, the bucket answers the part.
    client.app.state.settings.preview_redirect = True  # type: ignore[attr-defined]
    moved = client.get(url, headers={**ADMIN, "Range": "bytes=0-9"}, follow_redirects=False)
    assert moved.status_code == 307


def test_a_browser_keeps_a_finished_model_but_asks_before_each_use(
    db: Session,
    storage: S3Storage,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    client: TestClient,
) -> None:
    monkeypatch.setattr(blob_store, "get_storage", lambda: storage)
    monkeypatch.setattr(blob_store, "OFFLOAD_MIN_BYTES", 1)
    head, scan, capture = mesh_place(db)
    mesh_publish.publish(db, capture.id, uuid4(), levels(tmp_path / "a", [0]))
    db.add(ScenePreview(scene_id=head.id, version=9001, content=b"photo"))
    db.commit()
    row = db.scalars(select(ScenePreview).where(ScenePreview.object_key.is_not(None))).one()
    url = f"/api/v1/scenes/{head.id}/previews/{row.version}"
    first = client.get(url, headers=ADMIN)
    assert first.headers["cache-control"] == "private, no-cache"
    kept = {**ADMIN, "If-None-Match": f'"other", {first.headers["etag"]}'}

    def unread(*_: object, **__: object) -> bytes:
        raise AssertionError("the model was read again")

    monkeypatch.setattr(blob_store, "read", unread)
    again = client.get(url, headers=kept)
    assert again.status_code == 304 and again.content == b""
    assert again.headers["etag"] == first.headers["etag"]
    monkeypatch.undo()
    # A photo in the row is never kept.
    photo = client.get(f"/api/v1/scenes/{head.id}/previews/9001", headers=ADMIN)
    assert photo.headers["cache-control"] == "private, no-store" and "etag" not in photo.headers
    # A deleted scan's model is gone, whatever the browser still holds.
    scan.deleted_at = utcnow()
    db.commit()
    assert client.get(url, headers=kept).status_code == 404


def test_the_tool_link_to_a_moved_model_holds_its_bytes(
    db: Session, storage: S3Storage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(blob_store, "get_storage", lambda: storage)
    monkeypatch.setattr(blob_store, "OFFLOAD_MIN_BYTES", 1)
    head, _scan, capture = mesh_place(db)
    mesh_publish.publish(db, capture.id, uuid4(), levels(tmp_path / "a", [0]))
    db.commit()
    row = db.scalars(select(ScenePreview).where(ScenePreview.scene_id == head.id)).one()
    assert row.object_key and row.content == b""
    place_frames.photo_mesh(db, storage, head.id, None)
    linked = f"{place_frames.prefix(head.id)}mesh/{row.version}.glb"
    assert storage.get_object(linked) == tiny_glb(10)


def test_offload_script_moves_old_inline_rows(db: Session, storage: S3Storage) -> None:
    from app.scripts import offload_previews

    scene = place(db)
    db.add(ScenePreview(scene_id=scene.id, version=1, content=BIG))
    db.add(ScenePreview(scene_id=scene.id, version=2, content=SMALL))
    # A large photo keyframe is not a model: its readers want it in the row.
    db.add(ScenePreview(scene_id=scene.id, version=3, content=b"T2KF" + BIG))
    db.commit()
    found = offload_previews.candidates(db, blob_store.OFFLOAD_MIN_BYTES)
    assert [(v, n) for _, v, n in found] == [(1, len(BIG))]
    assert offload_previews.move(db, storage, scene.id, 1) == len(BIG)
    db.expire_all()
    row = db.get(ScenePreview, (scene.id, 1))
    assert row is not None and row.content == b"" and row.object_key
    assert blob_store.read(row, storage=storage) == BIG
    assert offload_previews.move(db, storage, scene.id, 1) == 0
    assert offload_previews.candidates(db, blob_store.OFFLOAD_MIN_BYTES) == []


def test_offload_run_moves_one_place_then_checks_what_moved(
    db: Session,
    storage: S3Storage,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from contextlib import nullcontext

    from app.scripts import offload_previews

    monkeypatch.setattr("app.db.get_session_factory", lambda: lambda: nullcontext(db))
    monkeypatch.setattr("app.storage.factory.get_storage", lambda: storage)
    body = b"M" * blob_store.OFFLOAD_MIN_BYTES
    model = b"glTF" + (2).to_bytes(4, "little") + (len(body) + 12).to_bytes(4, "little") + body
    first, other = place(db), place(db)
    for scene in (first, other):
        db.add(ScenePreview(scene_id=scene.id, version=1, content=model))
    db.commit()
    ids = [first.id, other.id]

    def inline() -> list[object]:
        return [scene for scene, *_ in offload_previews.candidates(db, 1)]

    offload_previews.main(["--place", str(ids[0])])
    assert "nothing moved\n0 model(s) in storage" in capsys.readouterr().out
    assert set(inline()) == set(ids)

    offload_previews.main(["--place", str(ids[0]), "--apply"])
    out = capsys.readouterr().out
    assert "1 model(s) in storage read back, 0 wrong\nOFFLOAD-PREVIEWS-OK" in out
    assert not any(str(i) in out for i in ids)
    assert inline() == [ids[1]]

    key = blob_store.preview_key(ids[0], 1)
    for damage in (
        lambda: storage.put_object(key, model[:-1], "x"),
        lambda: storage.delete_object(key),
    ):
        damage()
        with pytest.raises(SystemExit):
            offload_previews.main([])
        assert "1 wrong" in capsys.readouterr().out

    monkeypatch.setattr(blob_store, "enabled", lambda: False)
    with pytest.raises(SystemExit, match="PREVIEW_OFFLOAD is off"):
        offload_previews.main(["--place", str(ids[1]), "--apply"])
    assert inline() == [ids[1]]


def test_off_by_default_writes_nothing_to_storage(
    db: Session, storage: S3Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.undo()
    assert Settings(_env_file=None).preview_offload is False
    monkeypatch.setattr(blob_store, "enabled", lambda: False)
    scene = place(db)
    row = blob_store.add_model(db, scene.id, 1, BIG, storage=storage)
    db.commit()
    assert row.object_key is None and row.content == BIG
    assert storage.list_objects(blob_store.place_prefix(scene.id)).objects == ()


def test_a_rolled_back_delete_never_deletes_on_a_later_commit(
    db: Session, storage: S3Storage
) -> None:
    scene = place(db)
    row = blob_store.add_model(db, scene.id, 1, BIG, storage=storage)
    db.commit()
    blob_store.delete_previews(db, scene.id, storage=storage)
    db.rollback()
    place(db)
    db.commit()
    assert blob_store.read(row, storage=storage) == BIG


def test_a_savepoint_neither_deletes_early_nor_after_its_rollback(
    db: Session, storage: S3Storage
) -> None:
    scene = place(db)
    row = blob_store.add_model(db, scene.id, 1, BIG, storage=storage)
    db.commit()
    key = blob_store.preview_key(scene.id, 1)
    with db.begin_nested():
        blob_store.delete_previews(db, scene.id, storage=storage)
    assert storage.head_object(key) is not None  # released, not committed
    db.rollback()
    db.commit()
    assert storage.head_object(key) is not None
    nested = db.begin_nested()
    blob_store.delete_previews(db, scene.id, storage=storage)
    nested.rollback()
    db.commit()
    assert blob_store.read(row, storage=storage) == BIG
    with db.begin_nested():
        blob_store.delete_previews(db, scene.id, storage=storage)
    db.commit()
    assert storage.head_object(key) is None


def test_builds_in_modal_containers_never_share_a_lease_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MODAL_TASK_ID", "ta-one")
    one = default_worker_id()
    monkeypatch.setenv("MODAL_TASK_ID", "ta-two")
    assert one.startswith("ta-one:") and default_worker_id() != one
