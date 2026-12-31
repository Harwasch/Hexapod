"""Fold stopped, single-phone rooms into older places. Read-only unless --apply.

--apply re-runs each planned merge's full decision (single visit, unique
automatic match, same target) under its locks inside its own transaction,
and skips with a reason any merge the database changed since planning. It
ends with a {"merged", "skipped", "failed"} line and exits 1 unless every
planned merge committed.
"""

import argparse
import json
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from geoalchemy2.shape import to_shape
from pyproj import Geod
from shapely.geometry import Point
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.api.v1.places import baseline, decisive, lock_scan, transfer
from app.api.v1.scenes import append, scene
from app.db import get_session_factory
from app.models import Capture
from app.models.base import utcnow
from app.models.scene import (
    Element,
    PlaceLink,
    Revision,
    Scene,
    SceneEvent,
    SceneScan,
    Sensor,
)
from app.schemas import scene as s
from app.services.errors import ConflictError, NotFoundError
from app.services.relocalize import Fit, View, solve

Position = tuple[float, float]
geodesic = Geod(ellps="WGS84")


def within_radius(a: Position, b: Position) -> bool:
    # Don't pay a Neon round trip per pair of rooms during an offline sweep.
    _, _, metres = geodesic.inv(*a, *b)
    return bool(metres <= 150)


def capture_fix(meta: dict[str, Any]) -> Position | None:
    try:
        accuracy = float(meta["locationAccuracyM"])
        if not 0 < accuracy <= 150:
            return None
        fix = s.CoarseLocation(latitude=meta["lat"], longitude=meta["lon"])
        return round(fix.longitude, 4), round(fix.latitude, 4)
    except (KeyError, ValueError, TypeError):
        return None


def choose(
    views: list[View], options: Iterable[tuple[UUID, list[View]]]
) -> tuple[UUID, Fit] | None:
    hits = [(key, fit) for key, refs in options if (fit := solve(views, refs)) and fit.candidate]
    hits.sort(key=lambda pair: (pair[1].automatic, pair[1].stats["inliers"]), reverse=True)
    return hits[0] if decisive([fit for _, fit in hits]) else None


@dataclass
class Room:
    head: Scene
    scans: list[SceneScan]
    devices: list[Sensor]
    centre: Position

    @property
    def device(self) -> Sensor:
        return self.devices[0]

    @property
    def single(self) -> bool:
        """One stopped visit by one phone: the only kind of room that may fold."""
        return (
            len(self.scans) == 1
            and len(self.devices) == 1
            and self.scans[0].sensor_id == self.device.id
        )


def assess(db: Session, head: Scene) -> Room | str:
    """The room as the plan sees it, or why it takes no part."""
    scans = list(
        db.scalars(
            select(SceneScan).where(SceneScan.scene_id == head.id).order_by(SceneScan.started_at)
        )
    )
    devices = list(db.scalars(select(Sensor).where(Sensor.scene_id == head.id, ~Sensor.retired)))
    if not scans or not devices or any(scan.deleted_at or not scan.stopped_at for scan in scans):
        return "empty or unfinished"
    device = devices[0]
    if any(d.kind != "phone" or d.simulated != device.simulated for d in devices):
        return "mixed sensors"
    centre: Position | None = None
    if head.centre is not None:
        gps = to_shape(head.centre)
        if not isinstance(gps, Point) or gps.is_empty:
            return "invalid GPS"
        centre = (gps.x, gps.y)
    else:
        for scan in scans:
            capture = db.get(Capture, scan.capture_id) if scan.capture_id else None
            if capture and (fix := capture_fix(capture.metadata_)):
                centre = fix
                break
    if centre is None:
        return "no reliable GPS"
    return Room(head, scans, devices, centre)


def compatible(db: Session, roots: list[Room], room: Room) -> Iterator[tuple[UUID, list[View]]]:
    return (
        (root.head.id, baseline(db, root.head.id))
        for root in roots
        if root.head.phone_owned == room.head.phone_owned
        and root.device.simulated == room.device.simulated
        and within_radius(root.centre, room.centre)
    )


def heads(db: Session) -> Iterator[Scene]:
    return iter(
        db.scalars(
            select(Scene).where(Scene.deleted_at.is_(None)).order_by(Scene.created_at, Scene.id)
        )
    )


