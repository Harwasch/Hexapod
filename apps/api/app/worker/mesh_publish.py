"""Publishing a photo-mesh run's GLB levels into its scan's place (contracts §5).

The stage (tools/pipeline/mesh_lods.py) writes `real/real.json` and one GLB per level,
in the phone's ARKit capture frame. Each level becomes one scene element:

- id `real:<sensor>:lod<n>` for the whole-scan levels, so a newer build of the same scan
  (the automatic build, then Make it better detail or texture) upserts the same ids and
  the older versions get `supersededAt`; levels the newer build no longer has are removed;
- id `real:<sensor>:focus:<job>:lod<n>` for a focus build, a finer tile over its area that
  supersedes nothing;
- `layer: "real"`, `class: "mesh-lod"`, `lod`, `triangles`, `bounds` (place frame), `pose`
  = the scan's capture-to-place transform, and `url`, the element's own preview
  (`/api/v1/scenes/{scene}/previews/{version}`), which serves the GLB bytes.

A run that also cut its finest level into detail blocks (`blocks` in `real.json`, one file
made by tools/pipeline/block_pack.py) gets one more element, `real:<sensor>:blocks` with
`class: "mesh-blocks"`, whose preview is read in parts. The levels stay as they are, for
viewers that don't know blocks.

The publisher is the scan's sensor (`scene_history.publisher`), so deleting or hiding
the scan hides its mesh like its photos. Nothing is written when the scan was deleted,
moved or its sensor retired under the run: the run fails with the reason instead.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Job, JobStep
from app.models.base import utcnow
from app.models.scene import Sensor
from app.schemas import scene as s
from app.services import audit, blob_store, live_build
from app.services.errors import ConflictError, InvalidInputError, NotFoundError
from app.services.place_transfer import BLOCKS_CLASS, MESH_CLASS, MESH_LAYER, preview_url
from app.services.relocalize import matrix
from app.services.scan_build import KEPT_FIRST, active_scan_owner, shown_build
from app.services.scene_history import publisher, visible_elements
from app.worker import photo_poses
from app.worker.photo import _bounds

ARTIFACT = "real"
QUICK = "quick"
DOCUMENT = "real.json"
SCHEMA = "mesh-lods/1"
LAYER = MESH_LAYER
CLASS = MESH_CLASS
#: A level larger than this is refused rather than stored (the stage bounds lod 1 at
#: 1M triangles, about 40-80 MB with its JPEG pages).
MAX_BYTES = 256 * 1024 * 1024
#: A model in detail blocks is never read whole, so it may be larger.
MAX_BLOCKS_BYTES = 2 * 1024 * 1024 * 1024


class MeshRefusedError(RuntimeError):
    """The levels cannot be published safely; the place keeps what it had."""


def _magic(path: Path) -> bytes:
    with path.open("rb") as file:
        return file.read(4)


def load(directory: Path) -> dict[str, Any]:
    try:
        document: dict[str, Any] = json.loads((directory / DOCUMENT).read_text())
    except (OSError, ValueError) as error:
        raise MeshRefusedError(f"unreadable {DOCUMENT}: {error}") from error
    if document.get("schema") != SCHEMA:
        raise MeshRefusedError(f"unsupported mesh document {document.get('schema')!r}")
    if not document.get("lods"):
        raise MeshRefusedError("the run produced no mesh levels")
    return document


def publish(
    db: Session, capture_id: UUID, job_id: UUID, directory: Path, *, first: bool = False
) -> dict[str, Any]:
    """Append the levels to the scan's place. The caller commits (with the job)."""
    try:
        with db.begin_nested():
            return _publish(db, capture_id, job_id, directory, first)
    except (ConflictError, NotFoundError, InvalidInputError) as error:
        raise MeshRefusedError(str(error)) from error


def publish_quick(
    db: Session, capture_id: UUID, job_id: UUID, directory: Path
) -> dict[str, Any] | None:
    """The quick build's levels, or a round's of a scan still being recorded, unless the scan
    already shows a model better than such a round. The full build writes the same ids, so
    it replaces them. The caller commits."""
    if not json.loads((directory / DOCUMENT).read_text()).get("lods"):
        return None
    scan = live_build.scan_of(db, capture_id)
    if scan is None or scan.sensor_id is None:
        return None
    from app.api.v1.scenes import scene

    # What the place shows is only settled once nobody else can be publishing into it.
    scene(db, scan.scene_id, lock=True)
    rounds = live_build.capture_of(db, scan.id)
    now = utcnow()
    for element in visible_elements(
        db, scan.scene_id, now, now, include_unregistered=True, layer=LAYER, class_name=CLASS
    ):
        if publisher(element.id) != str(scan.sensor_id):
            continue
        made_by = db.get(Job, UUID(element.evidence_refs[2]))
        if made_by is None or rounds is None or made_by.capture_id != rounds.id:
            return None
    return publish(db, capture_id, job_id, directory, first=True)


#: The final model takes the place of the first one from this share of its LiDAR coverage up.
KEPT = 0.8


def lost_too_much(db: Session, capture_id: UUID, job_id: UUID) -> str | None:
    """Why the model this scan already shows stays: the new one of `job_id` accounts for far
    less of what the phone's LiDAR saw. None to publish it, also when either is unmeasured."""
    new = _covered(db, job_id, "mesh")
    surface = shown_build(db, capture_id)
    if surface is None or new is None:
        return None
    shown = _covered(db, surface.job_id, "quick" if surface.first else "mesh")
    if shown is not None and new < KEPT * shown:
        return f"it covers {new:.0%} of the LiDAR, the model shown {shown:.0%}"
    return None


