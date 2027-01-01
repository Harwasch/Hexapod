"""One place, many scenes: where each scan of a place sits, and how sure we are.

The person picks the place before scanning. Within it, a scan is placed by the best
evidence there is, in this order:

- vision (`locked`): a verified RGB-D fit to other scans (relocalize.solve with the
  automatic gate), at the start of the scan or by the whole-scan re-align after upload;
- tracking (`relocalized`): ARKit relocalized into the saved world map of an earlier scan,
  so both scans share one tracking frame (a few cm, plus ~1% of the distance walked after);
- a person (`hand`): a scene set or nudged by hand, with the uncertainty they give;
- GPS and compass (`approximate`): an offset from the place origin and a heading.

Scans and the links between them form a pose graph per place. Its connected components
are the scenes (`scene_group`). The component holding the place's founding scan is the
place frame itself; every other component floats on its hand or GPS prior. When a new link
joins two components, the larger (then older) one stays where it is and the other moves,
with all its elements, as one versioned batch that can be undone.

Poses are gravity aligned (ARKit worldAlignment = .gravity, and every vision fit passes a
2 degree tilt gate), so the graph solves 4 degrees of freedom per scan: x, y, z and yaw.
"""

from __future__ import annotations

import heapq
import logging
import math
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from uuid import UUID, uuid4

import cv2
import numpy as np
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.base import utcnow
from app.models.scene import (
    Calibration,
    PlaceLink,
    Revision,
    Scene,
    SceneNudge,
    ScenePlacement,
    ScenePreview,
    SceneScan,
    Sensor,
)
from app.schemas import scene as s
from app.services import blob_store, keyframes
from app.services.errors import ConflictError, NotFoundError
from app.services.place_transfer import append_rebased, belongs, rebase
from app.services.relocalize import Array, Fit, PhotoPair, View, agree, matrix, pose_of, solve
from app.services.scene_history import publisher, visible_elements

log = logging.getLogger(__name__)

#: Phones round shared coordinates to 4 decimals (a cell up to ~11 m): about 6 m of error
#: on top of the fix's own accuracy, which is assumed when the phone does not send it.
ROUNDING_M = 6.0
DEFAULT_ACCURACY_M = 15.0
DEFAULT_HEADING_ACCURACY_DEG = 20.0
#: An ARKit relocalization lands within a few cm; drift after it grows ~1% of the walk.
RELOCALIZED_M = 0.03
RELOCALIZED_DEG = 0.5
DRIFT_PER_M = 0.01
DRIFT_DEG_PER_M = 0.05
#: Each reported ARKit tracking reset widens a relocalized link (first principles).
RESET_M = 0.25
RESET_DEG = 5.0
#: Re-align budget. Views per scan are spread evenly over the walk. Against each other
#: scan, the bag-of-words shortlist keeps its SHORTLIST views most like the new scan and
#: the SHORTLIST new views most like those; only that pair of sets is verified.
MAX_VIEWS_PER_SCAN = 40
SHORTLIST = 8
WORDS = 64
#: A scan measured into its place before 0054 recorded links (a typical vision fit).
LEGACY_M = 0.02
LEGACY_DEG = 0.5
#: What a photo link is unsure by, on top of its fit, while a scan's path is still to be put
#: right: on the first two real scans that moved their cameras 20 and 24 cm (median), and the
#: link made before it was 14 cm wrong where its fit said 6.9.
PATH_PENDING_M = 0.2
#: Why a photo link stepped down for a newer one of the same two scans.
MEASURED_AGAIN = "measured again"
#: How far photos may move a scan already in place: a path 10% short is 0.5 m out after
#: 5 m. Further than that and past three times tracking's own doubt, the photos are doubted.
TRACKED_REACH_M = 0.5
TRACKED_REACH_DEG = 10.0
#: A move smaller than this is no move: nothing is rewritten.
STILL_M = 0.002
STILL_DEG = 0.05


# --- planar geometry -----------------------------------------------------------------


def yaw(transform: Array) -> float:
    """Rotation about +Y (up), radians. Ry(t) has sin t at [0, 2] and cos t at [2, 2]."""
    return math.atan2(transform[0, 2], transform[2, 2])


def planar(x: float, y: float, z: float, theta: float) -> Array:
    c, s_ = math.cos(theta), math.sin(theta)
    out = np.eye(4)
    out[:3, :3] = np.array([[c, 0, s_], [0, 1, 0], [-s_, 0, c]])
    out[:3, 3] = (x, y, z)
    return out


def at(t: Array, theta: float) -> Array:
    return planar(float(t[0]), float(t[1]), float(t[2]), theta)


def flatten(transform: Array) -> Array:
    """The 4-DOF part of a near gravity-aligned transform."""
    return at(transform[:3, 3], yaw(transform))


def wrap(angle: float) -> float:
    return (angle + math.pi) % (2 * math.pi) - math.pi


def moved(a: Array, b: Array) -> bool:
    delta = b @ np.linalg.inv(a)
    return bool(np.linalg.norm(delta[:3, 3]) > STILL_M or abs(math.degrees(yaw(delta))) > STILL_DEG)


# --- GPS and compass -----------------------------------------------------------------


def frame_to_enu(heading_deg: float) -> Array:
    """Axes of an ARKit gravity frame in east-north-up, given the bearing of its -Z axis."""
    h = math.radians(heading_deg)
    x = (math.cos(h), -math.sin(h), 0.0)
    z = (-math.sin(h), -math.cos(h), 0.0)
    return np.column_stack((x, (0.0, 0.0, 1.0), z))


def enu_offset(lat0: float, lon0: float, lat: float, lon: float) -> Array:
    """Local east-north metres; plenty within a place (well under 0.1% at 1 km)."""
    north = (lat - lat0) * 110_540.0
    east = (lon - lon0) * 111_320.0 * math.cos(math.radians(lat0))
    return np.array([east, north, 0.0])


def place_heading(scan: SceneScan) -> tuple[float, float] | None:
    """The bearing of the place frame's -Z, from one placed scan's compass reading.

    The scan's frame has bearing h_s and sits in the place at yaw t, so the place's
    bearing is h_s + t (frame_to_enu(h_p) @ Ry(t) == frame_to_enu(h_p - t)).
    """
    if scan.heading_deg is None:
        return None
    heading = (scan.heading_deg + math.degrees(yaw(matrix(scan.pose)))) % 360
    return heading, scan.heading_accuracy_deg or DEFAULT_HEADING_ACCURACY_DEG


@dataclass
class Reference:
    """Where the place frame's origin is on Earth, and which way it faces."""

    latitude: float | None = None
    longitude: float | None = None
    accuracy_m: float = DEFAULT_ACCURACY_M
    heading_deg: float | None = None
    heading_accuracy_deg: float = 180.0


def reference(scans: list[SceneScan]) -> Reference:
    """From the scans already measured into the place frame (vision or tracking)."""
    placed = [x for x in scans if x.placement in ("locked", "relocalized") and x.deleted_at is None]
    ref = Reference()
    headings = [h for x in placed if (h := place_heading(x))]
    if headings:
        weights = np.array([1 / acc**2 for _, acc in headings])
        angles = np.radians([h for h, _ in headings])
        mean = math.degrees(
            math.atan2((weights * np.sin(angles)).sum(), (weights * np.cos(angles)).sum())
        )
        ref.heading_deg = mean % 360
        ref.heading_accuracy_deg = float(1 / math.sqrt(weights.sum()))
    fixes = [x for x in placed if x.latitude is not None and x.longitude is not None]
    if fixes:
        # The scan whose origin is nearest the place origin carries the least lever arm.
        best = min(fixes, key=lambda x: float(np.linalg.norm(x.pose[:3])))
        offset = np.array(best.pose[:3])
        assert best.latitude is not None and best.longitude is not None
        ref.latitude, ref.longitude = best.latitude, best.longitude
        ref.accuracy_m = best.location_accuracy_m or DEFAULT_ACCURACY_M
        if np.linalg.norm(offset) > 0.5:
            if ref.heading_deg is not None:
                east, north, _ = frame_to_enu(ref.heading_deg) @ offset
                ref.latitude -= north / 110_540.0
                ref.longitude -= east / (111_320.0 * math.cos(math.radians(best.latitude)))
            else:
                ref.accuracy_m += float(np.linalg.norm(offset[[0, 2]]))
    return ref


@dataclass
class Prior:
    pose: Array
    sigma_m: float | None
    sigma_deg: float


