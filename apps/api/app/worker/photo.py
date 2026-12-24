"""Publishing a scan's full-resolution Photo layer (recipe `photo-fullres`) into its place.

The stage (tools/pipeline/fullres_photo.py) works in the phone's ARKit session frame and
has no database. The live keyframes the scene already holds are in the place frame: the
phone multiplied its alignment into every pose it streamed, and a later registration
rebased them. So the transform from session to place is measured here, from the live
keyframes themselves, at publish time and under the scene lock -- a move that lands
while the stage runs cannot leave the new photos in the old frame.

Matching: a live keyframe `kf:<sensor>:<ms>` is stamped with the phone's wall clock;
the archive's frames with seconds from its first frame. The unknown offset between the
two is searched for, and at each offset the rotation `R_live R_arkit^T` must be the same
for every pair. A re-run matches the previous full-resolution keyframes by frame index.
A scan with no photos yet uses its stored pose.

Then, in one transaction and at one belief instant: the new keyframes and tiles are
upserted (`source: capture`) and the live video keyframes and tiles of this scan are
removed. Its startup views (`kf:<sensor>:start<n>`) stay: they seed relocalization and
the fused `tile:place`. History keeps the live revisions; a viewer at an earlier time
still sees them.
"""

from __future__ import annotations

import base64
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.base import utcnow
from app.models.scene import SceneScan
from app.schemas import scene as s
from app.services.errors import ConflictError, InvalidInputError, NotFoundError
from app.services.place_transfer import rebase_tile
from app.services.relocalize import Array, apply, matrix, pose_of
from app.services.scene_history import publisher, visible_elements

ARTIFACT = "photo"
DOCUMENT = "photo.json"
SCHEMA = "photo-fullres/1"
SOURCE = "capture"

#: First-principles bounds, not measurements on a real scan (none was on hand). Live
#: poses are ARKit poses times one rigid alignment, so a right match is near exact; the
#: slack is the live clock (stamped when the frame was processed) against interpolated
#: 15-30 fps poses during hand-held motion.
INLIER_M = 0.05
INLIER_DEG = 3.0
MEDIAN_M = 0.03
MEDIAN_DEG = 2.0
MIN_PAIRS = 4
MIN_SHARE = 0.6
#: Wall-clock offset of the first archived frame after the bundle's `startedAt`.
SEARCH_S = (-60.0, 600.0)
COARSE_S = 0.1
FINE_S = 0.005
#: An interpolation never bridges a tracking gap longer than this.
MAX_GAP_S = 0.25

_LIVE = re.compile(r"kf:(?P<sensor>[^:]+):(?P<ms>\d+)")
_FULL = re.compile(r"kf:(?P<sensor>[^:]+):full(?P<index>\d+)")


class PhotoRefusedError(RuntimeError):
    """The full-resolution layer cannot be published safely; the live one stays."""


@dataclass(frozen=True)
class Alignment:
    transform: Array
    method: str
    offset_s: float | None = None
    pairs: int = 0
    inliers: int = 0
    median_m: float = 0.0
    median_deg: float = 0.0


@dataclass(frozen=True)
class Trajectory:
    index: Array
    t: Array
    centre: Array
    rotation: Rotation

    @classmethod
    def read(cls, rows: list[list[float]]) -> Trajectory:
        data = np.asarray(rows, dtype=np.float64)
        if data.ndim != 2 or data.shape[1] != 9 or len(data) < 2:
            raise PhotoRefusedError("photo.json has no usable trajectory")
        order = np.argsort(data[:, 1])
        data = data[order]
        return cls(
            data[:, 0].astype(int), data[:, 1], data[:, 2:5], Rotation.from_quat(data[:, 5:])
        )

    def at(self, times: Array) -> tuple[Array, Array, Rotation]:
        """Poses at `times` (lerp and nlerp), and which times fell inside the track."""
        i = np.searchsorted(self.t, times)
        inside = (i > 0) & (i < len(self.t))
        i = np.clip(i, 1, len(self.t) - 1)
        t0, t1 = self.t[i - 1], self.t[i]
        inside &= t1 - t0 <= MAX_GAP_S
        w = np.clip((times - t0) / np.maximum(t1 - t0, 1e-9), 0, 1)[:, None]
        centre = (1 - w) * self.centre[i - 1] + w * self.centre[i]
        q0 = self.rotation[i - 1].as_quat()
        q1 = self.rotation[i].as_quat()
        q1 = np.where((q0 * q1).sum(1, keepdims=True) < 0, -q1, q1)
        q = (1 - w) * q0 + w * q1
        return inside, centre, Rotation.from_quat(q / np.linalg.norm(q, axis=1, keepdims=True))


