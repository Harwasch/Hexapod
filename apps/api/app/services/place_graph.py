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
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID, uuid4

import cv2
import numpy as np
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models.base import utcnow
from app.models.scene import (
    Element,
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
from app.services.relocalize import Array, Fit, View, agree, matrix, pose_of, solve
from app.services.scene_history import publisher, visible_elements

if TYPE_CHECKING:
    from app.services.joint_solve import Photo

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
    rms = fit.stats["rmsM"]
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
    *,
    removed_reason: str | None = None,
) -> PlaceLink:
    row = PlaceLink(
        id=uuid4(),
        scene_id=place,
        a_scan_id=a.id,
        b_scan_id=b.id,
        kind=kind,
        transform=pose_of(transform if removed_reason else flatten(transform)),
        sigma_m=float(sigma[0]),
        sigma_deg=float(sigma[1]),
        stats=stats,
        batch_id=batch,
        created_at=now,
    )
    if removed_reason:
        row.removed_at, row.removed_reason = now, removed_reason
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


def plan(db: Session, place: UUID, scans: list[SceneScan]) -> Plan:
    """Where every scan of the place should be, from its links and priors."""
    by_id = {x.id: x for x in scans}
    links = edges(db, place, by_id)
    anchor = anchor_of(scans)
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


def _restore_element(
    db: Session, head: Scene, key: str, version: int, current: int, now: datetime
) -> None:
    """Replay the original geometry. Bounding a rotated box twice enlarges it,
    and the inverse of a quantised splat transform cannot recover its bytes."""
    from app.api.v1.scenes import append
    from app.services.place_transfer import mesh_level, preview_url, transfer_instance

    source = db.get(Element, (head.id, key, version))
    if not source:
        raise ConflictError("Missing original element")
    item = s.ElementCreate.model_validate(source.data)
    if mesh_level(item):
        item.url = preview_url(head.id, head.version + 1)
    if item.evidence_refs and item.evidence_refs[0].startswith("library/instances/"):
        transfer_instance(db, head.id, head.id, item, np.eye(4))
    revision = append(
        db, head, s.RevisionCreate(op="upsert", element=item, expected_version=current), now
    )
    if item.layer in ("photo", "mesh") or mesh_level(item):
        preview = db.get(ScenePreview, (head.id, version))
        if not preview:
            raise ConflictError("Missing original preview")
        blob_store.copy_preview(db, preview, head.id, revision.version)


def move_elements(
    db: Session,
    head: Scene,
    scan: SceneScan,
    delta: Array,
    now: datetime,
    *,
    saved: dict[str, int] | None = None,
    originals: dict[str, int] | None = None,
) -> int:
    """Rigidly move a scan's own elements by `delta` (place frame), as new revisions.

    History keeps the old ones: a viewer at an earlier time sees the earlier placement.
    A fused place tile with this scan's evidence cannot be split, so it is withdrawn for
    build-up to re-fit, as a move between places does.
    """
    from app.api.v1.scenes import append

    assert scan.sensor_id is not None
    sensor = scan.sensor_id
    count = 0
    for row in visible_elements(db, head.id, now, now, include_unregistered=True):
        if row.id == "tile:place" and any(
            ref.startswith(f"kf:{sensor}:") for ref in row.evidence_refs
        ):
            removed = append(db, head, s.RevisionCreate(op="remove", id=row.id), now)
            if saved is not None:
                saved["withdrawn"], saved["fused"] = removed.version, row.version
            continue
        if not belongs(row, sensor):
            continue
        # Only versions written by this move are replayed. A later edit must
        # instead follow the scan back through the ordinary rebase path.
        if originals and str(row.version) in originals:
            _restore_element(db, head, row.id, originals[str(row.version)], row.version, now)
            count += 1
            continue
        write = rebase(db, head.id, head.id, sensor, sensor, delta, row, [])
        write.effective_at = now
        if write.preview_base64 is not None:
            write.expected_version = row.version
        revision = append_rebased(db, head.id, head, write, row, now)
        if saved is not None:
            saved[str(revision.version)] = row.version
        count += 1
    return count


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
    joint: bool = False,
    restore: dict[UUID, dict[str, Any]] | None = None,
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
        prior = before.json()
        saved: dict[str, int] | None = {} if joint else None
        if joint:
            prior.update(
                originals=saved,
                pose=list(scan.pose),
                groupUnset=scan.scene_group is None,
                uncertaintyM=scan.uncertainty_m,
                uncertaintyDeg=scan.uncertainty_deg,
                realigned=scan.realigned_at.isoformat() if scan.realigned_at else None,
            )
        prior_joint = restore.get(key) if restore else None
        if shifted:
            count = move_elements(
                db,
                head,
                scan,
                target.pose @ np.linalg.inv(before.pose),
                now,
                saved=saved,
                originals=prior_joint["originals"] if prior_joint else None,
            )
        scan.pose = prior_joint["pose"] if prior_joint else pose_of(target.pose)
        scan.scene_group = None if prior_joint and prior_joint["groupUnset"] else target.group
        if prior_joint:
            stamp = prior_joint["realigned"]
            scan.realigned_at = datetime.fromisoformat(stamp) if stamp else None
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
                before=prior,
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
    # A fused tile may depend on several moved scans. Restore it once, after
    # every contributor is back, unless it was subsequently replaced or deleted.
    for prior in (restore or {}).values():
        originals = prior["originals"]
        if "withdrawn" in originals:
            latest = db.scalar(
                select(Revision.version)
                .where(Revision.scene_id == head.id, Revision.element_id == "tile:place")
                .order_by(Revision.version.desc())
                .limit(1)
            )
            if latest == originals["withdrawn"]:
                _restore_element(db, head, "tile:place", originals["fused"], 0, now)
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
    *,
    joint: bool = False,
) -> dict[str, Any]:
    """Re-plan the place from its links and priors and write what changed."""
    scans = place_scans(db, head.id)
    planned = plan(db, head.id, scans)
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
        joint=joint,
    )


