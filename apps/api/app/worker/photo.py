"""Publishing a scan's full-resolution Photo layer (recipe `photo-fullres`) into its place.

The stage (tools/pipeline/fullres_photo.py) works in the phone's ARKit session frame and
has no database. The live keyframes the scene already holds are in the place frame: the
phone multiplied its alignment into every pose it streamed, and a later registration
rebased them. The scan pose is exactly the grant sent to the phone, including any
subsequent place move. Validate that transform under the lock. Fitting another translation
while searching for clock offset would be ambiguous on a constant-speed path.

Live keyframes have phone wall-clock stamps. The archive has seconds from the first
accepted ARFrame. Search for one offset, and leave unmatched frames alone. A second
delivery of the same capture does not write another copy of the layer.

Then, in one transaction and at one belief instant: the new keyframes and tiles are
upserted (`source: capture`) and the live video keyframes and tiles of this scan are
removed. Its startup views (`kf:<sensor>:start<n>`) stay: they seed relocalization and
the fused `tile:place`. History keeps the live revisions; a viewer at an earlier time
still sees them.

A scan with an automatic build keeps its live photos. It runs this pass only when most of
them never arrived (`scan_build.fill_photos`): its place's line-up and its cameras' search
read keyframes, so the missing ones are added, without tiles, and nothing is removed. When
the phone's path was put right (`truePath`, tools/pipeline/true_path.py) its live keyframes
stand on the wrong path and are replaced too: the finished model is on the corrected one.
"""

from __future__ import annotations

import base64
import io
import json
import math
import re
import struct
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID

import numpy as np
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.base import utcnow
from app.models.scene import ScenePreview, SceneScan, Sensor
from app.schemas import scene as s
from app.services import audit
from app.services.errors import ConflictError, InvalidInputError, NotFoundError
from app.services.place_transfer import rebase_tile
from app.services.relocalize import Array, apply, matrix, pose_of
from app.services.scan_build import active_scan_owner
from app.services.scene_history import publisher, visible_elements

if TYPE_CHECKING:
    # At run time imported where used: scipy is ~0.16 s of every worker start.
    from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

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


class PhotoRefusedError(RuntimeError):
    """The full-resolution layer cannot be published safely; the live one stays."""


@dataclass(frozen=True)
class Alignment:
    method: str
    offset_s: float | None = None
    pairs: int = 0
    inliers: int = 0
    median_m: float = 0.0
    median_deg: float = 0.0
    matched: frozenset[int] = frozenset()


@dataclass(frozen=True)
class Trajectory:
    t: Array
    centre: Array
    rotation: Rotation

    @classmethod
    def read(cls, rows: list[list[float]]) -> Trajectory:
        from scipy.spatial.transform import Rotation

        data = np.asarray(rows, dtype=np.float64)
        if data.ndim != 2 or data.shape[1] != 9 or len(data) < 2:
            raise PhotoRefusedError("photo.json has no usable trajectory")
        order = np.argsort(data[:, 1])
        data = data[order]
        return cls(data[:, 1], data[:, 2:5], Rotation.from_quat(data[:, 5:]))

    def at(self, times: Array) -> tuple[Array, Array, Rotation]:
        """Poses at `times` (lerp and nlerp), and which times fell inside the track."""
        from scipy.spatial.transform import Rotation

        i = np.searchsorted(self.t, times)
        inside = (times >= self.t[0]) & (times <= self.t[-1])
        i = np.clip(i, 1, len(self.t) - 1)
        t0, t1 = self.t[i - 1], self.t[i]
        inside &= (t1 - t0 <= MAX_GAP_S) | (times == t0) | (times == t1)
        w = np.clip((times - t0) / np.maximum(t1 - t0, 1e-9), 0, 1)[:, None]
        centre = (1 - w) * self.centre[i - 1] + w * self.centre[i]
        q0 = self.rotation[i - 1].as_quat()
        q1 = self.rotation[i].as_quat()
        q1 = np.where((q0 * q1).sum(1, keepdims=True) < 0, -q1, q1)
        q = (1 - w) * q0 + w * q1
        return inside, centre, Rotation.from_quat(q / np.linalg.norm(q, axis=1, keepdims=True))


