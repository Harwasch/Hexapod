"""Where a scene preview's bytes live: in its row, or, when large, in object storage.

`scene_previews.content` held every preview inline, including each finished model's GLB
levels (40-80 MB a level). Database storage costs ~19x object storage, and every view of
a model pulled it out of Postgres. A preview of at least `OFFLOAD_MIN_BYTES` is now
written to the private bucket under its place's prefix and the row keeps only the key
(`object_key`, with `content` empty); smaller previews -- photo keyframes, live mesh
chunks -- stay inline, where the readers that scan many of them at once expect them.

Every key is under `places/<scene_id>/`, so a credential scoped to one place's prefix
covers all of its objects, and a full delete of a place is one prefix.

Writes go to storage before the row is flushed, so a row never names a missing object;
a transaction that then rolls back leaves an orphan object under the place's prefix,
which a prefix delete of that place removes. Deletes are the other way round: rows go in
the caller's transaction, their objects only once it commits.

Without configured storage (tests, a checkout with no MinIO) everything stays inline,
exactly as before this module.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Iterable
from uuid import UUID

from sqlalchemy import delete, event, select
from sqlalchemy.orm import Session

from app.models.scene import ScenePreview
from app.storage import ObjectStorage
from app.storage.factory import get_storage

log = logging.getLogger("twin.blob_store")

#: Previews at least this large go to object storage. Mesh levels are megabytes; photo
#: keyframes and live mesh chunks are tens of kilobytes and stay in the row.
OFFLOAD_MIN_BYTES = 1024 * 1024
CONTENT_TYPE = "application/octet-stream"


def place_prefix(scene_id: UUID) -> str:
    return f"places/{scene_id}/"


def preview_key(scene_id: UUID, version: int) -> str:
    return f"{place_prefix(scene_id)}previews/{version}"


def _storage(storage: ObjectStorage | None) -> ObjectStorage:
    return storage if storage is not None else get_storage()


def add_preview(
    db: Session,
    scene_id: UUID,
    version: int,
    content: bytes,
    *,
    storage: ObjectStorage | None = None,
) -> ScenePreview:
    """Add the preview row for (`scene_id`, `version`), offloading large bytes."""
    store = _storage(storage)
    if len(content) >= OFFLOAD_MIN_BYTES and store.available:
        key = preview_key(scene_id, version)
        store.put_object(key, content, CONTENT_TYPE)
        row = ScenePreview(
            scene_id=scene_id, version=version, content=b"", object_key=key, size_bytes=len(content)
        )
    else:
        row = ScenePreview(
            scene_id=scene_id, version=version, content=content, size_bytes=len(content)
        )
    db.add(row)
    return row


def read(row: ScenePreview, *, storage: ObjectStorage | None = None) -> bytes:
    """A preview's bytes, wherever they are."""
    if row.object_key:
        return _storage(storage).get_object(row.object_key)
    return row.content


def presigned_url(
    row: ScenePreview, *, expires_in: int = 900, storage: ObjectStorage | None = None
) -> str | None:
    """A short-lived GET link for an offloaded preview; None for an inline one."""
    if not row.object_key:
        return None
    return _storage(storage).presign_get(row.object_key, expires_in=expires_in)


def copy_preview(
    db: Session,
    source: ScenePreview,
    scene_id: UUID,
    version: int,
    *,
    storage: ObjectStorage | None = None,
) -> ScenePreview:
    """The same bytes at another place's version: an object is copied under the new
    place's prefix, never shared, so deleting one place cannot break the other."""
    store = _storage(storage)
    if source.object_key:
        key = preview_key(scene_id, version)
        store.copy_object(store.bucket, source.object_key, key)
        row = ScenePreview(
            scene_id=scene_id,
            version=version,
            content=b"",
            object_key=key,
            size_bytes=source.size_bytes,
        )
        db.add(row)
        return row
    return add_preview(db, scene_id, version, source.content, storage=store)


def delete_previews(
    db: Session,
    scene_id: UUID,
    versions: Collection[int] | None = None,
    *,
    storage: ObjectStorage | None = None,
) -> int:
    """Delete a place's preview rows (all of them when `versions` is None) in the
    caller's transaction, and their objects once it commits. Returns rows deleted."""
    where = [ScenePreview.scene_id == scene_id]
    if versions is not None:
        if not versions:
            return 0
        where.append(ScenePreview.version.in_(list(versions)))
    keys = [k for k in db.scalars(select(ScenePreview.object_key).where(*where)) if k]
    result = db.execute(delete(ScenePreview).where(*where))
    if keys:
        store = _storage(storage)
        event.listen(db, "after_commit", lambda _s: delete_objects(keys, storage=store), once=True)
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


def delete_objects(keys: Iterable[str], *, storage: ObjectStorage | None = None) -> None:
    """Best effort: an object that will not delete is logged, never raised."""
    store = _storage(storage)
    if not store.available:
        return
    for key in keys:
        try:
            store.delete_object(key)
        except Exception as error:
            log.warning("blob_store: could not delete %s: %s", key, type(error).__name__)


def delete_place_objects(scene_id: UUID, *, storage: ObjectStorage | None = None) -> int:
    """Every object under a place's prefix: what a full delete of the place calls after
    its rows are gone. Returns how many were deleted."""
    store = _storage(storage)
    if not store.available:
        return 0
    deleted, token = 0, None
    while True:
        page = store.list_objects(place_prefix(scene_id), continuation_token=token)
        keys = [item.key for item in page.objects]
        delete_objects(keys, storage=store)
        deleted += len(keys)
        if not page.is_truncated:
            return deleted
        token = page.next_continuation_token
