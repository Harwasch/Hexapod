"""A phone's own visit history: its installation's records plus IDs it still holds.

Never a global list. Rows come only from the caller's X-Hex-Phone-Instance
binding or from scan and capture IDs the phone offers, each authorized on its
own (a phone key reaches only phone-owned places and phone-origin captures).

Legacy rows made before installation binding carry no device. An offered id
recovers one only for a phone key that names an installation, and that first
lookup claims the row for it (claim-once, trust on first use). The phone
offers only ids from its own local records. Once claimed, a replay of the
same UUID from any other installation answers nothing, like any bound row.
"""

import base64
import binascii
import json
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import Capture, CaptureDevice
from app.models.scene import Scene, SceneScan, Sensor
from app.schemas import scene as s
from app.services import phone_access
from app.services.errors import InvalidInputError

PAGE = 50


def encode(row: s.HistoryRow) -> str:
    key = str(row.scan_id or row.capture_id)
    raw = json.dumps({"t": row.started_at.isoformat(), "k": key}).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode(cursor: str) -> tuple[datetime, str]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        data: dict[str, Any] = json.loads(raw)
        at = datetime.fromisoformat(data["t"])
        if at.tzinfo is None:
            raise ValueError
        return at, str(data["k"])
    except (binascii.Error, ValueError, KeyError, TypeError):
        raise InvalidInputError("Invalid cursor") from None


def rows(
    db: Session,
    device: str | None,
    query: s.HistoryQuery,
    *,
    phone: bool,
    owner: UUID,
    named: set[UUID] | None = None,
) -> list[s.HistoryRow]:
    scan_ids, capture_ids = set(query.scan_ids), set(query.capture_ids)
    if not device and not scan_ids and not capture_ids:
        return []
    found: list[s.HistoryRow] = []
    linked: set[UUID] = set()
    claims: list[ColumnElement[bool]] = [
        SceneScan.id.in_(scan_ids),
        SceneScan.capture_id.in_(capture_ids),
    ]
    scan_scope = Scene.owner_id == owner
    if named:
        scan_scope |= Scene.owner_id.in_(named) & or_(*claims)
    if device:
        claims.append(SceneScan.device_hash == device)
    stmt = (
        select(SceneScan, Scene, Sensor.simulated)
        .join(Scene, Scene.id == SceneScan.scene_id)
        .outerjoin(Sensor, Sensor.id == SceneScan.sensor_id)
        .where(or_(*claims), scan_scope)
        .order_by(SceneScan.id)
    )
    for scan, place, simulated in db.execute(stmt).tuples():
        bundle = scan.capture_id
        if scan.deleted_at or place.deleted_at:
            # A deleted visit hides its archive too.
            linked.update(x for x in (bundle, scan.id) if x)
            continue
        linked.update(x for x in (bundle, scan.id) if x)
        if phone and not place.phone_owned:
            continue
        # Offered ids recover legacy rows only. They never override a binding.
        if scan.device_hash is None and phone:
            if not device or not claim_scan(db, scan, device):
                continue
            bundle = scan.capture_id
            if bundle:
                linked.add(bundle)
        elif scan.device_hash is not None and scan.device_hash != device:
            continue
        found.append(
            s.HistoryRow(
                scan_id=scan.id,
                capture_id=bundle,
                place_id=place.id,
                name=place.name,
                started_at=scan.started_at,
                simulated=simulated,
            )
        )
    capture_scope = Capture.owner_id == owner
    if named:
        capture_scope |= Capture.owner_id.in_(named) & Capture.id.in_(capture_ids)
    claims = [Capture.id.in_(capture_ids)]
    if device:
        claims.append(CaptureDevice.device_hash == device)
    captures = (
        select(Capture, CaptureDevice.device_hash)
        .outerjoin(CaptureDevice, CaptureDevice.capture_id == Capture.id)
        .where(or_(*claims), capture_scope)
    )
    slugs = {f"hex-{key}" for key in linked}
    for capture, bound in db.execute(captures).tuples():
        # A bundle's slug is hex-<bundle UUID>, and the bundle UUID is the scan UUID.
        if capture.id in linked or capture.slug in slugs:
            continue
        if phone and (capture.metadata_ or {}).get("origin") != phone_access.ORIGIN:
            continue
        if bound is None and phone:
            if not device or not claim_capture(db, capture.id, device):
                continue
        elif bound is not None and bound != device:
            continue
        found.append(
            s.HistoryRow(
                capture_id=capture.id,
                name=capture.name,
                started_at=capture.captured_at or capture.created_at,
            )
        )
    # Claims commit before the reply, so a lost response cannot leave a row
    # shown to this phone yet still open to another.
    db.commit()
    return found


def claim_scan(db: Session, scan: SceneScan, device: str) -> bool:
    """Bind an unbound legacy visit, and its archive, to this installation once."""
    # Bundle admission and match also lock this row before binding. Refresh the
    # archive link after waiting, then let its unique installation claim decide.
    db.refresh(scan, with_for_update=True)
    if scan.deleted_at or (scan.device_hash and scan.device_hash != device):
        return False
    if scan.capture_id is not None and not claim_capture(db, scan.capture_id, device):
        return False
    scan.device_hash = device
    return True


def claim_capture(db: Session, capture_id: UUID, device: str) -> bool:
    db.execute(
        insert(CaptureDevice)
        .values(capture_id=capture_id, device_hash=device)
        .on_conflict_do_nothing(index_elements=[CaptureDevice.capture_id])
    )
    bound = db.scalar(
        select(CaptureDevice.device_hash).where(CaptureDevice.capture_id == capture_id)
    )
    return bound == device


def page(rows: list[s.HistoryRow], cursor: str | None) -> s.HistoryPage:
    ordered = sorted(
        rows, key=lambda r: (r.started_at, str(r.scan_id or r.capture_id)), reverse=True
    )
    if cursor:
        at, key = decode(cursor)
        ordered = [r for r in ordered if (r.started_at, str(r.scan_id or r.capture_id)) < (at, key)]
    chunk = ordered[:PAGE]
    more = len(ordered) > PAGE
    return s.HistoryPage(scans=chunk, next_cursor=encode(chunk[-1]) if more else None)
