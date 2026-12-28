"""Move finished models already in the database out to object storage.

With PREVIEW_OFFLOAD on, new models are written to storage as they are made. This moves
the ones written before that (GLB rows only; photos and live mesh chunks stay): each row's bytes go to
`places/<scene>/previews/<version>`, the object is read back and compared, and only then
is the row's `content` emptied and its `object_key` set, one row per transaction. A run
that stops part-way leaves every row either untouched or moved, never half.

Dry run by default: prints how many rows and bytes would move. Either way it ends by
reading every model already moved back from storage, whole, and fails if one is wrong.

    python -m app.scripts.offload_previews                      # what would move
    python -m app.scripts.offload_previews --place ID --apply   # move one place's
    python -m app.scripts.offload_previews --apply              # move the rest

Ids are not printed: production runs of this land in a public log.

Emptied rows give their space back to Postgres only after a VACUUM (Neon runs autovacuum).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session, defer

from app.models.scene import ScenePreview
from app.services import blob_store
from app.storage import ObjectStorage


def candidates(
    db: Session, min_bytes: int, places: Sequence[UUID] = ()
) -> list[tuple[UUID, int, int]]:
    """(scene_id, version, size) of every inline GLB at least `min_bytes` long."""
    size = func.octet_length(ScenePreview.content)
    query = select(ScenePreview.scene_id, ScenePreview.version, size).where(
        ScenePreview.object_key.is_(None),
        size >= min_bytes,
        func.substr(ScenePreview.content, 1, 4) == b"glTF",
    )
    if places:
        query = query.where(ScenePreview.scene_id.in_(places))
    rows = db.execute(query.order_by(ScenePreview.scene_id, ScenePreview.version))
    return [(scene, version, int(n)) for scene, version, n in rows]


def move(db: Session, storage: ObjectStorage, scene_id: UUID, version: int) -> int:
    # The bytes are read in pieces: this runs beside the API on a small machine.
    row = db.get(
        ScenePreview,
        (scene_id, version),
        options=[defer(ScenePreview.content)],
        with_for_update=True,
    )
    content = None
    if row is not None and not row.object_key:
        content = blob_store.read_in_pieces(db, scene_id, version)
    if row is None or content is None:
        db.rollback()
        return 0
    key = blob_store.preview_key(scene_id, version)
    storage.put_object(key, content, blob_store.CONTENT_TYPE)
    if storage.get_object(key) != content:
        db.rollback()
        raise RuntimeError(f"version {version}: the stored copy does not match; row left as it was")
    row.object_key, row.size_bytes, row.content = key, len(content), b""
    db.commit()
    return len(content)


def verify(db: Session, storage: ObjectStorage, places: Sequence[UUID] = ()) -> tuple[int, int]:
    """Read every moved model back whole: (how many, how many are missing or not the GLB
    their row describes). A GLB's header states its own length."""
    query = select(ScenePreview.version, ScenePreview.object_key, ScenePreview.size_bytes).where(
        ScenePreview.object_key.is_not(None)
    )
    if places:
        query = query.where(ScenePreview.scene_id.in_(places))
    moved = db.execute(query.order_by(ScenePreview.scene_id, ScenePreview.version)).all()
    db.rollback()  # no transaction held open while storage is read
    bad = 0
    for version, key, size in moved:
        try:
            content = storage.get_object(key)
        except Exception as error:
            problem = f"cannot be read ({type(error).__name__})"
        else:
            whole = len(content) == size == int.from_bytes(content[8:12], "little")
            problem = "" if whole and content[:4] == b"glTF" else "is not the whole model"
        if problem:
            bad += 1
            sys.stdout.write(f"version {version}: the stored copy {problem}\n")
    return len(moved), bad


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="move the rows")
    parser.add_argument("--place", type=UUID, action="append", default=[], help="only this place")
    parser.add_argument("--min-bytes", type=int, default=blob_store.OFFLOAD_MIN_BYTES)
    args = parser.parse_args(argv)
    from app.db import get_session_factory
    from app.storage.factory import get_storage

    storage = get_storage()
    with get_session_factory()() as db:
        found = candidates(db, args.min_bytes, args.place)
        db.rollback()
        total = sum(n for *_, n in found)
        sys.stdout.write(f"{len(found)} model(s), {total / 1e6:.1f} MB in the database\n")
        if args.apply:
            if not blob_store.enabled():
                raise SystemExit("PREVIEW_OFFLOAD is off; turn it on before moving old models")
            if not storage.available:
                raise SystemExit("no object storage configured")
            moved = 0
            for scene_id, version, _ in found:
                moved += move(db, storage, scene_id, version)
            sys.stdout.write(f"moved {moved / 1e6:.1f} MB\n")
        else:
            sys.stdout.write("dry run; nothing moved\n")
        checked, bad = verify(db, storage, args.place)
        sys.stdout.write(f"{checked} model(s) in storage read back, {bad} wrong\n")
        if bad:
            raise SystemExit(1)
        sys.stdout.write("OFFLOAD-PREVIEWS-OK\n")


if __name__ == "__main__":
    main()