def approximate(scan: SceneScan, ref: Reference) -> Prior:
    """Place a scan with no measured link by GPS offset and compass heading.

    Without the place's or the scan's heading the yaw is unknown (180 degrees). Without
    the place's heading the offset's direction is unknown too, so its length is added to
    the position uncertainty. Without GPS on either side the position is unknown (None).
    """
    turn = np.eye(3)
    sigma_deg = 180.0
    if scan.heading_deg is not None and ref.heading_deg is not None:
        turn = frame_to_enu(ref.heading_deg).T @ frame_to_enu(scan.heading_deg)
        sigma_deg = math.hypot(
            scan.heading_accuracy_deg or DEFAULT_HEADING_ACCURACY_DEG, ref.heading_accuracy_deg
        )
    pose = np.eye(4)
    pose[:3, :3] = turn
    sigma_m: float | None = None
    if (
        scan.latitude is not None
        and scan.longitude is not None
        and ref.latitude is not None
        and ref.longitude is not None
    ):
        enu = enu_offset(ref.latitude, ref.longitude, scan.latitude, scan.longitude)
        noise = math.sqrt(
            (scan.location_accuracy_m or DEFAULT_ACCURACY_M) ** 2
            + ref.accuracy_m**2
            + 2 * ROUNDING_M**2
        )
        if ref.heading_deg is not None:
            pose[:3, 3] = frame_to_enu(ref.heading_deg).T @ enu
            sigma_m = noise
        else:
            # Direction unknown: keep the scan at the origin, inside the circle it may be on.
            sigma_m = noise + float(np.linalg.norm(enu))
    return Prior(pose, sigma_m, min(sigma_deg, 180.0))


def remember_location(scan: SceneScan, location: s.CoarseLocation | None) -> None:
    if location is None:
        return
    scan.latitude, scan.longitude = location.latitude, location.longitude
    scan.location_accuracy_m = location.horizontal_accuracy_m
    scan.heading_deg = location.heading_deg
    scan.heading_accuracy_deg = location.heading_accuracy_deg


# --- links -----------------------------------------------------------------------------


def vision_sigma(fit: Fit) -> tuple[float, float]:
    """A fit's 1-sigma, conservatively from its residual; the sim errors sit inside it."""
    # A path of the wrong size leaves more: in the simulation the scan's middle ends up
    # within 1.12 times that for 95 of 100 (`path_size`).
    rms = max(fit.stats["rmsM"], fit.stats.get("offM", 0.0) / 2)
    return max(0.01, 2 * rms), max(0.25, math.degrees(2 * rms / max(fit.stats["spreadM"], 0.25)))


def link(
    db: Session,
    place: UUID,
    a: SceneScan,
    b: SceneScan,
    kind: str,
    transform: Array,
    sigma: tuple[float, float],
    stats: dict[str, Any],
    batch: UUID | None,
    now: datetime,
) -> PlaceLink:
    row = PlaceLink(
        id=uuid4(),
        scene_id=place,
        a_scan_id=a.id,
        b_scan_id=b.id,
        kind=kind,
        transform=pose_of(flatten(transform)),
        sigma_m=float(sigma[0]),
        sigma_deg=float(sigma[1]),
        stats=stats,
        batch_id=batch,
        created_at=now,
    )
    db.add(row)
    db.flush()
    return row


def anchor_of(scans: list[SceneScan]) -> SceneScan | None:
    """The place's founding scan: the oldest one measured into the place frame."""
    placed = [x for x in scans if x.placement == "locked" and x.result != "unregistered"]
    return min(placed or scans, key=lambda x: (x.started_at, str(x.id)), default=None)


def place_scans(db: Session, place: UUID, *, fresh: bool = False) -> list[SceneScan]:
    """`fresh`: reload rows this session read before, as a writer under the lock must."""
    stmt = (
        select(SceneScan)
        .where(
            SceneScan.scene_id == place,
            SceneScan.deleted_at.is_(None),
            SceneScan.sensor_id.is_not(None),
            SceneScan.result != "pending",
        )
        .order_by(SceneScan.started_at, SceneScan.id)
    )
    if fresh:
        stmt = stmt.execution_options(populate_existing=True)
    return list(db.scalars(stmt))


def start_link(db: Session, place: UUID, scan: SceneScan, fit: Fit, now: datetime) -> None:
    """The start-of-scan fit, against the place's measured views, ties the scan to the
    founding scan. The whole scan inherits it: every later pose streams through it."""
    anchor = anchor_of([x for x in place_scans(db, place) if x.id != scan.id])
    scan.placement, scan.uncertainty_m, scan.uncertainty_deg = "locked", None, None
    if anchor is None:
        scan.scene_group = scan.id
        return
    scan.scene_group = anchor.scene_group or anchor.id
    relative = np.linalg.inv(matrix(anchor.pose)) @ fit.transform
    sigma = vision_sigma(fit)
    link(db, place, scan, anchor, "start", relative, sigma, dict(fit.stats), None, now)
    base = (anchor.uncertainty_m or 0.0, anchor.uncertainty_deg or 0.0)
    scan.uncertainty_m = math.hypot(base[0], sigma[0])
    scan.uncertainty_deg = math.hypot(base[1], sigma[1])


def remember_session(db: Session, scan: SceneScan, value: s.MatchScan) -> None:
    """Keep the start call's ARKit session claims: a provisional match sends only views."""
    scan.ar_session_id = value.ar_session_id or scan.ar_session_id
    previous = db.get(SceneScan, value.previous_scan_id) if value.previous_scan_id else None
    if previous is not None:
        scan.previous_scan_id = previous.id
    if value.relocalized:
        scan.relocalized_at = value.relocalized_at or scan.relocalized_at or utcnow()
    if value.walked_m is not None:
        scan.walked_m = value.walked_m
    if value.tracking_resets is not None:
        scan.tracking_resets = value.tracking_resets


def with_session(scan: SceneScan, value: s.MatchScan) -> s.MatchScan:
    return value.model_copy(
        update={
            "ar_session_id": value.ar_session_id or scan.ar_session_id,
            "previous_scan_id": value.previous_scan_id or scan.previous_scan_id,
            "relocalized": bool(value.relocalized or scan.relocalized_at),
            "relocalized_at": value.relocalized_at or scan.relocalized_at,
        }
    )


PlacementState = Literal["locked", "relocalized", "hand", "approximate"]


def tracked(placement: PlacementState) -> PlacementState:
    """A scan tracked into another inherits its scene, but measured only by tracking."""
    return "relocalized" if placement in ("locked", "relocalized") else placement


def relocalized_source(
    db: Session, place: UUID, scan: SceneScan, value: s.MatchScan
) -> SceneScan | None:
    """The earlier scan whose saved ARWorldMap this one restored, if the claim holds.

    Same place, same ARKit session id, and the same phone when both were recorded: a
    session id alone must never pull another phone's scan into this frame.
    """
    if value.previous_scan_id is None or value.ar_session_id is None:
        return None
    previous = db.get(SceneScan, value.previous_scan_id)
    if (
        previous is None
        or previous.id == scan.id
        or previous.scene_id != place
        or previous.deleted_at is not None
        or previous.stopped_at is None
        or previous.ar_session_id != value.ar_session_id
        or (previous.device_hash and scan.device_hash and previous.device_hash != scan.device_hash)
    ):
        return None
    return previous


def relocalized(
    db: Session,
    place: UUID,
    scan: SceneScan,
    previous: SceneScan,
    at: datetime | None,
    now: datetime,
) -> PlaceLink | None:
    """ARKit relocalized `scan` into `previous`'s map: both share one tracking frame, so
    the link is the identity. Once per scan; the drift term is refreshed on re-align."""
    scan.previous_scan_id = previous.id
    scan.relocalized_at = at or now
    existing = db.scalar(
        select(PlaceLink).where(
            PlaceLink.a_scan_id == scan.id,
            PlaceLink.b_scan_id == previous.id,
            PlaceLink.kind == "relocalized",
            PlaceLink.removed_at.is_(None),
        )
    )
    if existing:
        return existing
    return link(
        db,
        place,
        scan,
        previous,
        "relocalized",
        np.eye(4),
        (RELOCALIZED_M, RELOCALIZED_DEG),
        {"walkedM": 0.0},
        None,
        now,
    )


# --- the graph -------------------------------------------------------------------------


@dataclass
class Edge:
    a: UUID
    b: UUID
    transform: Array  # a's scan frame to b's
    sigma_m: float
    sigma_deg: float
    kind: str


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 4)


@dataclass
class Placement:
    pose: Array
    group: UUID
    placement: str
    uncertainty_m: float | None
    uncertainty_deg: float | None

    def json(self) -> dict[str, Any]:
        return {
            "pose": pose_of(self.pose),
            "group": str(self.group),
            "placement": self.placement,
            "uncertaintyM": _round(self.uncertainty_m),
            "uncertaintyDeg": _round(self.uncertainty_deg),
        }

    @classmethod
    def of(cls, scan: SceneScan) -> Placement:
        return cls(
            matrix(scan.pose),
            scan.scene_group or scan.id,
            scan.placement,
            scan.uncertainty_m,
            scan.uncertainty_deg,
        )

    @classmethod
    def read(cls, data: dict[str, Any]) -> Placement:
        return cls(
            matrix(data["pose"]),
            UUID(data["group"]),
            data["placement"],
            data["uncertaintyM"],
            data["uncertaintyDeg"],
        )


def edges(db: Session, place: UUID, scans: dict[UUID, SceneScan]) -> list[Edge]:
    rows = db.scalars(
        select(PlaceLink).where(PlaceLink.scene_id == place, PlaceLink.removed_at.is_(None))
    )
    return [
        Edge(r.a_scan_id, r.b_scan_id, matrix(r.transform), r.sigma_m, r.sigma_deg, r.kind)
        for r in rows
        if r.a_scan_id in scans and r.b_scan_id in scans
    ]