def _fit(
    live_c: Array, live_r: Rotation, hex_c: Array, hex_r: Rotation
) -> tuple[Array, Array, Array]:
    """The rigid transform from pairs, with per-pair position (m) and angle (deg) errors."""
    each = live_r * hex_r.inv()
    rotation = each.mean()
    for _ in range(2):
        angles = np.degrees((rotation.inv() * each).magnitude())
        keep = angles < max(INLIER_DEG, float(np.median(angles)))
        if keep.any():
            rotation = each[keep].mean()
    moved = rotation.apply(hex_c)
    translation = np.median(live_c - moved, axis=0)
    error = np.linalg.norm(live_c - (moved + translation), axis=1)
    angles = np.degrees((rotation.inv() * each).magnitude())
    transform = np.eye(4)
    transform[:3, :3] = rotation.as_matrix()
    transform[:3, 3] = translation
    return transform, error, angles


def _judge(
    method: str, transform: Array, error: Array, angles: Array, offset: float | None, total: int
) -> Alignment:
    inlier = (error < INLIER_M) & (angles < INLIER_DEG)
    result = Alignment(
        transform,
        method,
        offset,
        pairs=len(error),
        inliers=int(inlier.sum()),
        median_m=float(np.median(error)) if len(error) else math.inf,
        median_deg=float(np.median(angles)) if len(angles) else math.inf,
    )
    if (
        result.inliers < min(MIN_PAIRS, total)
        or result.inliers < MIN_SHARE * total
        or result.median_m > MEDIAN_M
        or result.median_deg > MEDIAN_DEG
    ):
        raise PhotoRefusedError(
            f"{method} alignment failed: {result.inliers} of {total} keyframes agree "
            f"(median {result.median_m:.3f} m, {result.median_deg:.2f} deg)"
        )
    return result


def align_by_index(trajectory: Trajectory, previous: list[tuple[int, Array]]) -> Alignment:
    where = {int(index): n for n, index in enumerate(trajectory.index)}
    pairs = [(where[i], pose) for i, pose in previous if i in where]
    if not pairs:
        raise PhotoRefusedError("previous full-resolution keyframes match no archived frame")
    rows = np.array([n for n, _ in pairs])
    poses = np.array([pose for _, pose in pairs])
    transform, error, angles = _fit(
        poses[:, :3],
        Rotation.from_quat(poses[:, 3:]),
        trajectory.centre[rows],
        trajectory.rotation[rows],
    )
    return _judge("previous", transform, error, angles, None, len(previous))


def align_by_time(
    trajectory: Trajectory, started_ms: float, live: list[tuple[int, Array]]
) -> Alignment:
    stamps = (np.array([ms for ms, _ in live], dtype=np.float64) - started_ms) / 1000
    poses = np.array([pose for _, pose in live])
    live_c, live_r = poses[:, :3], Rotation.from_quat(poses[:, 3:])

    def score(offset: float) -> tuple[int, float, Array, Array, Array, Array]:
        inside, centre, rotation = trajectory.at(stamps - offset)
        if inside.sum() < min(MIN_PAIRS, len(live)):
            return 0, math.inf, inside, np.eye(4), np.empty(0), np.empty(0)
        transform, error, angles = _fit(
            live_c[inside], live_r[inside], centre[inside], rotation[inside]
        )
        good = (error < INLIER_M) & (angles < INLIER_DEG)
        return int(good.sum()), float(np.median(error)), inside, transform, error, angles

    def search(offsets: Array) -> float:
        ranked = [(score(float(o))[:2], float(o)) for o in offsets]
        return max(ranked, key=lambda item: (item[0][0], -item[0][1]))[1]

    coarse = search(np.arange(SEARCH_S[0], SEARCH_S[1], COARSE_S))
    offset = search(np.arange(coarse - 2 * COARSE_S, coarse + 2 * COARSE_S, FINE_S))
    _, _, inside, transform, error, angles = score(offset)
    if not inside.any():
        raise PhotoRefusedError("no live keyframe falls inside the archived recording")
    return _judge("live", transform, error, angles, offset, len(live))


def _started_ms(document: dict[str, Any]) -> float:
    started = datetime.fromisoformat(str(document["startedAt"]).replace("Z", "+00:00"))
    return started.timestamp() * 1000


def load(directory: Path) -> dict[str, Any]:
    document: dict[str, Any] = json.loads((directory / DOCUMENT).read_text())
    if document.get("schema") != SCHEMA:
        raise PhotoRefusedError(f"unsupported photo document {document.get('schema')!r}")
    return document


def _bounds(transform: Array, box: list[float]) -> list[float]:
    low, high = np.array(box[:3]), np.array(box[3:])
    corners = np.array([[(low, high)[b >> i & 1][i] for i in range(3)] for b in range(8)])
    moved = apply(transform, corners)
    return [*moved.min(0).tolist(), *moved.max(0).tolist()]


def _blob(directory: Path, name: str) -> bytes:
    if Path(name).name != name or not name:
        raise PhotoRefusedError(f"invalid member name {name!r}")
    return (directory / name).read_bytes()


