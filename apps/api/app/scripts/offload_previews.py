"""Move finished models already in the database out to object storage.

With PREVIEW_OFFLOAD on, new models are written to storage as they are made. This moves
the ones written before that (GLB rows only; photos and live mesh chunks stay): each row's bytes go to
`places/<scene>/previews/<version>`, the object is read back and compared, and only then
is the row's `content` emptied and its `object_key` set, one row per transaction. A run
that stops part-way leaves every row either untouched or moved, never half.

Dry run by default: prints how many rows and bytes would move.

    python -m app.scripts.offload_previews            # what would move
    python -m app.scripts.offload_previews --apply    # move it

Emptied rows give their space back to Postgres only after a VACUUM (Neon runs autovacuum).
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.scene import ScenePreview
from app.services import blob_store
from app.storage import ObjectStorage


def candidates(db: Session, min_bytes: int) -> list[tuple[object, int, int]]:
    """(scene_id, version, size) of every inline GLB at least `min_bytes` long."""
    size = func.octet_length(ScenePreview.content)
    rows = db.execute(
        select(ScenePreview.scene_id, ScenePreview.version, size)
        .where(
            ScenePreview.object_key.is_(None),
            size >= min_bytes,
            func.substr(ScenePreview.content, 1, 4) == b"glTF",
        )
        .order_by(ScenePreview.scene_id, ScenePreview.version)
    )
    return [(scene, version, int(n)) for scene, version, n in rows]


def move(db: Session, storage: ObjectStorage, scene_id: object, version: int) -> int:
    row = db.get(ScenePreview, (scene_id, version), with_for_update=True)
    if row is None or row.object_key:
        db.rollback()
        return 0
    content = row.content
    key = blob_store.preview_key(row.scene_id, row.version)
    storage.put_object(key, content, blob_store.CONTENT_TYPE)
    if storage.get_object(key) != content:
        db.rollback()
        raise RuntimeError(f"{key}: the stored copy does not match; row left as it was")
    row.object_key, row.size_bytes, row.content = key, len(content), b""
    db.commit()
    return len(content)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="move the rows")
    parser.add_argument("--min-bytes", type=int, default=blob_store.OFFLOAD_MIN_BYTES)
    args = parser.parse_args(argv)
    from app.db import get_session_factory
    from app.storage.factory import get_storage

    storage = get_storage()
    with get_session_factory()() as db:
        found = candidates(db, args.min_bytes)
        total = sum(n for *_, n in found)
        sys.stdout.write(f"{len(found)} preview(s), {total / 1e6:.1f} MB inline\n")
        if not args.apply:
            sys.stdout.write("dry run; nothing moved\n")
            return
        if not blob_store.enabled():
            raise SystemExit("PREVIEW_OFFLOAD is off; turn it on before moving old models")
        if not storage.available:
            raise SystemExit("no object storage configured")
        moved = 0
        for scene_id, version, _ in found:
            moved += move(db, storage, scene_id, version)
        sys.stdout.write(f"moved {moved / 1e6:.1f} MB\nOFFLOAD-PREVIEWS-OK\n")


if __name__ == "__main__":
    main()