def plan(db: Session) -> Iterator[tuple[UUID, UUID, UUID]]:
    # One fixed snapshot. Compare each source directly to canonical baselines,
    # never chain a transform through a previously merged room.
    roots: list[Room] = []
    for head in heads(db):

        def skip(reason: str, scene_id: UUID = head.id) -> None:
            sys.stdout.write(json.dumps({"scene": str(scene_id), "skip": reason}) + "\n")

        room = assess(db, head)
        if isinstance(room, str):
            skip(room)
            continue
        if not room.single:
            roots.append(room)
            continue
        views = baseline(db, head.id, room.device.id)
        if not views:
            skip("no RGB-D baseline")
            continue
        match = choose(views, compatible(db, roots, room))
        if match:
            target, fit = match
            sys.stdout.write(
                json.dumps(
                    {
                        "source": str(head.id),
                        "target": str(target),
                        "scan": str(room.scans[0].id),
                        **fit.stats,
                    }
                )
                + "\n"
            )
            yield head.id, room.scans[0].id, target
        else:
            skip("no unique automatic match")
            roots.append(room)


def recheck(db: Session, source: UUID, scan: UUID, target: UUID) -> str | None:
    """Re-run the plan's whole decision for one merge, under its locks.

    Planning reads a separate snapshot, so a second visit, a new competing
    place or a deleted target can arrive before --apply. The caller holds the
    scan and both place locks in a SERIALIZABLE transaction, so what this
    sees is what the merge commits against. Returns why it no longer holds.
    """
    room = assess(db, scene(db, source))
    if isinstance(room, str):
        return room
    if not room.single or room.scans[0].id != scan:
        return "source has another visit or phone"
    views = baseline(db, source, room.device.id)
    if not views:
        return "no RGB-D baseline"
    roots: list[Room] = []
    for head in heads(db):
        if head.id == source:
            break
        other = assess(db, head)
        if not isinstance(other, str):
            roots.append(other)
    match = choose(views, compatible(db, roots, room))
    if match is None:
        return "no unique automatic match"
    if match[0] != target:
        return "another place now matches"
    return None


class PlanChangedError(Exception):
    """The planned merge no longer holds. Nothing was written."""


def apply(db: Session, source: UUID, scan: UUID, target: UUID) -> UUID:
    lock_scan(db, scan)
    for key in sorted([source, target]):
        scene(db, key, lock=True)
    if reason := recheck(db, source, scan, target):
        raise PlanChangedError(reason)
    _, event = transfer(db, source, scan, s.MoveScan(scene_id=target), archive=True)
    return event


