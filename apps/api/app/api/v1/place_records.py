"""Owner deletion and restore, phone history, upload diffs and coarse-first reads."""

from uuid import UUID

from fastapi import APIRouter
from sqlalchemy.orm import Session

from app.api.deps import DbSession, RequireWriteToken
from app.api.v1.scenes import save, scene
from app.models.scene import SceneScan
from app.schemas import scene as s
from app.services import place_retention
from app.services.errors import NotFoundError

router = APIRouter(prefix="/places", tags=["places"])
operator = [RequireWriteToken]


def visit(db: Session, place_id: UUID, scan_id: UUID, *, lock: bool = True) -> SceneScan:
    row = db.get(SceneScan, scan_id, with_for_update=lock)
    if row is None or row.scene_id != place_id:
        raise NotFoundError("scan", scan_id)
    return row


@router.delete("/{place_id}", dependencies=operator, status_code=204)
def delete_place(place_id: UUID, db: DbSession) -> None:
    """Hide a place and its visits now. Restorable for seven days."""
    place_retention.delete_place(db, scene(db, place_id, lock=True))
    save(db)


@router.post("/{place_id}/restore", dependencies=operator)
def restore_place(place_id: UUID, db: DbSession) -> s.Deletion:
    place = scene(db, place_id, lock=True, deleted=True)
    place_retention.restore_place(db, place)
    save(db)
    return s.Deletion(id=place_id, deleted_at=None)


@router.delete("/{place_id}/scans/{scan_id}", dependencies=operator, status_code=204)
def delete_scan(place_id: UUID, scan_id: UUID, db: DbSession) -> None:
    """Hide one visit and its keyframes, mesh chunks and tiles. Restorable for seven days."""
    scene(db, place_id, lock=True)
    row = visit(db, place_id, scan_id)
    if row.deleted_at:
        raise NotFoundError("scan", scan_id)
    place_retention.delete_scan(db, row)
    save(db)


@router.post("/{place_id}/scans/{scan_id}/restore", dependencies=operator)
def restore_scan(place_id: UUID, scan_id: UUID, db: DbSession) -> s.Deletion:
    place = scene(db, place_id, lock=True, deleted=True)
    place_retention.restore_scan(db, place, visit(db, place_id, scan_id))
    save(db)
    return s.Deletion(id=scan_id, deleted_at=None)