def components(ids: list[UUID], links: list[Edge]) -> list[list[UUID]]:
    parent = {i: i for i in ids}

    def root(i: UUID) -> UUID:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for e in links:
        parent[root(e.a)] = root(e.b)
    groups: dict[UUID, list[UUID]] = defaultdict(list)
    for i in ids:
        groups[root(i)].append(i)
    return list(groups.values())


def optimise(
    fixed: dict[UUID, Array], free: list[UUID], start: dict[UUID, Array], links: list[Edge]
) -> dict[UUID, Array]:
    """Least squares over the free scans' 4-DOF corrections, the fixed ones held.

    A free scan's pose is D @ P0 with D planar, so a scan's own small tilt is kept.
    """
    from scipy.optimize import least_squares  # type: ignore[import-untyped]

    if not free:
        return {}
    index = {k: i for i, k in enumerate(free)}
    used = [e for e in links if e.a in index or e.b in index]
    # Start from a breadth-first walk out of the fixed scans.
    poses = dict(fixed)
    pending = list(used)
    while pending:
        progressed = False
        for e in list(pending):
            if e.b in poses and e.a not in poses:
                poses[e.a] = poses[e.b] @ e.transform
            elif e.a in poses and e.b not in poses:
                poses[e.b] = poses[e.a] @ np.linalg.inv(e.transform)
            else:
                if e.a in poses and e.b in poses:
                    pending.remove(e)
                continue
            pending.remove(e)
            progressed = True
        if not progressed:
            break
    x0 = []
    for k in free:
        d = flatten(poses.get(k, start[k]) @ np.linalg.inv(start[k]))
        x0 += [*d[:3, 3], yaw(d)]

    def pose(params: Array, key: UUID) -> Array:
        if key in fixed:
            return fixed[key]
        i = index[key] * 4
        return at(params[i : i + 3], float(params[i + 3])) @ start[key]

    def residuals(params: Array) -> Array:
        out: list[float] = []
        for e in used:
            predicted = pose(params, e.b) @ e.transform
            actual = pose(params, e.a)
            out.extend((predicted[:3, 3] - actual[:3, 3]) / e.sigma_m)
            out.append(wrap(yaw(predicted) - yaw(actual)) / math.radians(e.sigma_deg))
        return np.array(out)

    solution = least_squares(residuals, np.array(x0, float), method="lm" if used else "trf")
    return {k: pose(solution.x, k) for k in free}


def spread(
    sources: dict[UUID, tuple[float, float]], members: list[UUID], links: list[Edge]
) -> dict[UUID, tuple[float, float]]:
    """Each scan's uncertainty: the least-variance path from a source, variances summed."""
    adjacent: dict[UUID, list[tuple[UUID, Edge]]] = defaultdict(list)
    inside = set(members)
    for e in links:
        if e.a in inside and e.b in inside:
            adjacent[e.a].append((e.b, e))
            adjacent[e.b].append((e.a, e))
    best: dict[UUID, tuple[float, float]] = {}
    heap = [(m**2, d**2, str(k), k) for k, (m, d) in sources.items()]
    heapq.heapify(heap)
    while heap:
        vm, vd, _, key = heapq.heappop(heap)
        if key in best:
            continue
        best[key] = (math.sqrt(vm), math.sqrt(vd))
        for other, e in adjacent[key]:
            if other not in best:
                heapq.heappush(heap, (vm + e.sigma_m**2, vd + e.sigma_deg**2, str(other), other))
    return best


def vision_reach(anchor: UUID, members: list[UUID], links: list[Edge]) -> set[UUID]:
    reach, frontier = {anchor}, [anchor]
    inside = set(members)
    while frontier:
        key = frontier.pop()
        for e in links:
            if e.kind == "relocalized" or e.a not in inside or e.b not in inside:
                continue
            for x, y in ((e.a, e.b), (e.b, e.a)):
                if x == key and y not in reach:
                    reach.add(y)
                    frontier.append(y)
    return reach


@dataclass
class Plan:
    after: dict[UUID, Placement] = field(default_factory=dict)
    merged: list[dict[str, Any]] = field(default_factory=list)


def offset(
    mover: SceneScan, others: dict[UUID, SceneScan], other: UUID, relative: Array
) -> tuple[float, float]:
    """How far a photo link (`mover`'s frame to `other`'s) asks `mover` to go, at the scan
    itself, not at the far-off origin of the place: metres and degrees of heading."""
    off = matrix(others[other].pose) @ relative @ np.linalg.inv(matrix(mover.pose))
    here = matrix(mover.pose)[:3, 3]
    return (
        float(np.linalg.norm(off[:3, :3] @ here + off[:3, 3] - here)),
        abs(math.degrees(yaw(off))),
    )


def by_photos(mover: SceneScan, by_id: dict[UUID, SceneScan], links: list[Edge]) -> list[Edge]:
    """The links to settle by once `mover`'s photos were matched.

    Its phone's recognition and its first seconds no longer pull: the whole walk measures it
    better. A photo link further
    from tracking than tracking can be wrong is a lookalike's, and is left out instead."""
    kept, matched = [], False
    for e in links:
        if e.kind == "vision" and mover.id in (e.a, e.b):
            other = e.b if e.a == mover.id else e.a
            relative = e.transform if e.a == mover.id else np.linalg.inv(e.transform)
            shift, turn = offset(mover, by_id, other, relative)
            if shift > max(TRACKED_REACH_M, 3 * (mover.uncertainty_m or 0.0)) or turn > max(
                TRACKED_REACH_DEG, 3 * (mover.uncertainty_deg or 0.0)
            ):
                continue
            matched = True
        kept.append(e)
    if not matched:
        return kept
    return [e for e in kept if not (e.kind in ("relocalized", "start") and e.a == mover.id)]


def movable(movers: set[UUID], fixed: list[UUID], links: list[Edge]) -> set[UUID]:
    """The `movers` with a photo link to a scan that stays, and the scans that hang on
    nothing but their tracking frames."""
    stay = set(fixed) - movers
    vision = [(e.a, e.b) for e in links if e.kind == "vision"]
    out = {
        k
        for k in movers & set(fixed)
        if any((a == k and b in stay) or (b == k and a in stay) for a, b in vision)
    }
    while True:
        more = {
            e.a
            for e in links
            if e.kind == "relocalized"
            and e.b in out
            and e.a in fixed
            and all(x.kind == "relocalized" for x in links if e.a in (x.a, x.b))
        } - out
        if not more:
            return out
        out |= more


def plan(db: Session, place: UUID, scans: list[SceneScan], movers: set[UUID] | None = None) -> Plan:
    """Where every scan of the place should be, from its links and priors. Scans measured
    into the place stay where they are, except `movers`, just matched by their photos."""
    by_id = {x.id: x for x in scans}
    links = edges(db, place, by_id)
    anchor = anchor_of(scans)
    movers = (movers or set()) - ({anchor.id} if anchor is not None else set())
    for k in movers:
        links = by_photos(by_id[k], by_id, links)
    if anchor is not None:
        # Scans measured into the place before links were recorded (0054) have none: tie
        # them to the founding scan where they are, at a vision fit's typical sigma.
        linked = {e.a for e in links} | {e.b for e in links}
        origin = np.linalg.inv(matrix(anchor.pose))
        links += [
            Edge(x.id, anchor.id, origin @ matrix(x.pose), LEGACY_M, LEGACY_DEG, "start")
            for x in scans
            if x.id != anchor.id
            and x.id not in linked
            and x.placement == "locked"
            and x.result != "unregistered"
        ]
    nudges = {
        n.scene_group: n
        for n in db.scalars(
            select(SceneNudge)
            .where(
                SceneNudge.scene_id == place,
                SceneNudge.superseded_at.is_(None),
                SceneNudge.undone_at.is_(None),
            )
            .order_by(SceneNudge.created_at)
        )
    }
    result = Plan()
    for members in components(list(by_id), links):
        current = {k: Placement.of(by_id[k]) for k in members}
        groups: dict[UUID, list[UUID]] = defaultdict(list)
        for k in members:
            groups[current[k].group].append(k)
        main = anchor is not None and anchor.id in members
        if main:
            assert anchor is not None
            keep = current[anchor.id].group
            fixed_ids = [
                k
                for k in groups[keep]
                if current[k].placement in ("locked", "relocalized") or k == anchor.id
            ]
            loose = movable(movers, fixed_ids, links)
            fixed_ids = [k for k in fixed_ids if k not in loose]
        else:
            # The larger scene stays, then the one with the older first scan.
            keep = min(
                groups,
                key=lambda g: (-len(groups[g]), min(by_id[k].started_at for k in groups[g])),
            )
            fixed_ids = groups[keep]
        fixed = {k: current[k].pose for k in fixed_ids}
        free = [k for k in members if k not in fixed]
        solved = optimise(fixed, free, {k: current[k].pose for k in members}, links)
        poses = {**fixed, **solved}
        if len(groups) > 1:
            result.merged.append(
                {
                    "kept": str(keep),
                    "joined": [str(g) for g in groups if g != keep],
                    "main": main,
                }
            )
        if main:
            assert anchor is not None
            reach = vision_reach(anchor.id, members, links)
            sigma = spread({anchor.id: (0.0, 0.0)}, members, links)
            for k in members:
                state = (
                    current[k].placement
                    if k in fixed
                    else ("locked" if k in reach else "relocalized")
                )
                um, ud = sigma.get(k, (None, None))
                result.after[k] = Placement(
                    poses[k],
                    keep,
                    state,
                    um if k != anchor.id else None,
                    ud if k != anchor.id else None,
                )
            continue
        nudge = nudges.get(keep)
        source = by_id.get(nudge.anchor_scan_id) if nudge else None
        if nudge and source is not None and source.id in members:
            seeds = {source.id: (nudge.sigma_m, nudge.sigma_deg)}
            state = "hand"
        else:
            oldest = min(fixed_ids, key=lambda k: (by_id[k].started_at, str(k)))
            seeds = {
                oldest: (
                    current[oldest].uncertainty_m or 0.0,
                    current[oldest].uncertainty_deg or 180.0,
                )
            }
            state = "approximate"
        unknown = any(current[k].uncertainty_m is None for k in seeds) and state == "approximate"
        sigma = spread(seeds, members, links)
        for k in members:
            um, ud = sigma.get(k, (None, 180.0))
            result.after[k] = Placement(poses[k], keep, state, None if unknown else um, ud)
    return result


