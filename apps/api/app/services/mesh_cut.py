"""Cutting models published before the build made detail blocks (`tools/pipeline/detail_blocks.py`).

The cut reads the published file of the finest whole-scan level, so nothing is rebuilt and no
level changes: the scan gains the one `mesh-blocks` element a new build would have written, with
the same evidence, from the same moment. A second run finds nothing to do. `undo` removes that
element, and viewers go back to the levels.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.base import utcnow
from app.models.scene import Revision
from app.schemas import scene as s
from app.services import blob_store
from app.services.errors import ConflictError
from app.services.mesh_repaint import models
from app.services.place_transfer import BLOCKS_CLASS, MESH_LAYER, preview_url
from app.services.scene_history import visible_elements

#: A GLB in; its block file, and how many blocks that holds, out.
Cut = Callable[[bytes], tuple[bytes, int]]


def cut_on_modal(data: bytes) -> tuple[bytes, int]:
    """Minutes on eight cores and about 6 GB: never beside the API."""
    import modal

    function = modal.Function.from_name(get_settings().worker_modal_app, "cut_model")
    packed, count = function.remote(data)
    return packed, count


@dataclass(frozen=True)
class CutModel:
    scene_id: UUID
    element_id: str
    #: The level read, and the version the blocks got; None on a dry run.
    level: int
    new: int | None
    bytes_before: int
    bytes_after: int = 0
    blocks: int = 0

    def line(self) -> str:
        at = f"place {self.scene_id} {self.element_id} from version {self.level}"
        if self.new is None:
            return f"{at} would be cut: {self.bytes_before / 1e6:.1f} MB"
        return (
            f"{at} -> version {self.new}: {self.blocks} blocks, "
            f"{self.bytes_before / 1e6:.1f} -> {self.bytes_after / 1e6:.1f} MB"
        )


def _scan(element_id: str) -> str:
    return element_id.rpartition(":")[0]


def _blocks(db: Session, scene_id: UUID) -> dict[str, s.ElementRead]:
    now = utcnow()
    shown = visible_elements(
        db,
        scene_id,
        now,
        now,
        include_unregistered=True,
        layer=MESH_LAYER,
        class_name=BLOCKS_CLASS,
    )
    return {_scan(e.id): e for e in shown}


def uncut(db: Session, scene_id: UUID) -> list[s.ElementRead]:
    """The level to cut of each scan whose model has none or outdated blocks. A model with only
    its coarse level has nothing finer to load, and a focus tile covers only part of its scan."""
    levels = models(db, scene_id)
    have = _blocks(db, scene_id)
    coarse = {_scan(e.id): e for e in levels if e.lod == 0}
    finest: dict[str, s.ElementRead] = {}
    for level in sorted(levels, key=lambda e: e.lod or 0):
        if level.lod and ":focus:" not in level.id:
            finest[_scan(level.id)] = level
    found = []
    for scan, level in finest.items():
        if scan not in coarse:
            continue
        # Viewers pair blocks with the coarse level of the same build.
        if coarse[scan].evidence_refs != level.evidence_refs:
            continue
        blocks = have.get(scan)
        if blocks is None or blocks.evidence_refs != level.evidence_refs:
            found.append(level)
    return found


def cut(
    db: Session, scene_id: UUID, level: s.ElementRead, *, apply: bool, cutter: Cut = cut_on_modal
) -> CutModel | None:
    """Add one model's blocks, committing them; None when its file is gone.

    Cutting costs money, so a dry run doesn't. The place is locked only to write; a model
    replaced in the meantime raises `ConflictError`, changing nothing.
    """
    from app.api.v1.scenes import append, scene

    before = blob_store.read_in_pieces(db, scene_id, level.version)
    db.rollback()
    if before is None:
        return None
    key = f"{_scan(level.id)}:blocks"
    if not apply:
        return CutModel(scene_id, key, level.version, None, len(before))
    size = len(before)
    packed, count = cutter(before)
    del before
    if packed[:4] != b"TVBK":
        raise ValueError("the cutter returned no block file")
    head = scene(db, scene_id, lock=True)
    if level not in uncut(db, scene_id):
        raise ConflictError("the model changed while it was cut")
    # From the model's own moment, so the timeline gains nothing. Where blocks were taken off
    # since (an undo, a repaint), those before that stay as they were.
    since = db.scalar(
        select(Revision.version)
        .where(
            Revision.scene_id == scene_id,
            Revision.element_id == key,
            Revision.effective_at > level.created_at,
        )
        .limit(1)
    )
    previous = _blocks(db, scene_id).get(_scan(level.id))
    element = s.ElementCreate.model_validate(
        level.model_dump(exclude={"created_at", "version", "superseded_at"})
        | {
            "id": key,
            "class_name": BLOCKS_CLASS,
            "lod": None,
            "url": preview_url(scene_id, head.version + 1),
        }
    )
    revision = append(
        db,
        head,
        s.RevisionCreate(
            op="upsert",
            element=element,
            expected_version=previous.version if previous else 0,
            effective_at=level.created_at if since is None else None,
        ),
        utcnow(),
    )
    blob_store.add_model(db, scene_id, revision.version, packed)
    db.commit()
    return CutModel(scene_id, key, level.version, revision.version, size, len(packed), count)


def undo(db: Session, scene_id: UUID, *, apply: bool) -> list[s.ElementRead]:
    """Take a place's blocks off its models, committing it. Returns them."""
    from app.api.v1.scenes import append, scene

    head = scene(db, scene_id, lock=True)
    found = list(_blocks(db, scene_id).values())
    if apply:
        for row in found:
            remove = s.RevisionCreate(op="remove", id=row.id, expected_version=row.version)
            append(db, head, remove, utcnow())
        db.commit()
    else:
        db.rollback()
    return found
