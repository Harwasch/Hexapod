"""Repairing models published before `tools/pipeline/paint_gaps.py` existed.

Their GLBs still show TextureMesh's orange wherever no photo looked. The repair works on
the published file, so nothing is rebuilt: the painted file becomes a new version of the
same element from the same moment, and the version with the orange stays in the history.
A second run finds nothing to do.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.base import utcnow
from app.models.scene import Scene, ScenePreview
from app.schemas import scene as s
from app.services import blob_store
from app.services.place_transfer import MESH_CLASS, MESH_LAYER, preview_url
from app.services.scene_history import visible_elements
from app.worker.pipeline_bridge import paint_gaps


@dataclass(frozen=True)
class Repaint:
    scene_id: UUID
    element_id: str
    #: The version replaced, and the one written; None on a dry run.
    old: int
    new: int | None
    painted: int
    dropped: int
    bytes_before: int
    bytes_after: int

    def line(self) -> str:
        change = "would be repainted" if self.new is None else f"-> version {self.new}"
        return (
            f"place {self.scene_id} {self.element_id} version {self.old} {change}: "
            f"{self.painted} triangles coloured, {self.dropped} dropped, "
            f"{self.bytes_before / 1e6:.1f} -> {self.bytes_after / 1e6:.1f} MB"
        )


def models(db: Session, scene_id: UUID) -> list[s.ElementRead]:
    """The finished mesh levels a place shows now."""
    now = utcnow()
    return visible_elements(
        db,
        scene_id,
        now,
        now,
        include_unregistered=True,
        layer=MESH_LAYER,
        class_name=MESH_CLASS,
    )


def places(db: Session, only: Sequence[UUID] = ()) -> list[UUID]:
    query = select(Scene.id).where(Scene.deleted_at.is_(None))
    if only:
        query = query.where(Scene.id.in_(only))
    return list(db.scalars(query.order_by(Scene.id)))


def repaint(db: Session, scene_id: UUID, shown: s.ElementRead, *, apply: bool) -> Repaint | None:
    """Repaint one level, committing it; None when it needs nothing.

    The place is locked only to write: painting a large model takes a while. A model
    replaced in the meantime makes the write fail (`ConflictError`), changing nothing.
    """
    from app.api.v1.scenes import append, scene

    row = db.get(ScenePreview, (scene_id, shown.version))
    if row is None:
        return None
    before = blob_store.read(row)
    db.rollback()
    after, done = paint_gaps(before)
    if after == before:
        return None
    version = None
    if apply:
        head = scene(db, scene_id, lock=True)
        element = s.ElementCreate.model_validate(
            shown.model_dump(exclude={"created_at", "version", "superseded_at"})
        )
        element.url = preview_url(scene_id, head.version + 1)
        if element.triangles is not None:
            element.triangles -= done["dropped"]
        revision = append(
            db,
            head,
            s.RevisionCreate(
                op="upsert",
                element=element,
                expected_version=shown.version,
                effective_at=shown.created_at,
            ),
            utcnow(),
        )
        blob_store.add_model(db, scene_id, revision.version, after)
        version = revision.version
        db.commit()
    return Repaint(
        scene_id,
        shown.id,
        shown.version,
        version,
        done["painted"],
        done["dropped"],
        len(before),
        len(after),
    )