def undo(db: Session, key: UUID, *, write: bool = True) -> dict[str, Any]:
    """Check that one merge can be reversed and, with write, reverse it.

    The dry run takes no row locks (it runs read-only) but applies every check
    the real undo applies, so a reported "reversible" is what --apply will see
    unless the database changes in between.
    """
    record = db.get(SceneEvent, key)
    if not record or record.kind != "departed" or "mergedInto" not in record.payload:
        raise ConflictError("Unknown merge")
    data = record.payload
    if "scan" not in data:  # deleted for good since
        raise ConflictError("Unknown merge")
    old = s.ScanRead.model_validate(data["scan"])
    dest = UUID(data["mergedInto"])
    if write:
        lock_scan(db, old.id)
    heads = {i: scene(db, i, lock=write) for i in sorted([record.scene_id, dest])}
    source, target = heads[record.scene_id], heads[dest]
    scan = db.get(SceneScan, old.id, with_for_update=write)
    device = db.get(Sensor, old.sensor_id, with_for_update=write) if old.sensor_id else None
    new = db.get(Sensor, UUID(data["replacement"]), with_for_update=write)
    if (
        not scan
        or scan.deleted_at
        or not device
        or not new
        or not device.retired
        or new.retired
        or scan.scene_id != dest
        or scan.sensor_id != new.id
        or device.scene_id != source.id
        or new.scene_id != dest
        or source.version != record.version
        or db.scalar(select(SceneScan.id).where(SceneScan.scene_id == source.id))
    ):
        raise ConflictError("Visit changed since merge")
    for name, version in data["copied"].items():
        item = db.get(Element, (dest, name, version))
        if not item or db.scalar(
            select(Revision.version).where(
                Revision.scene_id == dest, Revision.element_id == name, Revision.version > version
            )
        ):
            raise ConflictError("Evidence changed since merge")
    summary = {
        "undo": str(key),
        "scan": str(old.id),
        "from": str(dest),
        "to": str(source.id),
        "copies": len(data["copied"]),
    }
    if not write:
        return summary
    now = utcnow()
    current = s.ScanRead.model_validate(scan)
    for name, version in data["copied"].items():
        item = db.get(Element, (dest, name, version))
        assert item is not None
        append(
            db,
            target,
            s.RevisionCreate(
                op="remove", id=name, effective_at=item.created_at, expected_version=version
            ),
            now,
        )
    device.retired, device.retired_at = False, None
    new.retired, new.retired_at = True, now
    scan.scene_id, scan.sensor_id = source.id, device.id
    scan.pose, scan.method, scan.result, scan.residuals = (
        old.pose,
        old.method,
        old.result,
        old.residuals,
    )
    # The fold linked the visit into the destination's scene; put its own scene back.
    scan.scene_group = old.scene_group or scan.id
    scan.placement = old.placement
    scan.uncertainty_m, scan.uncertainty_deg = old.uncertainty_m, old.uncertainty_deg
    for row in db.scalars(
        select(PlaceLink).where(
            PlaceLink.scene_id == dest,
            (PlaceLink.a_scan_id == scan.id) | (PlaceLink.b_scan_id == scan.id),
            PlaceLink.removed_at.is_(None),
        )
    ):
        row.removed_at, row.removed_reason = now, "unmerged"
    for head, kind, visit in [
        (target, "departed", current),
        (source, "arrived", s.ScanRead.model_validate(scan)),
    ]:
        event = s.EventCreate(
            time=now,
            kind=kind,
            element_refs=[],
            payload={
                "undo": str(key),
                "label": "Scan",
                "provenance": "observed",
                "scan": visit.model_dump(mode="json", by_alias=True),
            },
        )
        append(db, head, s.RevisionCreate(op="event", event=event), now)
    return summary


def arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--undo", type=UUID, metavar="DEPARTURE_EVENT_ID")
    return parser.parse_args(argv)


def transaction(db: Session, *, write: bool) -> None:
    db.execute(
        text("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE" + ("" if write else ", READ ONLY"))
    )


def say(value: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(value) + "\n")


def main() -> None:
    args = arguments()
    factory = get_session_factory()
    if args.undo:
        with factory() as db:
            transaction(db, write=args.apply)
            try:
                summary = undo(db, args.undo, write=args.apply)
            except (ConflictError, NotFoundError) as exc:
                db.rollback()
                say({"undo": str(args.undo), "error": str(exc)})
                raise SystemExit(1) from None
            if args.apply:
                db.commit()
                sys.stdout.write(f"Undone {args.undo}\n")
            else:
                say({**summary, "status": "reversible"})
                sys.stdout.write("Dry run. Nothing written.\n")
        return
    with factory() as db:
        transaction(db, write=False)
        changes = list(plan(db))
    if not args.apply:
        sys.stdout.write("Dry run. Nothing written.\n")
        return
    # One transaction per merge. A failure, or a dropped connection, loses
    # only that merge, and an undo id is printed only after its commit.
    counts = {"merged": 0, "skipped": 0, "failed": 0}
    for change in changes:
        with factory() as db:
            transaction(db, write=True)
            try:
                event = apply(db, *change)
                db.commit()
            except PlanChangedError as exc:
                db.rollback()
                counts["skipped"] += 1
                say({"source": str(change[0]), "scan": str(change[1]), "skip": f"changed: {exc}"})
                continue
            except (ConflictError, NotFoundError, DBAPIError) as exc:
                db.rollback()
                counts["failed"] += 1
                say({"source": str(change[0]), "scan": str(change[1]), "error": str(exc)})
                continue
        counts["merged"] += 1
        sys.stdout.write(f"Committed. Undo with --undo {event} --apply\n")
    say(counts)
    # Exit status alone says whether every planned merge landed.
    if counts["skipped"] or counts["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