def hold_back(db: Session, job_id: UUID, why: str) -> None:
    """Note in the build that its final model never showed: its first one stays."""
    step = db.scalar(select(JobStep).where(JobStep.job_id == job_id, JobStep.stage_id == "mesh"))
    if step is not None:
        step.metrics = {**step.metrics, KEPT_FIRST: why}


def _covered(db: Session, job_id: UUID, stage: str) -> float | None:
    metrics = db.scalar(
        select(JobStep.metrics).where(JobStep.job_id == job_id, JobStep.stage_id == stage)
    )
    value = (metrics or {}).get("lidarCovered")
    return float(value) if isinstance(value, int | float) else None


def _publish(
    db: Session, capture_id: UUID, job_id: UUID, directory: Path, first: bool
) -> dict[str, Any]:
    # Deferred: the scene routes import services that import nothing from the worker.
    from app.api.v1.scenes import append, scene

    document = load(directory)
    scan = live_build.scan_of(db, capture_id)
    if scan is None or scan.sensor_id is None:
        raise MeshRefusedError("this capture is not a live scan")
    head = scene(db, scan.scene_id, lock=True)
    db.refresh(scan, with_for_update=True)
    round_of = live_build.through(db, capture_id, job_id)
    moved = scan.capture_id != capture_id and round_of is None
    if scan.deleted_at is not None or scan.scene_id != head.id or moved:
        raise MeshRefusedError("the scan was deleted or moved while publishing")
    if audit.enabled(db) and not active_scan_owner(db, scan, capture_id):
        raise MeshRefusedError("Scan no longer available")
    job = db.get(Job, job_id) if audit.enabled(db) else None
    if job and job.capture_id != capture_id:
        raise MeshRefusedError("Build unavailable")
    phone = db.get(Sensor, scan.sensor_id, populate_existing=True)
    if not phone or phone.scene_id != head.id or phone.retired:
        raise MeshRefusedError("phone sensor retired or unavailable")
    sensor = str(scan.sensor_id)
    focus = document.get("focus")
    prefix = f"real:{sensor}:focus:{job_id.hex[:12]}:" if focus else f"real:{sensor}:"
    transform = matrix(list(scan.pose))
    pose = list(scan.pose)
    now = utcnow()
    current = {
        e.id: e
        for e in visible_elements(db, head.id, now, now, include_unregistered=True, layer=LAYER)
        if e.class_name in (CLASS, BLOCKS_CLASS) and publisher(e.id) == sensor
    }
    written: list[str] = []

    def write(
        key: str,
        kind: str,
        bounds: list[float],
        triangles: int,
        file: Path,
        lod: int | None = None,
    ) -> None:
        previous = current.get(key)
        version = head.version + 1
        element = s.ElementCreate(
            id=key,
            class_name=kind,
            layer=LAYER,
            pose=pose,
            bounds=_bounds(transform, bounds),
            provenance="inferred",
            # A round has not seen what arrived while it was made: the web keeps that.
            evidence_refs=[
                *(sensor, str(scan.id), str(job_id)),
                *([] if round_of is None else [f"through:{round_of}"]),
            ],
            source="capture",
            lod=lod,
            url=preview_url(head.id, version),
            triangles=triangles,
        )
        rev = append(
            db,
            head,
            s.RevisionCreate(
                op="upsert",
                element=element,
                expected_version=previous.version if previous else 0,
            ),
            now,
        )
        if rev.version != version:
            raise MeshRefusedError("the place version moved under the publish")
        # Too big for RevisionCreate's base64 preview; the same row a preview would be.
        blob_store.add_model_file(db, head.id, rev.version, file)
        db.flush()
        written.append(key)

    for level in document["lods"]:
        lod = int(level["lod"])
        name = str(level["file"])
        if Path(name).name != name or not name.endswith(".glb"):
            raise MeshRefusedError(f"invalid level file {name!r}")
        path = directory / name
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            raise MeshRefusedError(f"level {lod} missing or larger than {MAX_BYTES} bytes")
        if _magic(path) != b"glTF":
            raise MeshRefusedError(f"level {lod} is not a GLB")
        bounds = [float(v) for v in level["bounds"]]
        write(f"{prefix}lod{lod}", CLASS, bounds, int(level["triangles"]), path, lod)
    if (blocks := document.get("blocks")) and not focus:
        name = str(blocks["file"])
        path = directory / name
        if Path(name).name != name or not name.endswith(".blocks"):
            raise MeshRefusedError(f"invalid block file {name!r}")
        if not path.is_file() or path.stat().st_size > MAX_BLOCKS_BYTES:
            raise MeshRefusedError(f"blocks missing or larger than {MAX_BLOCKS_BYTES} bytes")
        if _magic(path) != b"TVBK":
            raise MeshRefusedError("the block file is not one")
        bounds = [float(v) for v in blocks["bounds"]]
        write(f"{prefix}blocks", BLOCKS_CLASS, bounds, int(blocks["triangles"]), path)
    removed = []
    if not focus:
        # Whole-scan levels the newer build no longer has (a coarse-only rebuild).
        for key, e in current.items():
            if key not in written and ":focus:" not in key:
                append(
                    db, head, s.RevisionCreate(op="remove", id=key, expected_version=e.version), now
                )
                removed.append(key)
    audit.record(db, head.owner_id, "scan.mesh.published", scan.id)
    db.flush()
    if not focus and round_of is None:
        job = job or db.get(Job, job_id)
        if job and job.recipe == "photo-mesh":
            photo_poses.publish(db, scan, job_id, first, directory)
    return {
        "scene": str(head.id),
        "version": head.version,
        "levels": written,
        "removed": removed,
        "focus": bool(focus),
    }