# --- writing moves ---------------------------------------------------------------------


def _same_pose(a: Array, b: Array) -> bool:
    # Match the identity precision of worker/photo.py. This is only for floating
    # point round trips, far below the 2 mm threshold for a visible move.
    return bool(np.allclose(a, b, rtol=0, atol=1e-9))


def _fused_tile(
    db: Session,
    head: Scene,
    sensor: UUID,
    now: datetime,
    rows: list[s.ElementRead],
    changed: dict[int, tuple[int, list[float]]],
    history: dict[str, Any],
) -> None:
    """Withdraw mixed splats. Follow every input revision until all cameras return.

    A replacement tile, missing input or edit breaks the chain. Only placement
    writes advance the expected versions. Several scans can move in one batch.
    """
    from app.api.v1.scenes import append
    from app.models.scene import Element

    key = "tile:place"
    current = {r.id: r for r in rows if r.id.startswith("kf:")}
    tile = next((r for r in rows if r.id == key), None)
    if tile is not None:
        refs = [ref for ref in tile.evidence_refs if ref.startswith("kf:")]
        if not any(ref.startswith(f"kf:{sensor}:") for ref in refs):
            return
        removed = append(db, head, s.RevisionCreate(op="remove", id=key), now)
        if any(ref not in current for ref in refs):
            return
        version = tile.version
        withdrawn = removed.version
        inputs = {ref: (current[ref].version, current[ref].pose) for ref in refs}
    else:
        latest = db.scalar(
            select(Revision)
            .where(
                Revision.scene_id == head.id,
                Revision.element_id == key,
                Revision.effective_at <= now,
            )
            .order_by(Revision.effective_at.desc(), Revision.version.desc())
            .limit(1)
        )
        if latest is None or latest.op != "remove":
            return
        field = ScenePlacement.before["_fused"]
        saved = db.scalar(
            select(field)
            .where(
                ScenePlacement.scene_id == head.id,
                field["withdrawn"].as_integer() == latest.version,
            )
            .order_by(field["through"].as_integer().desc())
            .limit(1)
        )
        if not saved:
            return
        version, withdrawn, inputs = saved["version"], latest.version, saved["inputs"]
        if any(k not in current or current[k].version != v for k, (v, _) in inputs.items()):
            return
    if not any(v in changed for v, _ in inputs.values()):
        return
    pending = False
    for k, (v, original) in inputs.items():
        new, pose = changed.get(v, (v, current[k].pose))
        inputs[k] = (new, original)
        if not _same_pose(matrix(pose), matrix(original)):
            pending = True
    if pending:
        history["_fused"] = {
            "version": version,
            "withdrawn": withdrawn,
            "inputs": inputs,
            "through": head.version,
        }
        return
    source = db.get(Element, (head.id, key, version))
    preview = db.get(ScenePreview, (head.id, version))
    if source and preview:
        item = s.ElementCreate.model_validate(source.data)
        revision = append(
            db, head, s.RevisionCreate(op="upsert", element=item, expected_version=0), now
        )
        blob_store.copy_preview(db, preview, head.id, revision.version)


def move_elements(
    db: Session,
    head: Scene,
    scan: SceneScan,
    delta: Array,
    now: datetime,
    *,
    history: dict[str, Any] | None = None,
) -> int:
    """Build each revision from its last independent edit and the total motion since."""
    from app.api.v1.scenes import Prefetched, publishers_of, refused_publishers
    from app.models.scene import Element
    from app.services.place_transfer import mesh_level

    assert scan.sensor_id is not None
    sensor = scan.sensor_id
    rows = visible_elements(db, head.id, now, now, include_unregistered=True)
    mine = [r for r in rows if r.id != "tile:place" and belongs(r, sensor)]
    # The latest geometric move includes undos. Metadata-only batches don't
    # break the chain. An intervening edit or a pre-fix version has no pointer.
    field = ScenePlacement.before["_origins"]
    roots = (
        db.scalar(
            select(field)
            .where(
                ScenePlacement.scene_id == head.id,
                ScenePlacement.scan_id == scan.id,
                field.is_not(None),
            )
            .order_by(ScenePlacement.before["_through"].as_integer().desc())
            .limit(1)
        )
        or {}
    )
    versions = [roots[str(r.version)][0] for r in mine if str(r.version) in roots]
    originals = (
        {
            e.version: e
            for e in db.scalars(
                select(Element).where(Element.scene_id == head.id, Element.version.in_(versions))
            )
        }
        if versions
        else {}
    )
    # These versions are already current under the place lock. Check publisher
    # eligibility once for the batch, just as the scene batch endpoint does.
    publishers = {key for r in mine for key in publishers_of(r.id, r)}
    known = Prefetched(
        {r.id: (r.version, "upsert") for r in mine}, refused_publishers(db, head.id, publishers)
    )
    # Library and part tiles can also carry optional previews.
    optional = [
        roots.get(str(r.version), (r.version,))[0]
        for r in mine
        if r.layer not in ("photo", "mesh") and not mesh_level(r)
    ]
    extra = (
        set(
            db.scalars(
                select(ScenePreview.version).where(
                    ScenePreview.scene_id == head.id, ScenePreview.version.in_(optional)
                )
            )
        )
        if optional
        else set()
    )
    target = delta @ matrix(scan.pose)
    saved = history if history is not None else {}
    origins: dict[str, Any] = {}
    changed = {}
    transforms: dict[tuple[float, ...], Array | None] = {}
    for row in mine:
        source = row
        total: Array | None = delta
        version, pose = roots.get(str(row.version), (row.version, scan.pose))
        e = originals.get(version)
        if e is None or e.id != row.id:
            # Its own original, or the original is gone. Never block a move for that.
            version, pose = row.version, scan.pose
        else:
            source = s.ElementRead(
                **e.data, version=version, created_at=e.created_at, superseded_at=None
            )
            key = tuple(pose)
            if key not in transforms:
                origin = matrix(pose)
                transforms[key] = (
                    None if _same_pose(target, origin) else target @ np.linalg.inv(origin)
                )
            total = transforms[key]
        write = rebase(db, head.id, head.id, sensor, sensor, total, source, [])
        write.effective_at = now
        write.expected_version = row.version
        revision = append_rebased(db, head.id, head, write, source, now, known=known)
        if version in extra:
            preview = db.get(ScenePreview, (head.id, version))
            if preview:
                blob_store.copy_preview(db, preview, head.id, revision.version)
        origins[str(revision.version)] = (version, pose)
        if row.class_name == "keyframe" and write.element:
            changed[row.version] = (revision.version, write.element.pose)
    saved["_origins"] = origins
    saved["_through"] = head.version
    _fused_tile(db, head, sensor, now, rows, changed, saved)
    return len(mine)


