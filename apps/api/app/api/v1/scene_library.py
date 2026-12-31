"""Append-only object memory. Serialize both writers on the scene lock."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter
from sqlalchemy import select

from app.api.deps import DbSession, SettingsDep
from app.api.scene_access import viewer
from app.api.v1.scenes import SnapshotReader, operator, revise, scene
from app.models.base import utcnow
from app.models.scene_library import LibraryEntry
from app.schemas.scene import ElementCreate, RevisionCreate, RevisionRead
from app.schemas.scene_library import ObjectClass, ObjectInstance, ObjectLibrary
from app.services.errors import ConflictError, NotFoundError
from app.services.scene_history import hidden_publishers, hidden_reference, visible_elements

router = APIRouter(prefix="/scenes/{scene_id}/library", tags=["scenes"])


def entries(db: DbSession, scene_id: UUID, kind: str) -> list[LibraryEntry]:
    stmt = (
        select(LibraryEntry)
        .where(LibraryEntry.scene_id == scene_id, LibraryEntry.kind == kind)
        .distinct(LibraryEntry.key)
        .order_by(LibraryEntry.key, LibraryEntry.version.desc())
    )
    return list(db.scalars(stmt))


def visible_instance(entry: LibraryEntry, hidden: set[str]) -> ObjectInstance | None:
    instance = ObjectInstance.model_validate(entry.data)
    instance.evidence = [
        item for item in instance.evidence if not hidden_reference(item.frame, hidden)
    ]
    return instance if instance.evidence else None


@router.get("", dependencies=viewer)
def library(scene_id: UUID, db: SnapshotReader) -> ObjectLibrary:
    scene(db, scene_id)
    now = utcnow()
    active = {
        r.id for r in visible_elements(db, scene_id, now, now) if r.layer.startswith("library/")
    }
    hidden = hidden_publishers(db, scene_id)
    return ObjectLibrary(
        classes=[ObjectClass.model_validate(e.data) for e in entries(db, scene_id, "classes")],
        instances=[
            instance
            for e in entries(db, scene_id, "instances")
            if "library:" + e.key in active and (instance := visible_instance(e, hidden))
        ],
    )


@router.get("/{kind}/{version}/{key}", dependencies=viewer)
def historical(
    scene_id: UUID, kind: Literal["classes", "instances"], version: int, key: str, db: DbSession
) -> ObjectClass | ObjectInstance:
    entry = db.get(LibraryEntry, (scene_id, kind, key, version))
    if entry is None:
        raise NotFoundError(kind, key)
    if kind == "classes":
        return ObjectClass.model_validate(entry.data)
    instance = visible_instance(entry, hidden_publishers(db, scene_id))
    if instance is None:
        raise NotFoundError(kind, key)
    return instance


def append(
    db: DbSession, scene_id: UUID, kind: str, key: str, value: ObjectClass | ObjectInstance
) -> None:
    previous = db.scalar(
        select(LibraryEntry)
        .where(
            LibraryEntry.scene_id == scene_id, LibraryEntry.kind == kind, LibraryEntry.key == key
        )
        .order_by(LibraryEntry.version.desc())
        .limit(1)
    )
    if value.version != (previous.version if previous else 0) + 1:
        raise ConflictError("Stale library version")
    if (
        previous
        and isinstance(value, ObjectInstance)
        and previous.data["class_name"] != value.class_name
    ):
        raise ConflictError("Instance class changed")
    db.add(
        LibraryEntry(
            scene_id=scene_id,
            kind=kind,
            key=key,
            version=value.version,
            data=value.model_dump(mode="json"),
        )
    )


@router.post("/classes", dependencies=operator, status_code=201)
def learn(scene_id: UUID, value: ObjectClass, db: DbSession) -> ObjectClass:
    scene(db, scene_id, lock=True)
    append(db, scene_id, "classes", value.name, value)
    db.commit()
    return value


@router.post("/instances", dependencies=operator, status_code=201)
def commit(
    scene_id: UUID, value: ObjectInstance, db: DbSession, settings: SettingsDep
) -> RevisionRead:
    scene(db, scene_id, lock=True)
    historical(scene_id, "classes", value.class_version, value.class_name, db)
    key = str(value.id)
    append(db, scene_id, "instances", key, value)
    element = ElementCreate(
        id="library:" + key,
        class_name=value.class_name,
        layer="library/" + value.stage,
        pose=value.pose,
        bounds=value.bounds,
        provenance="inferred",
        evidence_refs=[
            f"library/instances/{value.version}/{key}",
            *(item.frame for item in value.evidence),
        ],
    )
    # revise owns the commit, so an instance and its scene element become visible together.
    return revise(scene_id, RevisionCreate(op="upsert", element=element), db, settings)
