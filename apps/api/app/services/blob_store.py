"""Where a finished model's bytes live: in its preview row, or in object storage.

`scene_previews.content` held every preview inline, including each finished model's GLB
levels (40-80 MB a level). Database storage costs ~19x object storage, and every view of
a model pulled it out of Postgres. With `PREVIEW_OFFLOAD=true` a model level of at least
`OFFLOAD_MIN_BYTES` is written to the private bucket under its place's prefix and the row
keeps only the key (`object_key`, with `content` empty).

Only models: `mesh_publish` is the one writer that calls `add_model`. Photo keyframes and
live mesh chunks stay inline whatever their size, because their readers (matching, the
coarse mesh, the held-out split) read `content` straight from the row.

The switch is off by default because it is one-way for older code: a release without this
module serves an offloaded row as an empty body. Rows already offloaded stay readable
with the switch off, so turning it back off is safe; rolling the code back is not.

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
from pathlib import Path
from uuid import UUID

from sqlalchemy import LargeBinary, bindparam, delete, event, func, select
from sqlalchemy.orm import Session, SessionTransaction

from app.config import get_settings
from app.models.scene import ScenePreview
from app.storage import ObjectStorage
from app.storage.factory import get_storage

log = logging.getLogger("twin.blob_store")

#: Model levels at least this large go to object storage; a tiny one is not worth a fetch.
OFFLOAD_MIN_BYTES = 1024 * 1024
CONTENT_TYPE = "application/octet-stream"
#: `Session.info` key: objects to delete once the session's transaction commits.
_DOOMED = "blob_store.doomed"


def enabled() -> bool:
    return get_settings().preview_offload


def place_prefix(scene_id: UUID) -> str:
    return f"places/{scene_id}/"


def preview_key(scene_id: UUID, version: int) -> str:
    return f"{place_prefix(scene_id)}previews/{version}"


#: Bytes per query when a model is read in pieces.
PIECE = 8 << 20


def _storage(storage: ObjectStorage | None) -> ObjectStorage:
    return storage if storage is not None else get_storage()


def add_model(
    db: Session,
    scene_id: UUID,
    version: int,
    content: bytes,
    *,
    storage: ObjectStorage | None = None,
) -> ScenePreview:
    """Add a model level's preview row, its bytes in object storage where that is on."""
    store = _storage(storage)
    if enabled() and len(content) >= OFFLOAD_MIN_BYTES and store.available:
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


def add_model_file(
    db: Session, scene_id: UUID, version: int, path: Path, *, storage: ObjectStorage | None = None
) -> ScenePreview:
    """`add_model` for a file too large to hold: a model in detail blocks is hundreds of MB."""
    store = _storage(storage)
    size = path.stat().st_size
    if not (enabled() and size >= OFFLOAD_MIN_BYTES and store.available):
        return add_model(db, scene_id, version, path.read_bytes(), storage=store)
    key = preview_key(scene_id, version)
    store.upload_file(key, path, CONTENT_TYPE)
    row = ScenePreview(
        scene_id=scene_id, version=version, content=b"", object_key=key, size_bytes=size
    )
    db.add(row)
    return row


def read_part(
    row: ScenePreview, start: int, length: int, *, storage: ObjectStorage | None = None
) -> bytes:
    """At most `length` bytes of a preview from byte `start`, without reading the rest."""
    if row.object_key:
        return _storage(storage).get_object_range(row.object_key, start, length)
    return row.content[start : start + length]


def read(row: ScenePreview, *, storage: ObjectStorage | None = None) -> bytes:
    """A preview's bytes, wherever they are."""
    if row.object_key:
        return _storage(storage).get_object(row.object_key)
    return row.content


def read_in_pieces(db: Session, scene_id: UUID, version: int) -> bytes | None:
    """A stored preview's bytes, for a caller short of memory; None when there is none.

    An inline model travels as text of twice its size, and the connection keeps a buffer
    that large afterwards. Reading it in pieces keeps the buffer at a piece.
    """
    of = (ScenePreview.scene_id == scene_id, ScenePreview.version == version)
    found = db.execute(
        select(ScenePreview.object_key, func.length(ScenePreview.content)).where(*of)
    ).one_or_none()
    if found is None:
        return None
    key, size = found
    if key:
        return _storage(None).get_object(key)
    piece = func.substring(ScenePreview.content, bindparam("start"), PIECE, type_=LargeBinary)
    return b"".join(
        db.execute(select(piece).where(*of), {"start": start}).scalar_one()
        for start in range(1, size + 1, PIECE)
    )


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
    return add_model(db, scene_id, version, source.content, storage=store)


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
        _delete_on_commit(db, keys, _storage(storage))
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


def _delete_on_commit(db: Session, keys: list[str], store: ObjectStorage) -> None:
    """Delete `keys` when the session's outermost transaction commits, and never if any of
    it rolls back: a rolled-back delete leaves its rows, which must keep their objects.
    A partial rollback (a savepoint) forgets every key, since an orphan can be swept later
    and a deleted object cannot be brought back."""
    if _DOOMED not in db.info:
        db.info[_DOOMED] = []
        event.listen(db, "after_commit", _committed)
        event.listen(db, "after_soft_rollback", _rolled_back)
    db.info[_DOOMED].append((store, keys))


def _committed(db: Session) -> None:
    if db.in_nested_transaction():
        return  # a savepoint's release, not yet the commit
    doomed, db.info[_DOOMED] = db.info[_DOOMED], []
    for store, keys in doomed:
        delete_objects(keys, storage=store)


def _rolled_back(db: Session, _previous: SessionTransaction) -> None:
    db.info[_DOOMED] = []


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