def align_by_time(
    trajectory: Trajectory, started_ms: float, live: list[tuple[int, Array]], transform: Array
) -> Alignment:
    from scipy.spatial.transform import Rotation

    if len(live) < MIN_PAIRS:
        raise PhotoRefusedError("too few live video keyframes to verify the scan")
    stamps = (np.array([ms for ms, _ in live], dtype=np.float64) - started_ms) / 1000
    poses = np.array([pose for _, pose in live])
    # Bring the live cameras back into the archived session once. Both frames are
    # right-handed Y-up with the camera looking down -Z, and quaternions are xyzw.
    inverse = np.linalg.inv(transform)
    live_c = apply(inverse, poses[:, :3])
    live_r = Rotation.from_matrix(inverse[:3, :3]) * Rotation.from_quat(poses[:, 3:])

    def score(offset: float) -> Alignment:
        inside, centre, rotation = trajectory.at(stamps - offset)
        error = np.linalg.norm(live_c - centre, axis=1)
        angles = np.degrees((live_r.inv() * rotation).magnitude())
        good = inside & (error < INLIER_M) & (angles < INLIER_DEG)
        return Alignment(
            "live",
            offset,
            int(inside.sum()),
            int(good.sum()),
            float(np.median(error[inside])) if inside.any() else math.inf,
            float(np.median(angles[inside])) if inside.any() else math.inf,
            frozenset(live[i][0] for i in np.flatnonzero(good)),
        )

    def search(low: float, high: float, step: float) -> Alignment:
        return max(
            (score(float(o)) for o in np.arange(low, high, step)),
            key=lambda a: (a.inliers, -a.median_m / MEDIAN_M - a.median_deg / MEDIAN_DEG),
        )

    low = max(SEARCH_S[0], float(stamps.min() - trajectory.t[-1]) - COARSE_S)
    high = min(SEARCH_S[1], float(stamps.max()) + COARSE_S)
    if low >= high:
        raise PhotoRefusedError("no live keyframe falls inside the archived recording")
    coarse = search(low, high, COARSE_S).offset_s
    assert coarse is not None
    result = search(coarse - 2 * COARSE_S, coarse + 2 * COARSE_S, FINE_S)
    if (
        result.inliers < MIN_PAIRS
        or result.inliers < MIN_SHARE * len(live)
        or result.median_m > MEDIAN_M
        or result.median_deg > MEDIAN_DEG
    ):
        raise PhotoRefusedError(
            f"live alignment failed: {result.inliers} of {len(live)} keyframes agree "
            f"(median {result.median_m:.3f} m, {result.median_deg:.2f} deg)"
        )
    return result


def _video(patch: bytes) -> bool:
    # RoomPublisher.still sends 320-wide startup JPEGs through the same numeric ID
    # path. Only buildup's 640-wide video (including old turned frames) qualifies.
    try:
        tag, w, h = struct.unpack_from("<4sHH", patch)
        if tag != b"T2KF" or not 0 < w <= 160 or not 0 < h <= 120:
            return False
        with Image.open(io.BytesIO(patch[24 + 2 * w * h :]), formats=["JPEG"]) as image:
            return image.width == 640
    except (OSError, struct.error, Image.DecompressionBombError):
        return False


def _video_frames(
    db: Session, scene_id: UUID, sensor: str, current: list[s.ElementRead]
) -> dict[str, tuple[int, Array]]:
    candidates = {
        e.version: e
        for e in current
        if e.source != SOURCE
        and e.class_name == "keyframe"
        and _LIVE.fullmatch(e.id)
        and e.evidence_refs == [sensor]
    }
    if not candidates:
        return {}
    previews = (
        select(ScenePreview)
        .where(ScenePreview.scene_id == scene_id, ScenePreview.version.in_(candidates))
        .execution_options(yield_per=16)
    )
    result = {}
    for patch in db.scalars(previews):
        frame = candidates[patch.version]
        if _video(patch.content):
            result[frame.id] = (int(frame.id.split(":")[-1]), np.array(frame.pose))
    return result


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
        with db.begin_nested():
            return _publish(db, capture_id, directory)
    except (ConflictError, NotFoundError, InvalidInputError) as error:
        raise PhotoRefusedError(str(error)) from error


