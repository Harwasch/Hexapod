"""The operator supplies geometry and camera times. Only the API owns model links."""

import math
import re
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.account import FOUNDER_ACCOUNT_ID
from app.models.agent_consent import AgentConsent
from app.models.scene import Calibration, Scene, Sensor
from app.schemas import scene as s
from app.services.errors import ConflictError, ForbiddenError, InvalidInputError
from app.services.scene_history import MODEL_PREFIX, visible_elements
from app.services.sim_scenes import latest_model as latest_model

PREFIX = "live-object:"
LAYER = "live-objects"
SOURCE = "live-object"


def enabled(settings: Settings, head: Scene) -> bool:
    return (
        head.agent_enabled
        and head.owner_id is not None
        and all(
            scope == "on" or (scope == "owner" and head.owner_id == FOUNDER_ACCOUNT_ID)
            for scope in (settings.live_people, settings.live_moved)
        )
    )


def consent(db: Session, head: Scene) -> AgentConsent | None:
    return db.scalar(
        select(AgentConsent)
        .where(AgentConsent.scene_id == head.id)
        .order_by(AgentConsent.seq.desc())
        .limit(1)
    )


def reserved(value: s.RevisionCreate) -> bool:
    item, event = value.element, value.event
    return bool(
        (value.id or "").startswith(PREFIX)
        or (
            item
            and (
                item.id.startswith(PREFIX)
                or item.layer == LAYER
                or item.source == SOURCE
                or item.live_pose
            )
        )
        or (
            event
            and (
                event.kind == "object-pose"
                or event.payload.get("source") == SOURCE
                or any(ref.startswith(PREFIX) for ref in event.element_refs)
            )
        )
    )


def transition(
    key: str,
    at: datetime,
    previous: list[float] | None,
    item: s.ElementCreate | None,
    refs: list[str],
) -> s.EventCreate:
    return s.EventCreate(
        kind="object-pose",
        time=at,
        element_refs=[key],
        payload={
            "source": SOURCE,
            "state": item.live_pose.state if item and item.live_pose else "retired",
            "previous": previous,
            "current": item.pose if item else None,
            "evidenceRefs": refs,
        },
    )


def retire(row: s.ElementRead, now: datetime) -> list[s.RevisionCreate]:
    return [
        s.RevisionCreate(op="remove", id=row.id, expected_version=row.version),
        s.RevisionCreate(
            op="event", event=transition(row.id, now, row.pose, None, row.evidence_refs)
        ),
    ]


def camera(db: Session, head: Scene, item: s.ElementCreate, earliest: datetime) -> None:
    live = item.live_pose
    assert live
    refs = item.evidence_refs
    if len(refs) != 3 or not all(re.fullmatch(r"[0-9a-f-]{36}:[0-9]{1,16}", r) for r in refs):
        raise InvalidInputError("Expected three camera frame references")
    try:
        sid = UUID(refs[0][:36])
    except ValueError as error:
        raise InvalidInputError("Invalid camera") from error
    stamps = [int(r[37:]) for r in refs]
    if (
        any(r[:36] != str(sid) for r in refs)
        or max(stamps[:2]) >= stamps[2]
        or stamps[2] != round(live.last_seen.timestamp() * 1000)
    ):
        raise InvalidInputError("Inconsistent camera evidence")
    sensor = db.get(Sensor, sid, with_for_update=True, populate_existing=True)
    cal = db.get(Calibration, (sid, live.calibration_version))
    if (
        not sensor
        or sensor.scene_id != head.id
        or sensor.retired
        or sensor.simulated
        or not (
            sensor.kind == "browser" or (sensor.kind == "tapo" and sensor.bridge_slot is not None)
        )
        or sensor.calibration_version != live.calibration_version
        or not cal
        or cal.data.get("registration") != "registered"
        or not cal.data["quality"]
        or min(stamps) < max(earliest, cal.created_at).timestamp() * 1000
    ):
        raise ConflictError("Stale camera or observation")


