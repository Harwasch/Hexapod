"""Large previews live in object storage under their place's prefix; small ones in the row."""

from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.scene import Scene, ScenePreview
from app.services import blob_store
from app.storage.null import NullStorage
from app.storage.s3 import S3Storage
from app.worker import mesh_publish
from tests.test_phone_app_access import ADMIN
from tests.test_scan_mesh import client, levels, mesh_place
from tests.worker_stages import tiny_glb

__all__ = ["client"]

BIG = b"G" * blob_store.OFFLOAD_MIN_BYTES
SMALL = b"tiny"


def place(db: Session) -> Scene:
    scene = Scene(id=uuid4(), name="Yard")
    db.add(scene)
    db.flush()
    return scene


def test_large_preview_goes_to_its_place_prefix(db: Session, storage: S3Storage) -> None:
    scene = place(db)
    row = blob_store.add_preview(db, scene.id, 7, BIG, storage=storage)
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
    row = blob_store.add_preview(db, scene.id, 1, SMALL, storage=storage)
    db.commit()
    assert row.object_key is None
    assert blob_store.read(row, storage=storage) == SMALL
    assert blob_store.presigned_url(row, storage=storage) is None
    assert storage.list_objects(blob_store.place_prefix(scene.id)).objects == ()


def test_without_storage_everything_stays_inline(db: Session) -> None:
    scene = place(db)
    row = blob_store.add_preview(db, scene.id, 1, BIG, storage=NullStorage())
    assert row.object_key is None and row.content == BIG


def test_copy_is_a_new_object_under_the_other_place(db: Session, storage: S3Storage) -> None:
    source, dest = place(db), place(db)
    original = blob_store.add_preview(db, source.id, 3, BIG, storage=storage)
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
    blob_store.add_preview(db, scene.id, 1, BIG, storage=storage)
    blob_store.add_preview(db, scene.id, 2, SMALL, storage=storage)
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
        blob_store.add_preview(db, scene.id, version, BIG, storage=storage)
    blob_store.add_preview(db, other.id, 1, BIG, storage=storage)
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


def test_offload_script_moves_old_inline_rows(db: Session, storage: S3Storage) -> None:
    from app.scripts import offload_previews

    scene = place(db)
    db.add(ScenePreview(scene_id=scene.id, version=1, content=BIG))
    db.add(ScenePreview(scene_id=scene.id, version=2, content=SMALL))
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