# --- the whole-scan re-align -----------------------------------------------------------


def _ms(row: s.ElementRead) -> int | None:
    if row.device_ms is not None:
        return row.device_ms
    tail = row.id.rsplit(":", 1)[-1]
    return int(tail) if tail.isdigit() else None


@dataclass
class JointRead:
    photos: dict[UUID, list[Photo]] = field(default_factory=dict)
    references: list[UUID] = field(default_factory=list)


def scan_views(
    db: Session,
    place: UUID,
    scans: list[SceneScan],
    now: datetime,
    *,
    joint: JointRead | None = None,
) -> dict[UUID, list[View]]:
    """Every scan's current keyframes, in the place frame, spread evenly over the walk.

    A relocalized scan's views from before ARKit found the saved map are in another
    tracking frame, so they are left out.
    """
    by_sensor = {str(x.sensor_id): x for x in scans}
    if joint is not None:
        from app.services.joint_solve import Photo

        phones = set(
            db.scalars(select(Sensor.id).where(Sensor.scene_id == place, Sensor.kind == "phone"))
        )
        sensor_depth = {x.id for x in scans if x.sensor_id in phones}
        tracked = {x.id for x in scans if x.id in sensor_depth and not x.tracking_resets}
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
        items.sort(key=lambda r: (r.created_at, r.id))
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
            except (OSError, ValueError):
                continue
            try:
                views.append(View.read(row.pose, patch))
                has_depth = True
            except (OSError, ValueError):
                # An empty grid can still carry usable pixels for resection.
                has_depth = False
            if joint is not None:
                measured = (
                    has_depth
                    and key in sensor_depth
                    and row.provenance == "observed"
                    and "estimated:true" not in row.evidence_refs
                )
                joint.photos.setdefault(key, []).append(
                    Photo(row.pose, patch, measured, measured and key in tracked)
                )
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
class LinkReview:
    others: list[UUID]  # First is the endpoint. All were used in the solve.
    stats: dict[str, Any]
    proposal: Candidate | None = None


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
    reviews: list[LinkReview] = field(default_factory=list)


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
    joint: JointRead | None = None,
) -> Comparison:
    """The expensive half of a re-align, without locks: the stopped scan's keyframes
    against the `max_scans` most recent other scans of the place, each verified pair
    solved until `budget_s` is spent. Writes nothing."""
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
    blocked = None
    if joint is not None and scan.placement != "locked":
        views = scan_views(db, place_id, chosen, now, joint=joint)
        blocked = _refused_and_existing(db, place_id, scan.id, scans)
        joint.references = [
            x.id
            for x in others_by_time
            if x.placement == "locked"
            and x.stopped_at
            and any(p.measured for p in joint.photos.get(x.id, []))
            and not any(frozenset((scan.id, x.id)) in pairs for pairs in blocked)
        ]
    else:
        views = scan_views(db, place_id, chosen, now)
    mine = views.get(scan.id, [])
    plan = Comparison(
        place_id,
        scan.id,
        mine,
        {x.id: list(x.pose) for x in chosen},
        version=version,
        sensors={x.id: str(x.sensor_id) for x in chosen},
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
    refused, existing = blocked or _refused_and_existing(db, place_id, scan.id, scans)
    for turn, (other, (js, is_)) in enumerate(sorted(shortlist.items(), key=lambda kv: str(kv[0]))):
        pair = frozenset((scan.id, other))
        if pair in refused or pair in existing:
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
            agreed = agree(mine, others[other], share)
            fit = agreed if agreed and agreed.automatic else fit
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
    return plan


def _review_links(plan: Comparison, read: JointRead, deadline: float) -> None:
    """The comparison snapshot is detached. Never hold a connection during adjustment."""
    mine = plan.scan_id
    if not read.photos.get(mine):
        return
    from app.services import joint_solve

    # Test each new live link at its own placement. Only a live refusal makes
    # room for one new proposal against the fixed place.
    groups: list[tuple[list[UUID], Array | None]] = [
        (
            [c.other],
            flatten(
                matrix(plan.poses[c.other])
                @ flatten(c.relative)
                @ np.linalg.inv(matrix(plan.poses[mine]))
            ),
        )
        for c in plan.candidates
        if c.other in read.photos
    ]
    if not plan.candidates and read.references:
        groups.append((read.references, None))
    try:
        for others, live in groups:
            if time.monotonic() >= deadline:
                raise TimeoutError
            decision = joint_solve.review([read.photos[k] for k in [*others, mine]], live, deadline)
            if decision.stats.get("reason") == "memory":
                raise MemoryError
            if decision.stats.get("reason") == "deadline" or time.monotonic() >= deadline:
                raise TimeoutError
            proposal = None
            stats = dict(decision.stats)
            if decision.fit is not None and live is None:
                others = others.copy()
                other = others.pop(decision.reference)
                others.insert(0, other)
                relative = (
                    np.linalg.inv(matrix(plan.poses[other]))
                    @ decision.fit.transform
                    @ matrix(plan.poses[mine])
                )
                proposal = Candidate(other, relative, vision_sigma(decision.fit), stats)
            if live is None or stats.get("reason"):
                plan.reviews.append(LinkReview(others, stats, proposal))
    except (TimeoutError, MemoryError) as error:
        # Discard all partial results, keeping the original live decision.
        reason = "memory" if isinstance(error, MemoryError) else "deadline"
        plan.reviews = [
            LinkReview(keys, {"method": "joint", "reason": reason}) for keys, _ in groups
        ]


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


def apply_plan(db: Session, plan: Comparison) -> dict[str, Any]:
    """The cheap half: lock the place, re-check what `compare` read, write the links that
    still hold and settle the place. The caller commits."""
    from app.api.v1.scenes import scene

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
    audits: list[tuple[SceneScan, dict[str, Any]]] = []
    proposal = None
    for review in plan.reviews:
        endpoint = by_id.get(review.others[0])
        if endpoint is None:
            continue
        stats = review.stats
        participants = [scan.id, *review.others]
        if (
            scan.placement == "locked"
            or any(
                k not in by_id
                or k in changed
                or list(by_id[k].pose) != plan.poses[k]
                or str(by_id[k].sensor_id) != plan.sensors[k]
                for k in participants
            )
            or any(frozenset((scan.id, k)) in refused | existing for k in review.others)
            or (
                review.proposal is not None
                and any(by_id[k].placement != "locked" for k in review.others)
            )
        ):
            stats = {**stats, "reason": "stale or refused"}
        elif review.proposal:
            proposal = review.proposal
            continue
        audits.append((endpoint, stats))
    candidates = [proposal] if proposal else plan.candidates
    for candidate in candidates:
        other = by_id.get(candidate.other)
        pair = frozenset((scan.id, candidate.other))
        if other is None or pair in refused or pair in existing:
            continue
        if changed & {scan.id, other.id}:
            # Its keyframes were rewritten after the read: the views may be torn.
            continue
        if list(other.pose) != plan.poses[other.id] or list(scan.pose) != plan.poses[scan.id]:
            # Moved between the read and the lock: its views may be torn; next re-align.
            continue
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
    if proposal is not None:
        summary = settle(db, head, "realign", now, batch, joint=True)
        scan.realigned_at = now
    else:
        scan.realigned_at = now
        summary = settle(db, head, "realign", now, batch)
    for endpoint, stats in audits:
        kept = np.linalg.inv(matrix(endpoint.pose)) @ matrix(scan.pose)
        link(
            db,
            head.id,
            scan,
            endpoint,
            "vision",
            kept,
            (0.0, 0.0),
            stats,
            None,
            now,
            removed_reason="joint-refused",
        )
    summary["compared"] = plan.tried
    return summary


def realign(db: Session, place_id: UUID, scan_id: UUID) -> dict[str, Any]:
    """Compare a stopped scan's keyframes with the place's other scans (`compare`), link
    every scan it verifiably overlaps and settle the place (`apply_plan`). The caller
    commits. The comparison takes no lock; only the write holds the place."""
    return apply_plan(db, compare(db, place_id, scan_id))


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


def realign_capture(db: Session, capture_id: UUID) -> dict[str, Any] | None:
    """The post-upload hook: re-align the scan a finished photo pass belongs to. The caller
    commits. The read ends before the write starts, so no connection sits idle inside a
    transaction for as long as the comparison takes."""
    scan = db.scalar(select(SceneScan).where(SceneScan.capture_id == capture_id))
    if scan is None or scan.deleted_at is not None or scan.stopped_at is None:
        return None
    place, key = scan.scene_id, scan.id
    db.rollback()
    from app.config import get_settings

    if get_settings().joint_solve:
        deadline = time.monotonic() + BUILT_BUDGET_S
        read = JointRead()
        plan = compare(db, place, key, budget_s=BUILT_BUDGET_S, joint=read)
        db.rollback()
        _review_links(plan, read, deadline)
    else:
        plan = compare(db, place, key, budget_s=BUILT_BUDGET_S)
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
    restore = {row.scan_id: row.before for row in rows if "originals" in row.before}
    return commit(db, head, scans, after, "undo", now, restore=restore)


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
