"""Re-add live mesh chunks a phone tombstoned in a burst after its scan stopped.

Phone builds up to 53 sent a remove for every ARKit anchor once the session
reset after Stop, and the buildup worker stored each one (Office, 2026-12-23).
For every stopped scan, this finds the `mesh:<sensor>:*` chunks whose head is a
remove written after the scan's `stopped_at`, when at least --min-burst removes
for that sensor were written after it. Each such chunk is re-added, with its
preview bytes, from its last upsert received before Stop (`received_ms`, or
the write time for rows without it), as a new revision. History is kept.

Read-only unless --apply --scene UUID. Idempotent: a chunk whose head is alive is skipped,
so a second run plans nothing. One transaction per scan.
"""

import argparse
import base64
import json
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.api.v1.scenes import append, scene
from app.db import get_session_factory
from app.models.base import utcnow
from app.models.scene import Element, Revision, Scene, ScenePreview, SceneScan
from app.schemas import scene as s
from app.services.errors import ConflictError, NotFoundError

MIN_BURST = 16


@dataclass
class Repair:
    scene_id: UUID
    scan_id: UUID
    sensor_id: UUID
    removes_after_stop: int = 0
    # chunk id -> version of the upsert to re-add
    restore: dict[str, int] = field(default_factory=dict)
    skipped: dict[str, int] = field(default_factory=dict)

    def summary(self) -> dict[str, Any]:
        return {
            "scene": str(self.scene_id),
            "scan": str(self.scan_id),
            "removesAfterStop": self.removes_after_stop,
            "restore": len(self.restore),
            "skipped": self.skipped,
        }


def skip(repair: Repair, reason: str) -> None:
    repair.skipped[reason] = repair.skipped.get(reason, 0) + 1


def assess(db: Session, scan: SceneScan, min_burst: int = MIN_BURST) -> Repair | None:
    """What one stopped scan would get back. None when it had no burst."""
    if scan.stopped_at is None or scan.sensor_id is None or scan.deleted_at is not None:
        return None
    stop = scan.stopped_at
    stop_ms = int(stop.timestamp() * 1000)
    prefix = f"mesh:{scan.sensor_id}:"
    rows = db.execute(
        select(
            Revision.element_id,
            Revision.version,
            Revision.op,
            Revision.created_at,
            Revision.effective_at,
        )
        .where(Revision.scene_id == scan.scene_id, Revision.element_id.startswith(prefix))
        .order_by(Revision.effective_at, Revision.version)
    ).all()
    repair = Repair(scan.scene_id, scan.id, scan.sensor_id)
    # Only ordinary live writes have equal belief and effective times. Leave
    # corrected or scheduled history to an operator, including future removes.
    now = utcnow()
    heads: dict[str, Any] = {}
    corrected: set[str] = set()
    merged: dict[str, int] = {}
    for row in rows:
        key = row.element_id
        if key is None:
            continue
        if row.created_at != row.effective_at or row.created_at > now:
            corrected.add(key)
        previous = heads.get(key)
        if (
            previous
            and previous.op == "remove"
            and previous.created_at > stop
            and row.op == "upsert"
        ):
            corrected.add(key)
        heads[key] = row
        if row.op == "remove" and row.created_at <= stop:
            merged[key] = row.version
    candidates = {
        key: head
        for key, head in heads.items()
        if key not in corrected and head.op == "remove" and head.created_at > stop
    }
    repair.removes_after_stop = len(candidates)
    if repair.removes_after_stop < min_burst:
        return None
    elements: dict[str, list[Element]] = {}
    for item in db.scalars(
        select(Element)
        .where(Element.scene_id == scan.scene_id, Element.id.startswith(prefix))
        .order_by(Element.version)
    ):
        elements.setdefault(item.id, []).append(item)
    for key, head in candidates.items():
        before = [
            item
            for item in elements.get(key, [])
            if item.version < head.version and received(item) <= stop_ms
        ]
        if not before:
            skip(repair, "never stored before Stop" if key not in elements else "only after Stop")
            continue
        last = before[-1]
        if (
            last is not elements[key][-1]
            or last.data.get("id") != key
            or last.data.get("layer") != "mesh"
            or last.data.get("class_name") != "chunk"
        ):
            skip(repair, "changed chunk")
            continue
        if merged.get(key, 0) > last.version:
            skip(repair, "removed before Stop")
            continue
        if db.get(ScenePreview, (scan.scene_id, last.version)) is None:
            skip(repair, "no preview")
            continue
        repair.restore[key] = last.version
    return repair