def _publish(db: Session, capture_id: UUID, directory: Path) -> dict[str, Any]:
    # Deferred: the scene routes import services that import nothing from the worker.
    from app.api.v1.scenes import append, scene

    document = load(directory)
    if not document["keyframes"] or not document["tiles"]:
        raise PhotoRefusedError("empty photo replacement")
    trajectory = Trajectory.read(document["trajectory"])
    scan = db.scalar(select(SceneScan).where(SceneScan.capture_id == capture_id))
    if scan is None or scan.sensor_id is None:
        raise PhotoRefusedError("this capture is not a live scan")
    head = scene(db, scan.scene_id, lock=True)
    db.refresh(scan, with_for_update=True)
    if (
        scan.deleted_at is not None
        or scan.scene_id != head.id
        or scan.capture_id != capture_id
        or scan.sensor_id is None
    ):
        raise PhotoRefusedError("the scan was deleted or moved while publishing")
    if scan.stopped_at is None or scan.quality not in ("fast", "auto"):
        raise PhotoRefusedError("only a stopped Fast or automatic scan takes this layer")
    fill = scan.quality == "auto"
    if audit.enabled(db) and not active_scan_owner(db, scan, capture_id):
        raise PhotoRefusedError("Scan no longer available")
    phone = db.get(Sensor, scan.sensor_id, populate_existing=True)
    if not phone or phone.scene_id != head.id or phone.kind != "phone" or phone.retired:
        raise PhotoRefusedError("phone sensor retired or unavailable")
    sensor = str(scan.sensor_id)
    now = utcnow()
    current = [
        e
        for e in visible_elements(db, head.id, now, now, include_unregistered=True)
        if e.layer == "photo" and publisher(e.id) == sensor
    ]
    frames = {f"kf:{sensor}:full{int(k['index']):05d}" for k in document["keyframes"]}
    layers = [] if fill else document["tiles"]
    tiles = {f"tile:kf:{sensor}:full{int(t['first']):05d}" for t in layers}
    previous = {e.id for e in current if e.source == SOURCE}
    if previous:
        if previous != frames | tiles or any(
            e.id in frames and e.evidence_refs != [sensor, str(scan.id)] for e in current
        ):
            raise PhotoRefusedError("the previous capture layer changed")
        return {
            "scene": str(head.id),
            "version": head.version,
            "alignment": "previous",
            "keyframes": len(frames),
            "tiles": len(tiles),
            "removed": 0,
        }

    live = _video_frames(db, head.id, sensor, current)
    timed = live
    if fill and len(live) < MIN_PAIRS:
        live = {}  # Too few to check against: the scan's pose is the grant the phone used.
    started = _started_ms(document)
    transform = matrix(list(scan.pose))
    alignment = (
        align_by_time(trajectory, started, list(live.values()), transform)
        if live
        else Alignment("scan-pose")
    )
    # A partially recorded archive can have a good trajectory but almost no
    # usable depth. Require the same minimum share of replacement views.
    if len(frames) < MIN_SHARE * len(live):
        raise PhotoRefusedError("too few depth keyframes to replace live coverage")
    if fill:
        moved = bool((document.get("truePath") or {}).get("corrected"))
        matched = set(timed) if moved else set()
    else:
        matched = {key for key, (ms, _) in live.items() if ms in alignment.matched}
    removed = [
        e
        for e in current
        if e.id in matched
        or (
            e.source != SOURCE
            and e.class_name == "spz"
            and e.id.startswith("tile:kf:")
            and e.evidence_refs
            and e.id == "tile:" + e.evidence_refs[0]
            and all(ref in matched for ref in e.evidence_refs)
        )
    ]
    identity = bool(np.allclose(transform, np.eye(4), atol=1e-9))

    def upsert(element: s.ElementCreate, blob: bytes) -> None:
        # Flush each preview before reading the next. A three-minute scan can carry
        # hundreds of megabytes of JPEGs and tiles, plus base64 overhead.
        value = s.RevisionCreate(
            op="upsert",
            element=element,
            expected_version=0,
            preview_base64=base64.b64encode(blob).decode(),
        )

        append(db, head, value, now)
        db.flush()

    for entry in document["keyframes"]:
        key = f"kf:{sensor}:full{int(entry['index']):05d}"
        device = (
            round(started + 1000 * (alignment.offset_s + float(entry["t"])))
            if alignment.offset_s is not None
            else None
        )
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
                frame_us=round(entry["t"] * 1e6),
                source=SOURCE,
            ),
            _blob(directory, entry["file"]),
        )
    for tile in layers:
        key = f"tile:kf:{sensor}:full{int(tile['first']):05d}"
        blob = _blob(directory, tile["file"])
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
    for e in removed:
        append(db, head, s.RevisionCreate(op="remove", id=e.id, expected_version=e.version), now)
    audit.record(db, head.owner_id, "scan.photos.published", scan.id)
    db.flush()
    from app.worker import photo_poses

    photo_poses.fullres(db, capture_id, sensor, document)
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
        "tiles": len(layers),
        "removed": len(removed),
    }
