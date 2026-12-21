"""Fold stopped, single-phone rooms into older places. Read-only unless --apply."""

import argparse
import json
import sys
from collections.abc import Iterable, Iterator
from typing import Any
from uuid import UUID

from geoalchemy2.shape import to_shape
from pyproj import Geod
from shapely.geometry import Point
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.v1.places import baseline, lock_scan, transfer
from app.api.v1.scenes import append, scene
from app.db import get_session_factory
from app.models import Capture
from app.models.base import utcnow
from app.models.scene import Element, Revision, Scene, SceneEvent, SceneScan, Sensor
from app.schemas import scene as s
from app.services.errors import ConflictError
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
    hits = [(key, fit) for key, refs in options if (fit := solve(views, refs)) and fit.automatic]
    return hits[0] if len(hits) == 1 else None


def plan(db: Session) -> Iterator[tuple[UUID, UUID, UUID]]:
    # One fixed snapshot. Compare each source directly to canonical baselines,
    # never chain a transform through a previously merged room.
    roots: list[tuple[Scene, Sensor, Position]] = []
    for head in db.scalars(select(Scene).order_by(Scene.created_at, Scene.id)):
        scans = list(
            db.scalars(
                select(SceneScan)
                .where(SceneScan.scene_id == head.id)
                .order_by(SceneScan.started_at)
            )
        )
        devices = list(
            db.scalars(select(Sensor).where(Sensor.scene_id == head.id, ~Sensor.retired))
        )

        def skip(reason: str, scene_id: UUID = head.id) -> None:
            sys.stdout.write(json.dumps({"scene": str(scene_id), "skip": reason}) + "\n")

        if not scans or not devices or any(not scan.stopped_at for scan in scans):
            skip("empty or unfinished")
            continue
        device = devices[0]
        if any(d.kind != "phone" or d.simulated != device.simulated for d in devices):
            skip("mixed sensors")
            continue
        centre: Position | None = None
        if head.centre is not None:
            gps = to_shape(head.centre)
            if not isinstance(gps, Point) or gps.is_empty:
                skip("invalid GPS")
                continue
            centre = (gps.x, gps.y)
        else:
            for scan in scans:
                capture = db.get(Capture, scan.capture_id) if scan.capture_id else None
                if capture and (fix := capture_fix(capture.metadata_)):
                    centre = fix
                    break
        if centre is None:
            skip("no reliable GPS")
            continue
        if len(scans) != 1 or len(devices) != 1 or scans[0].sensor_id != device.id:
            roots.append((head, device, centre))
            continue
        views = baseline(db, head.id, device.id)
        if not views:
            skip("no RGB-D baseline")
            continue
        options = (
            (root.id, baseline(db, root.id))
            for root, sensor, fix in roots
            if root.phone_owned == head.phone_owned
            and sensor.simulated == device.simulated
            and within_radius(fix, centre)
        )
        match = choose(views, options)
        if match:
            target, fit = match
            sys.stdout.write(
                json.dumps(
                    {
                        "source": str(head.id),
                        "target": str(target),
                        "scan": str(scans[0].id),
                        **fit.stats,
                    }
                )
                + "\n"
            )
            yield head.id, scans[0].id, target
        else:
            skip("no unique automatic match")
            roots.append((head, device, centre))


def apply(db: Session, source: UUID, scan: UUID, target: UUID) -> UUID:
    _, event = transfer(db, source, scan, s.MoveScan(scene_id=target), archive=True)
    return event


def undo(db: Session, key: UUID) -> None:
    record = db.get(SceneEvent, key)
    if not record or record.kind != "departed" or "mergedInto" not in record.payload:
        raise ConflictError("Unknown merge")
    data = record.payload
    old = s.ScanRead.model_validate(data["scan"])
    dest = UUID(data["mergedInto"])
    lock_scan(db, old.id)
    heads = {i: scene(db, i, lock=True) for i in sorted([record.scene_id, dest])}
    source, target = heads[record.scene_id], heads[dest]
    scan = db.get(SceneScan, old.id, with_for_update=True)
    device = db.get(Sensor, old.sensor_id, with_for_update=True) if old.sensor_id else None
    new = db.get(Sensor, UUID(data["replacement"]), with_for_update=True)
    if (
        not scan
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
    now = utcnow()
    current = s.ScanRead.model_validate(scan)
    for name, version in data["copied"].items():
        item = db.get(Element, (dest, name, version))
        if not item or db.scalar(
            select(Revision.version).where(
                Revision.scene_id == dest, Revision.element_id == name, Revision.version > version
            )
        ):
            raise ConflictError("Evidence changed since merge")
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


def arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--undo", type=UUID, metavar="DEPARTURE_EVENT_ID")
    return parser.parse_args(argv)


def main() -> None:
    args = arguments()
    with get_session_factory()() as db:
        db.execute(
            text(
                "SET TRANSACTION ISOLATION LEVEL SERIALIZABLE"
                + ("" if args.apply else ", READ ONLY")
            )
        )
        events = []
        if args.undo:
            sys.stdout.write(f"Undo {args.undo}\n")
            if args.apply:
                undo(db, args.undo)
        else:
            changes = list(plan(db))
            if args.apply:
                events = [apply(db, *change) for change in changes]
        if args.apply:
            db.commit()
            for event in events:
                sys.stdout.write(f"Committed. Undo with --undo {event} --apply\n")
        else:
            sys.stdout.write("Dry run. Nothing written.\n")


if __name__ == "__main__":
    main()
