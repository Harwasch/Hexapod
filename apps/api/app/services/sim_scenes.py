"""What a place's physics scene is made from, whether the stored one still matches, and asking
for a new one.

The scene shows robots what the Simulator shows the person:

- **With an agent model**, every object of its latest version. Walls and floor (`stage: shell`)
  are fixed objects too, so hiding one in the Simulator removes it for the robot.
- **With no modelled building**, the scanned LiDAR mesh is the building. ARKit has already fused
  it over many frames, so one stray depth reading does not become a wall.

A scene is asked for when somebody opens the Simulator, not at every change: a scan being walked
changes several times a second. Moving, hiding or pinning an object needs no new scene, because
solids are kept as built and the edits are applied on top.
"""

from __future__ import annotations

import gzip
import hashlib
import json
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta
from threading import Lock
from typing import Any
from uuid import UUID

from sqlalchemy import Select, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.base import utcnow
from app.models.scene import Revision
from app.models.scene_library import LibraryEntry
from app.models.sim_scene import SimScene
from app.schemas import modeling as m
from app.services import place_lod
from app.services.errors import NotFoundError
from app.services.scene_history import MODEL_PREFIX

#: Part of every key. Raise it when the converter's output changes, and every place is rebuilt
#: the next time it is opened.
CONVERTER = 2
#: A scan still sending mesh is left alone until it has been quiet this long.
QUIET = timedelta(seconds=30)
#: A claim this old belonged to a worker that died.
LEASE = timedelta(minutes=10)
MODELLED = "modelled"


@dataclass(frozen=True)
class Item:
    """One agent object, without its bytes."""

    id: str
    key: str
    shell: bool
    movable: bool


@dataclass(frozen=True)
class Source:
    building: str
    objects: dict[str, Item]
    #: Element version of each object now.
    versions: dict[str, int]
    settled: bool

    @property
    def fingerprint(self) -> str:
        rows = sorted((o.id, o.key) for o in self.objects.values())
        return _digest([self.building, rows])