def commit(
    db: Session,
    head: Scene,
    scans: dict[UUID, SceneScan],
    after: dict[UUID, Placement],
    reason: str,
    now: datetime,
    *,
    batch: UUID | None = None,
    merged: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Write every changed placement as one batch, move elements, and log one event."""
    from app.api.v1.scenes import append

    batch = batch or uuid4()
    moves = []
    for key, target in after.items():
        scan = scans[key]
        before = Placement.of(scan)
        shifted = moved(before.pose, target.pose)
        if not shifted and before.json() == target.json():
            continue
        if shifted and scan.stopped_at is None:
            # A recording phone multiplies its grant into every pose it streams.
            raise ConflictError("Scan still recording")
        count = 0
        history = before.json()
        pose = list(scan.pose) if _same_pose(before.pose, target.pose) else pose_of(target.pose)
        if shifted:
            count = move_elements(
                db, head, scan, target.pose @ np.linalg.inv(before.pose), now, history=history
            )
            # Copy the original scan pose too. Even the sign of a quaternion
            # can change on a round trip through a rotation matrix.
            origins = dict.fromkeys(tuple(p) for _, p in history["_origins"].values())
            for original in origins:
                if _same_pose(target.pose, matrix(list(original))):
                    pose = list(original)
                    break
        scan.pose = pose
        scan.scene_group = target.group
        scan.placement = target.placement  # type: ignore[assignment]
        scan.uncertainty_m = target.uncertainty_m
        scan.uncertainty_deg = target.uncertainty_deg
        db.add(
            ScenePlacement(
                id=uuid4(),
                scene_id=head.id,
                batch_id=batch,
                scan_id=key,
                reason=reason,
                before=history,
                after=target.json(),
                created_at=now,
            )
        )
        moves.append(
            {
                "scanId": str(key),
                "sensorId": str(scan.sensor_id),
                "moved": shifted,
                "elements": count,
                "from": before.json(),
                "to": target.json(),
            }
        )
    if moves:
        event = s.EventCreate(
            time=now,
            kind="scene-placed",
            element_refs=[],
            payload={
                "label": "Scene placed",
                "provenance": "inferred",
                "reason": reason,
                "batch": str(batch),
                "moves": moves,
                "merged": merged or [],
            },
        )
        append(db, head, s.RevisionCreate(op="event", event=event), now)
    db.flush()
    return {"batch": str(batch), "reason": reason, "moves": moves, "merged": merged or []}


def supersede_nudges(db: Session, place: UUID, merged: list[dict[str, Any]], now: datetime) -> None:
    """A hand placement gives way once its scene is measured into another."""
    joined = [UUID(g) for m in merged for g in m["joined"]]
    kept_main = [UUID(m["kept"]) for m in merged if m["main"]]
    for nudge in db.scalars(
        select(SceneNudge).where(
            SceneNudge.scene_id == place,
            SceneNudge.scene_group.in_(joined + kept_main),
            SceneNudge.superseded_at.is_(None),
            SceneNudge.undone_at.is_(None),
        )
    ):
        nudge.superseded_at = now


def settle(
    db: Session,
    head: Scene,
    reason: str,
    now: datetime,
    batch: UUID | None = None,
    movers: set[UUID] | None = None,
) -> dict[str, Any]:
    """Re-plan the place from its links and priors and write what changed."""
    scans = place_scans(db, head.id)
    planned = plan(db, head.id, scans, movers)
    supersede_nudges(db, head.id, planned.merged, now)
    if planned.merged and reason == "realign":
        reason = "bridge"
    return commit(
        db,
        head,
        {x.id: x for x in scans},
        planned.after,
        reason,
        now,
        batch=batch,
        merged=planned.merged,
    )


# --- the whole-scan re-align -----------------------------------------------------------


def _ms(row: s.ElementRead) -> int | None:
    if row.device_ms is not None:
        return row.device_ms
    tail = row.id.rsplit(":", 1)[-1]
    return int(tail) if tail.isdigit() else None


class ObservedView(View):
    """A re-alignment view whose stored element reports observed range."""


def scan_views(
    db: Session,
    place: UUID,
    scans: list[SceneScan],
    now: datetime,
    refined: set[UUID] | None = None,
) -> dict[UUID, list[View]]:
    """Every scan's current keyframes, in the place frame, spread evenly over the walk.

    A scan with a finished model is read through that model's cameras, which the build
    turned in place by up to a degree against the saved ones (added to `refined`).

    A relocalized scan's views from before ARKit found the saved map are in another
    tracking frame, so they are left out.

    Photos taken from the recording stand alone once a scan has enough of them: the live
    ones beside them may hold another moment's position (game room, 2026-12-31: a third of
    one scan's photos were live ones, about half of them wrong by degrees).
    """
    from app.services.photo_poses import finished_cameras

    check = get_settings().place_check
    by_id = {x.id: x for x in scans}
    by_sensor = {str(x.sensor_id): x for x in scans}
    rows: dict[UUID, list[s.ElementRead]] = defaultdict(list)
    for row in visible_elements(db, place, now, now, layer="photo", class_name="keyframe"):
        owner = by_sensor.get(publisher(row.id) or "")
        if owner is None:
            continue
        # Start views carry no stamp: they were published through the grant.
        ms = _ms(row)
        if owner.relocalized_at and ms is not None and ms < owner.relocalized_at.timestamp() * 1e3:
            continue
        rows[owner.id].append(row)
    out: dict[UUID, list[View]] = {}
    for key, items in rows.items():
        recorded = [r for r in items if r.source == "capture"]
        if len(recorded) >= SHORTLIST:
            items = recorded
        items.sort(key=lambda r: (r.created_at, r.id))
        cameras = finished_cameras(db, by_id[key], items)
        if len(cameras) >= SHORTLIST:
            # Never both kinds in one scan: they disagree with each other.
            items = [r for r in items if r.version in cameras]
            if refined is not None:
                refined.add(key)
        else:
            cameras = {}
        if len(items) > MAX_VIEWS_PER_SCAN:
            pick = np.linspace(0, len(items) - 1, MAX_VIEWS_PER_SCAN).round().astype(int)
            items = [items[i] for i in sorted(set(pick))]
        views = []
        for row in items:
            preview = db.get(ScenePreview, (place, row.version))
            if preview is None:
                continue
            try:
                patch = keyframes.cached(
                    (str(place), row.version), blob_store.read(preview), row.id, row.pose
                )
                reader = View
                if (
                    check
                    and row.provenance == "observed"
                    and "estimated:true" not in row.evidence_refs
                ):
                    reader = ObservedView
                camera = cameras.get(row.version)
                if camera is None or camera.pose is None:
                    views.append(reader.read(row.pose, patch))
                else:
                    pose = pose_of(matrix(by_id[key].pose) @ matrix(camera.pose))
                    views.append(reader.read(pose, patch, camera.lens))
            except (OSError, ValueError):
                continue
        out[key] = views
    return out


def vocabulary(views: list[View]) -> tuple[Array, Array] | None:
    """A small visual vocabulary from the place's own SIFT descriptors, and its idf."""
    stack = [v.descriptors for v in views if len(v.descriptors)]
    if not stack:
        return None
    data = np.concatenate(stack).astype(np.float32)
    rng = np.random.default_rng(0)
    if len(data) > 20000:
        data = data[rng.choice(len(data), 20000, replace=False)]
    k = min(WORDS, len(data))
    cv2.setRNGSeed(0)
    _, _, centres = cv2.kmeans(
        data,
        k,
        None,
        (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0),
        1,
        cv2.KMEANS_PP_CENTERS,
    )
    words = [_words(v.descriptors, centres) for v in views]
    df = np.array([sum(1 for w in words if i in w) for i in range(k)], float)
    idf = np.log((1 + len(views)) / (1 + df))
    return centres, idf


def _words(desc: Array, centres: Array) -> set[int]:
    if not len(desc):
        return set()
    distance = ((desc[:, None, :] - centres[None]) ** 2).sum(-1)
    return set(np.argmin(distance, 1).tolist())


def describe(view: View, centres: Array, idf: Array) -> Array:
    """A tf-idf bag of visual words, L2-normalised: a cheap global shortlist key."""
    out = np.zeros(len(centres))
    if len(view.descriptors):
        distance = ((view.descriptors[:, None, :] - centres[None]) ** 2).sum(-1)
        np.add.at(out, np.argmin(distance, 1), 1)
    out *= idf
    norm = np.linalg.norm(out)
    return out / norm if norm else out


#: A re-align compares the new scan with at most this many other scans, the most recent.
MAX_REALIGN_SCANS = 12
#: And stops starting new verifications once it has spent this long comparing.
REALIGN_BUDGET_S = 20.0
#: After a build nobody waits for the answer, and the worker's shared CPU is throttled right
#: after its busiest steps: a real room (31 photos against 30) was cut off at 20 s there and
#: stayed 20 cm off.
BUILT_BUDGET_S = 300.0


@dataclass
class Candidate:
    other: UUID
    relative: Array
    sigma: tuple[float, float]
    stats: dict[str, Any]


@dataclass
class Comparison:
    """What a re-align found, read without locks (`compare`), for `apply_plan` to write.

    `poses` are the scans' poses when their views were read: a link's transform is in
    scan frames (P_other^-1 @ fit @ P_this), valid whatever moved since, provided both
    poses are the ones the views were read under. A pose that changed between the read
    and the lock drops its candidate instead.
    """

    place_id: UUID
    scan_id: UUID
    mine: list[View]
    poses: dict[UUID, list[float]]
    #: The place version the read started at, and each compared scan's sensor.
    version: int = 0
    sensors: dict[UUID, str] = field(default_factory=dict)
    candidates: list[Candidate] = field(default_factory=list)
    tried: list[dict[str, Any]] = field(default_factory=list)
    contradictions: dict[UUID, list[list[int]]] = field(default_factory=dict)
    #: The scan's path was put right since: pairs already linked were measured again.
    again: bool = False
    #: Scans read through their finished model's cameras.
    refined: set[UUID] = field(default_factory=set)
    #: Set by `apply_plan`: scans it left standing for the fixed cameras placed on them.
    held_by_cameras: set[UUID] = field(default_factory=set)


def _refused_and_existing(
    db: Session, place: UUID, scan: UUID, scans: list[SceneScan]
) -> tuple[set[frozenset[UUID]], set[frozenset[UUID]]]:
    # A person undid a link from this scan: never link it again to that scene.
    group = {x.id: x.scene_group or x.id for x in scans}
    undone = {
        group.get(r.b_scan_id if r.a_scan_id == scan else r.a_scan_id)
        for r in db.scalars(
            select(PlaceLink).where(
                PlaceLink.scene_id == place,
                PlaceLink.removed_reason == "undone",
                (PlaceLink.a_scan_id == scan) | (PlaceLink.b_scan_id == scan),
            )
        )
    }
    refused = {frozenset((scan, k)) for k, g in group.items() if g in undone}
    existing = {
        frozenset((r.a_scan_id, r.b_scan_id))
        for r in db.scalars(
            select(PlaceLink).where(
                PlaceLink.scene_id == place,
                PlaceLink.removed_at.is_(None),
                PlaceLink.kind == "vision",
            )
        )
    }
    return refused, existing


def compare(
    db: Session,
    place_id: UUID,
    scan_id: UUID,
    *,
    max_scans: int | None = None,
    budget_s: float | None = None,
    again: bool = False,
) -> Comparison:
    """The expensive half of a re-align, without locks: the stopped scan's keyframes
    against the `max_scans` most recent other scans of the place, each verified pair
    solved until `budget_s` is spent. `again` also measures the pairs already linked: the
    scan's path was put right since. Writes nothing."""
    max_scans = MAX_REALIGN_SCANS if max_scans is None else max_scans
    budget_s = REALIGN_BUDGET_S if budget_s is None else budget_s
    deadline = time.monotonic() + budget_s
    if not db.in_transaction():
        # One snapshot for the version, the poses and the keyframes below.
        db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
    # The place version first, then the history cutoff: whatever commits after the
    # version read has a later revision, which apply_plan finds under the lock.
    version = db.scalar(select(Scene.version).where(Scene.id == place_id))
    now = utcnow()
    scan = db.get(SceneScan, scan_id, populate_existing=True)
    if version is None or not scan or scan.scene_id != place_id or scan.deleted_at:
        raise NotFoundError("scan", scan_id)
    if not scan.sensor_id:
        raise NotFoundError("scan", scan_id)
    if scan.stopped_at is None:
        raise ConflictError("Scan still recording")
    scans = place_scans(db, place_id, fresh=True)
    others_by_time = sorted(
        (x for x in scans if x.id != scan.id), key=lambda x: (x.started_at, str(x.id))
    )[::-1][:max_scans]
    chosen = [scan, *others_by_time]
    refined: set[UUID] = set()
    views = scan_views(db, place_id, chosen, now, refined)
    mine = views.get(scan.id, [])
    plan = Comparison(
        place_id,
        scan.id,
        mine,
        {x.id: list(x.pose) for x in chosen},
        version=version,
        sensors={x.id: str(x.sensor_id) for x in chosen},
        again=again,
        refined=refined,
    )
    others = {k: v for k, v in views.items() if k != scan.id and v}
    if not (mine and others):
        return plan
    everything = mine + [v for vs in others.values() for v in vs]
    vocab = vocabulary(everything)
    assert vocab is not None
    centres, idf = vocab
    keys = [describe(v, centres, idf) for v in mine]
    # Per scan: its views most like the new scan's, and the new views most like
    # those. Verifying every pair would be views x views SIFT matches per scan.
    shortlist: dict[UUID, tuple[list[int], list[int]]] = {}
    for other, refs in others.items():
        sims = np.array([[float(describe(v, centres, idf) @ k) for v in refs] for k in keys])
        theirs = np.argsort(-sims.max(0))[:SHORTLIST]
        ours = np.argsort(-sims[:, theirs].max(1))[:SHORTLIST]
        shortlist[other] = (sorted(ours.tolist()), sorted(theirs.tolist()))
    refused, existing = _refused_and_existing(db, place_id, scan.id, scans)
    for turn, (other, (js, is_)) in enumerate(sorted(shortlist.items(), key=lambda kv: str(kv[0]))):
        pair = frozenset((scan.id, other))
        if pair in refused or (pair in existing and not again):
            continue
        if time.monotonic() > deadline:
            plan.tried.append(
                {
                    "scanId": str(other),
                    "views": [0, 0],
                    "automatic": False,
                    "stats": None,
                    "skipped": "budget",
                }
            )
            continue
        fit = solve([mine[j] for j in js], [others[other][i] for i in is_])
        if not fit or not fit.automatic:
            # An equal share of what is left, so one scan can't use up the others' time.
            now_s = time.monotonic()
            share = now_s + (deadline - now_s) / (len(shortlist) - turn)
            pairs: list[PhotoPair] = []
            agreed = agree(mine, others[other], share, pairs)
            fit = agreed if agreed and agreed.automatic else fit
            if not fit or not fit.automatic:
                fit = _wrong_size(mine, others[other], pairs, deadline) or fit
        plan.tried.append(
            {
                "scanId": str(other),
                "views": [len(js), len(is_)],
                "automatic": bool(fit and fit.automatic),
                "stats": fit.stats if fit else None,
            }
        )
        if not fit or not fit.automatic:
            continue
        # fit maps this scan's place coordinates onto the other's: in scan frames,
        # this scan's frame to the other's is P_other^-1 @ fit @ P_this.
        relative = (
            np.linalg.inv(matrix(plan.poses[other])) @ fit.transform @ matrix(plan.poses[scan.id])
        )
        plan.candidates.append(Candidate(other, relative, vision_sigma(fit), dict(fit.stats)))
    # Spend only what live left. A late failure discards the entire review.
    if plan.candidates and get_settings().place_check:
        try:
            plan.contradictions = _check_pictures(db, plan, chosen, views, deadline)
        except Exception:
            log.warning("Picture check unavailable, keeping live comparison")
    return plan


def _wrong_size(
    mine: list[View], refs: list[View], pairs: list[PhotoPair], deadline: float
) -> Fit | None:
    """A scan whose path is the wrong size, only when the pictures confirm the position."""
    from app.services import path_size, place_check

    found = path_size.fit(mine, refs, pairs) if get_settings().place_check else None
    if not found or not found[0].automatic:
        return None
    fit, ours, theirs = found
    # `replace` keeps each view's class, so estimated depth stays out here as well.
    a, b = ([v for v in views if isinstance(v, ObservedView)] for views in (ours, theirs))
    # It ends the search for this scan, so it may run a little past the deadline.
    until = max(deadline, time.monotonic() + 0.5)
    try:
        ok = place_check.confirms(a, b, fit.transform, until)
    except (TimeoutError, MemoryError, ValueError, OSError):
        ok = False
    log.info("Wrong path size: %s, pictures %s", fit.stats, "agree" if ok else "do not agree")
    return fit if ok else None


def _automatic(a: SceneScan, b: SceneScan) -> bool:
    return (a.scene_group or a.id) != (b.scene_group or b.id) and all(
        x.placement != "hand" and x.result not in ("confirmed", "moved") for x in (a, b)
    )


def _check_pictures(
    db: Session,
    plan: Comparison,
    chosen: list[SceneScan],
    views: dict[UUID, list[View]],
    deadline: float,
) -> dict[UUID, list[list[int]]]:
    from app.services import place_check

    until = min(deadline, time.monotonic() + place_check.BUDGET_S)
    scan = chosen[0]
    eligible = {x.id: x for x in chosen[1:] if _automatic(scan, x)}
    # A scan of the wrong size was checked with its photos where they really were; as stored
    # they are too far off to compare (`_wrong_size`).
    unseen = [c for c in plan.candidates if "offM" not in c.stats]
    if not any(c.other in eligible for c in unseen):
        return {}
    if time.monotonic() >= until:
        raise TimeoutError
    # A failed optional read must not poison the live transaction.
    with db.begin_nested():
        phones = set(
            db.scalars(
                select(Sensor.id).where(Sensor.scene_id == plan.place_id, Sensor.kind == "phone")
            )
        )

    def observed(x: SceneScan) -> list[View]:
        return (
            [v for v in views[x.id] if isinstance(v, ObservedView)] if x.sensor_id in phones else []
        )

    mine = observed(scan)
    held = {}
    for c in unseen:
        other = eligible.get(c.other)
        if other is None or not mine:
            continue
        fit = matrix(other.pose) @ c.relative @ np.linalg.inv(matrix(scan.pose))
        refs = observed(other)
        if not refs:
            continue
        counts = place_check.check(mine, refs, fit, until)
        if counts:
            held[c.other] = counts
    if time.monotonic() >= until:
        raise TimeoutError
    return held


def changed_since(db: Session, place: UUID, plan: Comparison) -> set[UUID]:
    """The compared scans whose keyframes have a revision after the plan's version."""
    if not plan.sensors:
        return set()
    owner = {sensor: key for key, sensor in plan.sensors.items()}
    rows = db.scalars(
        select(Revision.element_id)
        .where(
            Revision.scene_id == place,
            Revision.version > plan.version,
            or_(*[Revision.element_id.like(f"kf:{sensor}:%") for sensor in owner]),
        )
        .distinct()
    )
    found = {publisher(row) for row in rows if row}
    return {owner[sensor] for sensor in found if sensor in owner}


def _record_hold(
    db: Session, scan: SceneScan, other: SceneScan, counts: list[list[int]], now: datetime
) -> None:
    # Under the place lock. One inactive row per unordered pair, even on retries
    # from the other endpoint. It never participates in undo or graph edges.
    reason = "picture-contradiction"
    pair = (scan.id, other.id)
    row = db.scalar(
        select(PlaceLink).where(
            PlaceLink.scene_id == scan.scene_id,
            PlaceLink.removed_reason == reason,
            PlaceLink.a_scan_id.in_(pair),
            PlaceLink.b_scan_id.in_(pair),
        )
    )
    if row is None:
        row = PlaceLink(id=uuid4(), scene_id=scan.scene_id, kind="vision", removed_reason=reason)
        db.add(row)
    row.a_scan_id, row.b_scan_id = pair
    row.created_at = row.removed_at = now
    row.transform = pose_of(np.linalg.inv(matrix(other.pose)) @ matrix(scan.pose))
    row.sigma_m, row.sigma_deg = scan.uncertainty_m or 0.0, scan.uncertainty_deg or 0.0
    row.stats = {"reason": reason, "regions": counts}


def apply_plan(db: Session, plan: Comparison) -> dict[str, Any]:
    """The cheap half: lock the place, re-check what `compare` read, write the links that
    still hold and settle the place. The caller commits."""
    from app.api.v1.scenes import scene
    from app.services import scan_build

    head = scene(db, plan.place_id, lock=True)
    scan = db.get(SceneScan, plan.scan_id, with_for_update=True, populate_existing=True)
    if not scan or scan.scene_id != head.id or scan.deleted_at or not scan.sensor_id:
        raise NotFoundError("scan", plan.scan_id)
    if scan.stopped_at is None:
        raise ConflictError("Scan still recording")
    now = utcnow()
    batch = uuid4()
    scans = place_scans(db, head.id, fresh=True)
    by_id = {x.id: x for x in scans}
    refresh_relocalized(db, scan, plan.mine)
    refused, existing = _refused_and_existing(db, head.id, scan.id, scans)
    changed = changed_since(db, head.id, plan)
    held: list[tuple[Candidate, SceneScan]] = []
    measured: set[UUID] = set()
    for candidate in plan.candidates:
        other = by_id.get(candidate.other)
        pair = frozenset((scan.id, candidate.other))
        if other is None or pair in refused or (pair in existing and not plan.again):
            continue
        if changed & {scan.id, other.id}:
            # Its keyframes were rewritten after the read: the views may be torn.
            continue
        if list(other.pose) != plan.poses[other.id] or list(scan.pose) != plan.poses[scan.id]:
            # Moved between the read and the lock: its views may be torn; next re-align.
            continue
        if other.id in plan.contradictions and _automatic(scan, other):
            if (
                str(scan.sensor_id) != plan.sensors[scan.id]
                or str(other.sensor_id) != plan.sensors[other.id]
            ):
                continue
            held.append((candidate, other))
            continue
        measured.add(other.id)
        if pair in existing:
            replace_link(db, scan, other, now)
        sigma, stats = candidate.sigma, candidate.stats
        if any(x.id not in plan.refined and scan_build.path_pending(db, x) for x in (scan, other)):
            sigma = (math.hypot(sigma[0], PATH_PENDING_M), sigma[1])
            stats = {**stats, "pathPending": True}
        link(
            db,
            head.id,
            scan,
            other,
            "vision",
            candidate.relative,
            sigma,
            stats,
            batch,
            now,
        )
    scan.realigned_at = now
    # Photos that matched may move a scan placed by its phone's recognition alone, and any
    # scan once its path was put right. The founding scan never moves: when its own path
    # was, the scans just measured against it do. Either scan of a pair can be the one that
    # was compared, so a recognised scan moves from the other side too.
    anchor = anchor_of(scans)
    founding = anchor is not None and scan.id == anchor.id
    if measured and not founding and (plan.again or scan.placement == "relocalized"):
        movers = {scan.id}
    elif founding and plan.again:
        movers = measured
    else:
        movers = {k for k in measured if by_id[k].placement == "relocalized"}
    # Moving a scan would leave the cameras placed on it behind, without anyone noticing.
    plan.held_by_cameras = movers & watched(db, head.id, scans)
    movers = movers - plan.held_by_cameras
    if plan.held_by_cameras:
        log.info("Not moved, fixed cameras may stand on them: %d scans", len(plan.held_by_cameras))
    if held:
        try:
            with db.begin_nested():
                summary = settle(db, head, "realign", now, batch, movers)
                for _, other in held:
                    _record_hold(db, scan, other, plan.contradictions[other.id], now)
        except Exception:
            log.warning("Picture check audit unavailable, keeping live comparison")
            for candidate, other in held:
                link(
                    db,
                    head.id,
                    scan,
                    other,
                    "vision",
                    candidate.relative,
                    candidate.sigma,
                    candidate.stats,
                    batch,
                    now,
                )
            summary = settle(db, head, "realign", now, batch, movers)
    else:
        summary = settle(db, head, "realign", now, batch, movers)
    summary["compared"] = plan.tried
    return summary


def realign(db: Session, place_id: UUID, scan_id: UUID) -> dict[str, Any]:
    """Compare a stopped scan's keyframes with the place's other scans (`compare`), link
    every scan it verifiably overlaps and settle the place (`apply_plan`). The caller
    commits. The comparison takes no lock; only the write holds the place."""
    return apply_plan(db, compare(db, place_id, scan_id))


def watched(db: Session, place: UUID, scans: list[SceneScan]) -> set[UUID]:
    """The scans a fixed camera may have been placed on: those that began before the newest
    saved position of one. A camera's position doesn't say which scan it was found on, and
    doesn't follow a scan that moves."""
    newest = db.scalar(
        select(func.max(Calibration.created_at))
        .join(Sensor, Sensor.id == Calibration.sensor_id)
        .where(
            Sensor.scene_id == place,
            Sensor.kind != "phone",
            Sensor.retired.is_(False),
            Calibration.version == Sensor.calibration_version,
            Calibration.data["registration"].as_string() == "registered",
        )
    )
    return {x.id for x in scans if newest is not None and x.started_at <= newest}


def replace_link(db: Session, scan: SceneScan, other: SceneScan, now: datetime) -> None:
    """The pair was measured again: its older photo link steps down (`undo` puts it back)."""
    pair = (scan.id, other.id)
    for row in db.scalars(
        select(PlaceLink).where(
            PlaceLink.kind == "vision",
            PlaceLink.removed_at.is_(None),
            PlaceLink.a_scan_id.in_(pair),
            PlaceLink.b_scan_id.in_(pair),
        )
    ):
        row.removed_at, row.removed_reason = now, MEASURED_AGAIN
    db.flush()


def refresh_relocalized(db: Session, scan: SceneScan, views: list[View]) -> None:
    """Drift since relocalization: ~1% of the path walked after it, on top of a few cm."""
    rows = list(
        db.scalars(
            select(PlaceLink).where(
                PlaceLink.a_scan_id == scan.id,
                PlaceLink.kind == "relocalized",
                PlaceLink.removed_at.is_(None),
            )
        )
    )
    if not rows:
        return
    if len(views) >= 2:
        centres = np.array([v.pose[:3] for v in views])
        walked = float(np.linalg.norm(np.diff(centres, axis=0), axis=1).sum())
    elif scan.walked_m is not None:
        # The phone's own total for the session: an upper bound on the walk after.
        walked = scan.walked_m
    else:
        return
    # A tracking reset after relocalizing breaks the shared frame until ARKit finds the
    # map again; without knowing when, widen the link rather than trust it.
    resets = scan.tracking_resets or 0
    for row in rows:
        row.sigma_m = RELOCALIZED_M + DRIFT_PER_M * walked + RESET_M * resets
        row.sigma_deg = RELOCALIZED_DEG + DRIFT_DEG_PER_M * walked + RESET_DEG * resets
        row.stats = {**row.stats, "walkedM": round(walked, 3), "trackingResets": resets}


def on_relocalized(
    db: Session, scan: SceneScan, at: datetime | None, camera_pose: list[float] | None = None
) -> PlaceLink | None:
    """A mid-scan relocalization event (POST /scenes/{id}/scans/{scanId}/events, type
    "relocalized"): ARKit found its place in `scan.previous_scan_id`'s saved world map.

    `camera_pose` is the camera at that moment (16 floats, column-major 4x4) in the
    shared tracking frame; it is kept on the link. The caller holds the place lock and
    commits. Returns None, changing nothing, when the claim does not hold.
    """
    if scan.previous_scan_id is None or scan.ar_session_id is None or scan.deleted_at:
        return None
    claim = s.MatchScan(ar_session_id=scan.ar_session_id, previous_scan_id=scan.previous_scan_id)
    previous = relocalized_source(db, scan.scene_id, scan, claim)
    if previous is None:
        return None
    if scan.placement == "hand" or (
        scan.placement == "approximate" and list(scan.pose) != list(previous.pose)
    ):
        # The scan streamed through another guess: only a re-align can fix that.
        return None
    now = utcnow()
    row = relocalized(db, scan.scene_id, scan, previous, at, now)
    if row is not None and camera_pose is not None and len(camera_pose) == 16:
        camera = np.asarray(camera_pose, float).reshape(4, 4).T
        row.stats = {**row.stats, "cameraPose": pose_of(camera)}
    if scan.result == "approximate":
        scan.result = "relocalized"
    if scan.stopped_at is not None:
        from app.api.v1.scenes import scene

        settle(db, scene(db, scan.scene_id, lock=True), "relocalized", now)
    else:
        scan.scene_group = previous.scene_group or previous.id
        scan.placement = tracked(previous.placement)
        scan.uncertainty_m = math.hypot(previous.uncertainty_m or 0, RELOCALIZED_M)
        scan.uncertainty_deg = math.hypot(previous.uncertainty_deg or 0, RELOCALIZED_DEG)
    db.flush()
    return row


def realign_capture(db: Session, capture_id: UUID, *, again: bool = False) -> dict[str, Any] | None:
    """The post-upload hook: re-align the scan a finished photo pass belongs to. The caller
    commits. The read ends before the write starts, so no connection sits idle inside a
    transaction for as long as the comparison takes."""
    scan = db.scalar(select(SceneScan).where(SceneScan.capture_id == capture_id))
    if scan is None or scan.deleted_at is not None or scan.stopped_at is None:
        return None
    place, key = scan.scene_id, scan.id
    db.rollback()
    plan = compare(db, place, key, budget_s=BUILT_BUDGET_S, again=again)
    db.rollback()
    return apply_plan(db, plan)


# --- by hand and undo ------------------------------------------------------------------


def nudge(
    db: Session,
    place_id: UUID,
    group: UUID,
    target: Array,
    *,
    adjust: bool,
    sigma: tuple[float, float],
) -> dict[str, Any]:
    """Set (or adjust by) a scene's pose in the place frame: x, y, z and yaw.

    `target` is the scene's anchor scan origin pose for a set, or a place-frame change
    about that origin for an adjust. Refused for the place's own measured scene.
    """
    from app.api.v1.scenes import scene

    head = scene(db, place_id, lock=True)
    scans = place_scans(db, head.id)
    members = [x for x in scans if (x.scene_group or x.id) == group]
    if not members:
        raise NotFoundError("scene", group)
    anchor = anchor_of(scans)
    if anchor is not None and anchor in members:
        raise ConflictError("This scene is measured into the place")
    if any(x.stopped_at is None for x in members):
        raise ConflictError("Scan still recording")
    first = min(members, key=lambda x: (x.started_at, str(x.id)))
    origin = matrix(first.pose)
    if adjust:
        pivot = origin[:3, 3]
        delta = at(pivot + target[:3, 3], yaw(target)) @ at(-pivot, 0.0)
    else:
        delta = target @ np.linalg.inv(flatten(origin))
    delta = flatten(delta)
    now = utcnow()
    batch = uuid4()
    for old in db.scalars(
        select(SceneNudge).where(
            SceneNudge.scene_id == head.id,
            SceneNudge.scene_group == group,
            SceneNudge.superseded_at.is_(None),
            SceneNudge.undone_at.is_(None),
        )
    ):
        old.superseded_at = now
    db.add(
        SceneNudge(
            id=uuid4(),
            scene_id=head.id,
            scene_group=group,
            anchor_scan_id=first.id,
            pose=pose_of(delta @ origin),
            sigma_m=sigma[0],
            sigma_deg=sigma[1],
            batch_id=batch,
            created_at=now,
        )
    )
    # Uncertainty inside the scene grows along its links from the anchor.
    sigmas = spread(
        {first.id: sigma}, [x.id for x in members], edges(db, head.id, {x.id: x for x in members})
    )
    after = {
        x.id: Placement(delta @ matrix(x.pose), group, "hand", *sigmas.get(x.id, sigma))
        for x in members
    }
    db.flush()
    summary = commit(db, head, {x.id: x for x in scans}, after, "nudge", now, batch=batch)
    return summary


def undo(db: Session, place_id: UUID, batch: UUID) -> dict[str, Any]:
    """Put every scan of a batch back, as a new batch. Only the newest change of each
    scan can be undone, so an undo never jumps over a later one."""
    from app.api.v1.scenes import scene

    head = scene(db, place_id, lock=True)
    rows = list(
        db.scalars(
            select(ScenePlacement).where(
                ScenePlacement.scene_id == head.id,
                ScenePlacement.batch_id == batch,
                ScenePlacement.undone_at.is_(None),
            )
        )
    )
    links = list(
        db.scalars(
            select(PlaceLink).where(
                PlaceLink.scene_id == head.id,
                PlaceLink.batch_id == batch,
                PlaceLink.removed_at.is_(None),
            )
        )
    )
    nudges = list(
        db.scalars(
            select(SceneNudge).where(SceneNudge.scene_id == head.id, SceneNudge.batch_id == batch)
        )
    )
    if not rows and not links and not nudges:
        raise NotFoundError("placement", batch)
    for row in rows:
        newer = db.scalar(
            select(ScenePlacement.id).where(
                ScenePlacement.scan_id == row.scan_id,
                ScenePlacement.undone_at.is_(None),
                ScenePlacement.created_at > row.created_at,
                ScenePlacement.batch_id != batch,
                # An undo puts back what came before it, so it never blocks the one before.
                ScenePlacement.reason != "undo",
            )
        )
        if newer:
            raise ConflictError("A later placement changed this scene")
    now = utcnow()
    scans = {x.id: x for x in place_scans(db, head.id)}
    after = {r.scan_id: Placement.read(r.before) for r in rows if r.scan_id in scans}
    for edge in links:
        edge.removed_at, edge.removed_reason = now, "undone"
        # A link this batch measured again comes back.
        for old in db.scalars(
            select(PlaceLink).where(
                PlaceLink.scene_id == head.id,
                PlaceLink.removed_reason == MEASURED_AGAIN,
                PlaceLink.removed_at == edge.created_at,
                PlaceLink.a_scan_id.in_((edge.a_scan_id, edge.b_scan_id)),
                PlaceLink.b_scan_id.in_((edge.a_scan_id, edge.b_scan_id)),
            )
        ):
            old.removed_at = old.removed_reason = None
    for n in nudges:
        n.undone_at = now
    if rows:
        created = rows[0].created_at
        # A hand placement this batch superseded comes back.
        for n in db.scalars(
            select(SceneNudge).where(
                SceneNudge.scene_id == head.id,
                SceneNudge.superseded_at == created,
                SceneNudge.undone_at.is_(None),
                SceneNudge.batch_id != batch,
            )
        ):
            n.superseded_at = None
    for row in rows:
        row.undone_at = now
    db.flush()
    return commit(db, head, scans, after, "undo", now)


def scenes(db: Session, place_id: UUID) -> dict[str, Any]:
    scans = place_scans(db, place_id)
    anchor = anchor_of(scans)
    groups: dict[UUID, list[SceneScan]] = defaultdict(list)
    for x in scans:
        groups[x.scene_group or x.id].append(x)
    links = db.scalars(
        select(PlaceLink).where(PlaceLink.scene_id == place_id, PlaceLink.removed_at.is_(None))
    )
    batches = db.execute(
        select(ScenePlacement.batch_id, ScenePlacement.reason, ScenePlacement.created_at)
        .where(ScenePlacement.scene_id == place_id, ScenePlacement.undone_at.is_(None))
        .distinct()
        .order_by(ScenePlacement.created_at.desc())
        .limit(20)
    ).all()
    return {
        "scenes": [
            {
                "sceneGroup": key,
                "main": anchor is not None and anchor in members,
                "placement": "locked"
                if anchor is not None and anchor in members
                else members[0].placement,
                "uncertaintyM": max(
                    (x.uncertainty_m for x in members if x.uncertainty_m is not None), default=None
                ),
                "uncertaintyDeg": max(
                    (x.uncertainty_deg for x in members if x.uncertainty_deg is not None),
                    default=None,
                ),
                "scans": [s.ScanRead.model_validate(x) for x in members],
            }
            for key, members in groups.items()
        ],
        "links": [
            {
                "aScanId": r.a_scan_id,
                "bScanId": r.b_scan_id,
                "kind": r.kind,
                "sigmaM": r.sigma_m,
                "sigmaDeg": r.sigma_deg,
            }
            for r in links
        ],
        "batches": [{"batch": b, "reason": r, "createdAt": c} for b, r, c in batches],
    }