def publish(db: Session, capture_id: UUID, directory: Path) -> dict[str, Any]:
    """Append the layer to the scan's place. The caller commits (with the job).

    A place deleted, a sensor retired or a photo rewritten under the publish is a
    refusal like a failed alignment: nothing is written and the live layer stays.
    """
    try:
        return _publish(db, capture_id, directory)
    except (ConflictError, NotFoundError, InvalidInputError) as error:
        raise PhotoRefusedError(str(error)) from error


def _publish(db: Session, capture_id: UUID, directory: Path) -> dict[str, Any]:
    # Deferred: the scene routes import services that import nothing from the worker.
    from app.api.v1.scenes import append, scene

    document = load(directory)
    trajectory = Trajectory.read(document["trajectory"])
    scan = db.scalar(select(SceneScan).where(SceneScan.capture_id == capture_id))
    if scan is None or scan.sensor_id is None:
        raise PhotoRefusedError("this capture is not a live scan")
    head = scene(db, scan.scene_id, lock=True)
    db.refresh(scan)
    if scan.deleted_at is not None or scan.scene_id != head.id:
        raise PhotoRefusedError("the scan was deleted or moved while publishing")
    sensor = str(scan.sensor_id)
    now = utcnow()
    current = [
        e
        for e in visible_elements(db, head.id, now, now, include_unregistered=True)
        if e.layer == "photo" and publisher(e.id) == sensor
    ]
    versions = {e.id: e.version for e in current}
    live: list[tuple[int, Array]] = []
    previous: list[tuple[int, Array]] = []
    for e in current:
        if e.class_name != "keyframe":
            continue
        if e.source == SOURCE and (full := _FULL.fullmatch(e.id)):
            previous.append((int(full["index"]), np.array(e.pose)))
        elif e.source != SOURCE and (stamp := _LIVE.fullmatch(e.id)):
            live.append((int(stamp["ms"]), np.array(e.pose)))
    started = _started_ms(document)
    if previous:
        alignment = align_by_index(trajectory, previous)
    elif live:
        alignment = align_by_time(trajectory, started, live)
    else:
        alignment = Alignment(matrix(list(scan.pose)), "scan-pose")
    transform = alignment.transform
    identity = bool(np.allclose(transform, np.eye(4), atol=1e-9))

    def upsert(element: s.ElementCreate, blob: bytes) -> s.RevisionCreate:
        return s.RevisionCreate(
            op="upsert",
            element=element,
            expected_version=versions.get(element.id, 0),
            preview_base64=base64.b64encode(blob).decode(),
        )

    values: list[s.RevisionCreate] = []
    written: set[str] = set()
    for entry in document["keyframes"]:
        key = f"kf:{sensor}:full{int(entry['index']):05d}"
        device = (
            round(started + 1000 * (alignment.offset_s + float(entry["t"])))
            if alignment.offset_s is not None
            else None
        )
        values.append(
            upsert(
                s.ElementCreate(
                    id=key,
                    class_name="keyframe",
                    layer="photo",
                    pose=pose_of(transform @ matrix(entry["pose"])),
                    bounds=_bounds(transform, entry["bounds"]),
                    provenance="observed",
                    evidence_refs=[sensor, str(scan.id)],
                    device_ms=device if device is not None and device >= 0 else None,
                    source=SOURCE,
                ),
                _blob(directory, entry["file"]),
            )
        )
        written.add(key)
    for tile in document["tiles"]:
        key = f"tile:kf:{sensor}:full{int(tile['first']):05d}"
        blob = _blob(directory, tile["file"])
        values.append(
            upsert(
                s.ElementCreate(
                    id=key,
                    class_name="spz",
                    layer="photo",
                    pose=[0, 0, 0, 0, 0, 0, 1],
                    bounds=_bounds(transform, tile["bounds"]),
                    provenance="inferred",
                    evidence_refs=[f"kf:{sensor}:full{int(i):05d}" for i in tile["frames"]],
                    source=SOURCE,
                ),
                blob if identity else rebase_tile(blob, transform),
            )
        )
        written.add(key)
    removed = [
        e.id
        for e in current
        if e.class_name in ("keyframe", "spz") and ":start" not in e.id and e.id not in written
    ]
    values += [s.RevisionCreate(op="remove", id=key) for key in removed]
    for value in values:
        append(db, head, value, now)
    db.flush()
    return {
        "scene": str(head.id),
        "version": head.version,
        "alignment": alignment.method,
        "offsetS": alignment.offset_s,
        "pairs": alignment.pairs,
        "inliers": alignment.inliers,
        "medianM": round(alignment.median_m, 4),
        "medianDeg": round(alignment.median_deg, 3),
        "keyframes": len(document["keyframes"]),
        "tiles": len(document["tiles"]),
        "removed": len(removed),
    }