def _digest(value: Any) -> str:
    text = json.dumps([CONVERTER, value], separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def item(obj: m.ObjectModel) -> Item:
    shell = obj.stage == "shell"
    shape = [obj.mesh_format, obj.mesh_base64, [[*p.pose, *p.size] for p in obj.parts]]
    # Unknown stays put: a robot must not learn that it can push a wall. A door swings on its
    # hinge, which the scene can't do yet, so it stays as it was scanned.
    movable = obj.movable if obj.movable is not None else obj.stage == "movers"
    return Item(
        id=MODEL_PREFIX + obj.key,
        key=_digest([shape, obj.class_name, obj.material, shell]),
        shell=shell,
        movable=bool(movable) and not shell and obj.hinge is None,
    )


# A stored model version never changes, and hashing one reads megabytes of mesh.
_items: OrderedDict[tuple[UUID, int], dict[str, Item]] = OrderedDict()
_lock = Lock()


def latest_model(db: Session, scene_id: UUID) -> int | None:
    return db.scalar(
        select(func.max(LibraryEntry.version)).where(
            LibraryEntry.scene_id == scene_id,
            LibraryEntry.kind == "agent",
            LibraryEntry.key == "model",
        )
    )


def model_objects(db: Session, scene_id: UUID, version: int) -> list[m.ObjectModel]:
    record = db.get(LibraryEntry, (scene_id, "agent", "model", version))
    return m.StoredModel.model_validate(record.data).objects if record else []


def _model_items(db: Session, scene_id: UUID, version: int | None) -> dict[str, Item]:
    if version is None:
        return {}
    with _lock:
        found = _items.get((scene_id, version))
        if found is not None:
            _items.move_to_end((scene_id, version))
            return found
    found = {i.id: i for i in map(item, model_objects(db, scene_id, version))}
    with _lock:
        _items[(scene_id, version)] = found
        while len(_items) > 64:
            _items.popitem(last=False)
    return found


def _element_versions(db: Session, scene_id: UUID) -> dict[str, int]:
    rows = db.execute(
        select(Revision.element_id, func.max(Revision.version))
        .where(Revision.scene_id == scene_id, Revision.element_id.startswith(MODEL_PREFIX))
        .group_by(Revision.element_id)
    )
    return {str(eid): version for eid, version in rows.tuples()}


def source(db: Session, scene_id: UUID, now: datetime | None = None) -> Source | None:
    """What the scene should be made from now; None when nothing has been scanned yet."""
    now = now or utcnow()
    objects = _model_items(db, scene_id, latest_model(db, scene_id))
    versions = _element_versions(db, scene_id) if objects else {}
    if any(o.shell for o in objects.values()):
        return Source(MODELLED, objects, versions, settled=True)
    chunks = place_lod.mesh_elements(db, scene_id, now)
    if not chunks:
        return None
    building = _digest([sorted(e.version for e in chunks), sorted(o.key for o in objects.values())])
    settled = max(e.created_at for e in chunks) < now - QUIET
    return Source(building, objects, versions, settled)


def usable(row: SimScene | None, wanted: Source) -> bool:
    """The stored scene still has the right building. Objects may have changed since."""
    return (
        row is not None
        and row.manifest is not None
        and row.building == wanted.building
        and all(row.objects.get(o.id) == o.key for o in wanted.objects.values() if o.shell)
    )


def current(row: SimScene | None, wanted: Source) -> bool:
    return (
        row is not None
        and usable(row, wanted)
        and all(row.objects.get(o.id) == o.key for o in wanted.objects.values())
    )


def manifest(row: SimScene, wanted: Source) -> dict[str, Any]:
    """The stored scene as the place is now: objects gone since are left out, and one whose
    shape changed since is marked with version 0, so the viewer makes stand-in solids for it."""
    assert row.manifest is not None
    stored: dict[str, Any] = json.loads(gzip.decompress(row.manifest))
    by_id = {o["id"]: o for o in stored["objects"]}
    objects = []
    for o in wanted.objects.values():
        built = by_id.get(o.id) or {"id": o.id, "mass": 5.0, "friction": 0.6, "parts": []}
        fresh = row.objects.get(o.id) == o.key
        objects.append(
            built | {"movable": o.movable, "version": wanted.versions.get(o.id, 0) if fresh else 0}
        )
    return stored | {"objects": objects}


def request(db: Session, scene_id: UUID, wanted: Source) -> bool:
    """Queue a build unless one is queued, or this very source has already failed. The caller
    commits. True when it is newly queued."""
    row = db.get(SimScene, scene_id)
    if row is not None and (row.requested_at or row.failed == wanted.fingerprint):
        return False
    now = utcnow()
    values = {"requested_at": now, "claimed_at": None, "attempts": 0}
    queued = db.execute(
        insert(SimScene)
        .values(scene_id=scene_id, **values)
        .on_conflict_do_update(
            index_elements=[SimScene.scene_id],
            set_=values,
            where=SimScene.requested_at.is_(None),
        )
        .returning(SimScene.scene_id)
    ).first()
    return queued is not None


def waiting(now: datetime | None = None) -> Select[tuple[UUID]]:
    lapsed = (now or utcnow()) - LEASE
    return select(SimScene.scene_id).where(
        SimScene.requested_at.is_not(None),
        SimScene.claimed_at.is_(None) | (SimScene.claimed_at < lapsed),
    )


def read(db: Session, scene_id: UUID) -> tuple[dict[str, Any], bool, bool]:
    """The scene to run robots in, whether it is up to date, and whether a build was just
    queued. Raises a 404 whose code says why there is none: `not_scanned`, `sim_pending` (ask
    again shortly) or `sim_failed`."""
    wanted = source(db, scene_id)
    if wanted is None:
        raise NotFoundError("Physics scene", scene_id, code="not_scanned")
    row = db.get(SimScene, scene_id, populate_existing=True)
    fresh = current(row, wanted)
    queued = not fresh and wanted.settled and request(db, scene_id, wanted)
    if queued:
        db.commit()
        # Asking is what queues it, and it must stay queued although the answer is an error.
        row = db.get(SimScene, scene_id, populate_existing=True)
    if row is not None and usable(row, wanted):
        return manifest(row, wanted), fresh, queued
    failed = row is not None and row.failed == wanted.fingerprint
    raise SceneMissingError(scene_id, "sim_failed" if failed else "sim_pending", queued)


class SceneMissingError(NotFoundError):
    def __init__(self, scene_id: UUID, code: str, queued: bool) -> None:
        super().__init__("Physics scene", scene_id, code=code)
        self.queued = queued