def received(item: Element) -> int:
    value = item.data.get("received_ms")
    return int(value) if value is not None else int(item.created_at.timestamp() * 1000)


def plan(db: Session, scene_id: UUID | None = None, min_burst: int = MIN_BURST) -> Iterator[Repair]:
    stmt = (
        select(SceneScan)
        .join(Scene)
        .where(SceneScan.stopped_at.is_not(None), Scene.deleted_at.is_(None))
        .order_by(SceneScan.started_at)
    )
    if scene_id:
        stmt = stmt.where(SceneScan.scene_id == scene_id)
    for scan in db.scalars(stmt):
        repair = assess(db, scan, min_burst)
        if repair and repair.restore:
            yield repair


def apply(db: Session, planned: Repair, min_burst: int = MIN_BURST) -> Repair | None:
    """Re-plan under the head lock, then append one upsert per chunk."""
    head = scene(db, planned.scene_id, lock=True)
    found = db.get(SceneScan, planned.scan_id)
    if found is None:
        raise NotFoundError("scan", planned.scan_id)
    if found.scene_id != planned.scene_id or found.sensor_id != planned.sensor_id:
        raise ConflictError("Scan moved since planning")
    repair = assess(db, found, min_burst)
    if not repair or not repair.restore:
        return None
    if repair.restore != planned.restore:
        raise ConflictError("Chunks changed since planning")
    now = utcnow()
    for key, version in repair.restore.items():
        item = db.get(Element, (found.scene_id, key, version))
        preview = db.get(ScenePreview, (found.scene_id, version))
        assert item is not None and preview is not None
        append(
            db,
            head,
            s.RevisionCreate(
                op="upsert",
                element=s.ElementCreate.model_validate(item.data),
                preview_base64=base64.b64encode(preview.content).decode(),
                expected_version=0,
            ),
            now,
        )
    return repair


def arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--scene", type=UUID, help="Only this place")
    parser.add_argument("--min-burst", type=int, default=MIN_BURST)
    args = parser.parse_args(argv)
    if args.apply and args.scene is None:
        parser.error("--apply requires --scene UUID")
    if args.min_burst < 1:
        parser.error("--min-burst must be positive")
    return args


def say(value: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(value) + "\n")


def main(argv: list[str] | None = None) -> None:
    args = arguments(argv)
    factory = get_session_factory()
    with factory() as db:
        db.execute(text("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE, READ ONLY"))
        repairs = list(plan(db, args.scene, args.min_burst))
    for repair in repairs:
        say(repair.summary())
    if not args.apply:
        say({"scans": len(repairs), "chunks": sum(len(r.restore) for r in repairs)})
        sys.stdout.write("Dry run. Nothing written.\n")
        return
    counts = {"repaired": 0, "chunks": 0, "failed": 0}
    for repair in repairs:
        with factory() as db:
            db.execute(text("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE"))
            try:
                done = apply(db, repair, args.min_burst)
                db.commit()
            except (ConflictError, NotFoundError, DBAPIError) as exc:
                db.rollback()
                counts["failed"] += 1
                say({"scan": str(repair.scan_id), "error": str(exc)})
                continue
        if done:
            counts["repaired"] += 1
            counts["chunks"] += len(done.restore)
    say(counts)
    if counts["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