def validate(
    db: Session, head: Scene, values: list[s.RevisionCreate], now: datetime, settings: Settings
) -> None:
    if not any(map(reserved, values)):
        return
    grant = consent(db, head)
    if not enabled(settings, head) or not grant or not grant.enabled:
        raise ForbiddenError("Object observation disabled")
    version = latest_model(db, head.id)
    ids = {v.element.live_pose.key for v in values if v.element and v.element.live_pose}
    rows = {
        e.id: e
        for e in visible_elements(
            db,
            head.id,
            now,
            now,
            ids={prefix + k for k in ids for prefix in (PREFIX, MODEL_PREFIX)},
        )
    }
    used: set[str] = set()
    paired = False
    for i, value in enumerate(values):
        if paired:
            paired = False
            continue
        if not reserved(value):
            continue
        item, at = value.element, value.effective_at
        if (
            not item
            or not item.live_pose
            or not at
            or value.op != "upsert"
            or value.event
            or value.id
            or value.preview_base64
            or item.layer != LAYER
            or item.source != SOURCE
            or item.id != PREFIX + item.live_pose.key
            or item.id in used
            or any(
                getattr(item, field) is not None
                for field in (
                    "parts",
                    "url",
                    "lod",
                    "triangles",
                    "received_ms",
                    "device_ms",
                    *s.MODEL_ONLY - {"hidden"},
                )
            )
            or item.hidden
        ):
            raise InvalidInputError("Invalid object operation")
        used.add(item.id)
        live = item.live_pose
        obj = rows.get(MODEL_PREFIX + live.key)
        old = rows.get(item.id)
        prior = old.live_pose if old else None
        if (
            not obj
            or obj.version != live.element_version
            or live.agent_version != version
            or obj.box != live.box
            or not obj.footprint
            or min(live.box.size) <= 0
            or obj.layer == "agent/shell"
            or obj.hidden
            or obj.hinge
            or obj.movable is False
            or value.expected_version != (old.version if old else 0)
            or at > now
            or at <= max(grant.at, obj.created_at)
            or (old and at <= old.created_at)
        ):
            raise ConflictError("Stale or ineligible object")
        if obj.class_name != item.class_name or any(
            v.lower().startswith("seen-")
            or v.lower() in ("person", "pet", "live-people", "entered", "lost")
            for v in (live.key, item.class_name)
        ):
            raise InvalidInputError("Invalid object identity")
        x, y, z, qx, qy, qz, qw = item.pose
        if qx or qz or qw < 0 or (qw == 0 and qy > 0) or not math.isclose(qy * qy + qw * qw, 1):
            raise InvalidInputError("Expected a unit yaw")
        w, h, d = live.box.size
        c, t = abs(1 - 2 * qy * qy), abs(2 * qy * qw)
        dx, dz = (w * c + d * t) / 2, (w * t + d * c) / 2
        bounds = [x - dx, y - h / 2, z - dz, x + dx, y + h / 2, z + dz]
        if not all(
            math.isclose(a, b, abs_tol=1e-9) for a, b in zip(item.bounds, bounds, strict=True)
        ):
            raise InvalidInputError("Invalid live bounds")
        baseline = old.pose if old else live.box.center + live.box.rotation
        if live.state == "unsure":
            if (
                not old
                or not prior
                or prior.state == "unsure"
                or item.pose != old.pose
                or item.evidence_refs != old.evidence_refs
                or item.provenance != "unknown"
                or live
                != prior.model_copy(
                    update={"state": "unsure", "confidence": 0, "agent_version": version}
                )
            ):
                raise ConflictError("Uncertainty must preserve the last sighting")
        else:
            camera(db, head, item, max(grant.at, obj.created_at))
            if (
                item.provenance != "inferred"
                or not live.confidence
                or live.last_seen != at
                or (prior and live.last_seen <= prior.last_seen)
                or live.since != (at if not prior or live.state == "moved" else prior.since)
                or (live.state == "moved") != (item.pose != baseline)
                or (not prior and obj.movable is None and live.state != "moved")
            ):
                raise ConflictError("Invalid pose transition")
        # Only an exact event can accompany an upsert. No arbitrary payload,
        # correction, sensor, attachment, people ID or side-channel reference.
        if prior and prior.state != "unsure" and live.state == "observed":
            if at - prior.last_seen < timedelta(hours=1):
                raise ConflictError("Confirmation already recorded")
            continue
        expected = transition(item.id, at, baseline, item, item.evidence_refs)
        if i + 1 == len(values) or values[i + 1] != s.RevisionCreate(op="event", event=expected):
            raise InvalidInputError("Expected matching object event")
        paired = True
