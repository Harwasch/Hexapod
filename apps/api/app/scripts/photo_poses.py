"""Give an older build the corrected positions of its photos, from the app's own storage.

    python -m app.scripts.photo_poses --job <uuid>                 # dry run
    python -m app.scripts.photo_poses --job <uuid> --apply         # writes
    python -m app.scripts.photo_poses --job <uuid> --undo --apply  # removes them again

Builds store these themselves since migration 0091. This is for scans built before. It reads
what the build kept under `runs/<job>/` and, when needed, two small files out of the scan's
archive by ranged reads. It never fetches a photo or the video. A build that already has
rows is left alone. Without its rows a build's photos use the phone's own positions.

It prints counts only: the workflow log is public.
"""

import argparse
import gzip
import json
import logging
import os
import sys
import tarfile
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any, NamedTuple
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.db import get_session_factory
from app.models import Job
from app.models.scene import PhotoPose, SceneScan
from app.scripts.repaint_models import die_first
from app.services import audit, capture_bundles
from app.services.photo_poses import source
from app.services.scan_build import FULLRES_RECIPE, MESH_RECIPE, surface_of
from app.storage import ObjectStorage, get_storage
from app.worker import photo_poses
from app.worker.outputs import artifact_key
from app.worker.pipeline_bridge import recover_photo_poses

#: The last line of a run that finished, for a caller over SSH.
DONE = "PHOTO-POSES-OK"
#: The API machine has 2 GB. LR1's largest file, images.bin, is 6 MB.
MAX_BYTES = 64 << 20


def _download(storage: ObjectStorage, key: str, root: Path) -> bool:
    found = storage.head_object(key)
    if found is None:
        return False
    if found.size > MAX_BYTES:
        raise ValueError("a saved file is too large to read here")
    storage.download_file(key, root / key)
    return True


def _member(storage: ObjectStorage, key: str, offset: int, name: str) -> bytes:
    header = storage.get_object_range(key, offset, 512)
    try:
        member = tarfile.TarInfo.frombuf(header, "ascii", "strict")
    except tarfile.HeaderError as error:
        raise ValueError(f"{name} is not where the archive's index puts it") from error
    if member.name != name or not 0 < member.size <= MAX_BYTES:
        raise ValueError(f"{name} is not where the archive's index puts it")
    data = storage.get_object_range(key, offset + 512, member.size)
    if len(data) != member.size:
        raise ValueError(f"{name} is cut short in the archive")
    return data


def _padded(size: int) -> int:
    return 512 + (size + 511) // 512 * 512


def read_archive(storage: ObjectStorage, key: str, target: Path) -> None:
    """The index and the frame log, without the gigabytes around them.

    The phone writes the index first and the members in its order. A member with a digest
    there was sent while recording, so it is not in the archive (`fill_from_segments`).
    """
    index = _member(storage, key, 0, "manifest.json")
    manifest = json.loads(index)
    offset = _padded(len(index))
    for item in manifest["files"]:
        if item["path"] == manifest["frameLog"]:
            break
        if "sha256" not in item:
            offset += _padded(item["bytes"])
    frames = _member(storage, key, offset, "frames.jsonl")
    target.mkdir(parents=True)
    (target / "manifest.json").write_bytes(index)
    (target / "frames.jsonl").write_bytes(frames)


class Target(NamedTuple):
    owner: UUID
    scene: UUID
    scan: UUID
    phone: UUID | None
    capture: UUID


def target(db: Session, job_id: UUID, *, lock: bool = False) -> Target | None:
    if not audit.enabled(db):
        return None
    job = db.get(Job, job_id, with_for_update=lock, populate_existing=True)
    if not job or job.recipe != MESH_RECIPE or job.params.get("mesh", {}).get("focus"):
        raise ValueError("Photo source unavailable")
    scan, owner = source(db, job.capture_id, lock=lock)
    return Target(owner, scan.scene_id, scan.id, scan.sensor_id, job.capture_id)


def record(db: Session, current: Target, action: str) -> None:
    db.info["audit"] = {"actor_kind": "staff"}
    audit.record(db, current.owner, action, current.scan)


def fetch(db: Session, storage: ObjectStorage, job_id: UUID, root: Path) -> Path | None:
    """Mirror what `saved` reads. Returns the archive's directory when it is needed."""
    target(db, job_id)
    job = db.get(Job, job_id)
    if job is None:
        raise ValueError("no such build")

    def get(build: UUID, stage: str, name: str) -> bool:
        return _download(storage, artifact_key(build, stage, name), root)

    first = surface_of(job).first
    stage, level = ("quick", "quick") if first else ("mesh", "real")
    if get(job_id, stage, f"{level}/{photo_poses.FILE}"):
        return None
    if not get(job_id, "normalize", "frames_meta.json"):
        return None  # `saved` says what is missing
    if not first and not get(job_id, "pose", "poses/poses.json"):
        get(job_id, "pose", "poses/images.bin")
        get(job_id, "pose", "poses/cameras.bin")
    metadata = root / artifact_key(job_id, "normalize", "frames_meta.json")
    if "photoTrack" in json.loads(metadata.read_text()):
        return None
    for key in db.scalars(
        select(Job.id).where(Job.capture_id == job.capture_id, Job.recipe == FULLRES_RECIPE)
    ):
        if get(key, "photo", "photo/photo.json"):
            return None
    archive = root / "archive"
    capture = capture_bundles.completed_capture(db, job.capture_id)
    read_archive(storage, capture.files[0].storage_key, archive)
    return archive


def saved(db: Session, job: Job, root: Path, archive: Path | None) -> dict[str, Any]:
    first = surface_of(job).first
    stage = "quick" if first else "mesh"
    run = root / "runs" / str(job.id)

    def out(step: str) -> Path:
        return root / "stages" / step / "out" if (root / "stages").is_dir() else run / step

    sidecar = out(stage) / ("quick" if first else "real") / photo_poses.FILE
    if sidecar.is_file():
        data: dict[str, Any] = json.loads(gzip.decompress(sidecar.read_bytes()))
        return data
    metadata = out("normalize") / "frames_meta.json"
    if not metadata.is_file():
        raise ValueError("missing frames_meta.json, rerun normalize from the archive")
    metrics = {step.stage_id: step.metrics for step in job.steps}
    scale = metrics.get(stage, {}).get("trueScale")
    if not scale and metrics.get("normalize", {}).get("lidarFrames") != 0:
        raise ValueError(
            f"missing {stage}.trueScale factor/centre, rerun true_scale.measure "
            "on that stage's cameras and lidar.npz" + (" with for_lidar_surface" if first else "")
        )
    photo = None
    for key in db.scalars(
        select(Job.id).where(Job.capture_id == job.capture_id, Job.recipe == "photo-fullres")
    ):
        path = root / "runs" / str(key) / "photo/photo/photo.json"
        if path.is_file():
            photo = json.loads(path.read_text())
            break
    return recover_photo_poses(
        json.loads(metadata.read_text()),
        None if first else out("pose") / "poses",
        json.loads(scale) if scale else None,
        metrics.get("pose", {}).get("refinement"),
        photo,
        archive,
    )


def backfill(
    db: Session,
    job_id: UUID,
    root: Path,
    archive: Path | None = None,
    *,
    apply: bool = False,
    expected: Target | None = None,
) -> Counter[str]:
    """How many positions of each status; none when the build already has its rows."""
    current = target(db, job_id, lock=apply)
    if expected and current != expected:
        raise ValueError("Photo source unavailable")
    job = db.get(Job, job_id, with_for_update=apply)
    if not job or job.recipe != MESH_RECIPE or job.params.get("mesh", {}).get("focus"):
        raise ValueError("expected a whole scan photo-mesh job")
    scan = db.scalar(
        select(SceneScan).where(
            SceneScan.capture_id == job.capture_id, SceneScan.deleted_at.is_(None)
        )
    )
    if not scan:
        raise ValueError("no scan for this capture")
    first = surface_of(job).first
    existing = select(PhotoPose.frame_us).where(
        PhotoPose.job_id == job_id, PhotoPose.first == first
    )
    if current:
        existing = existing.where(PhotoPose.capture_id == current.capture)
    if db.scalar(existing.limit(1)) is not None:
        return Counter()
    rows = photo_poses.cameras(db, scan, job_id, first, saved(db, job, root, archive))
    if apply:
        photo_poses.replace(db, job_id, job.capture_id, rows)
        if current:
            record(db, current, "scan.poses.corrected")
        db.commit()
    return Counter(row.status for row in rows)


def undo(db: Session, job_id: UUID, *, apply: bool = False, selected: Target | None = None) -> int:
    """Remove one build's rows. Its photos go back to the phone's own positions."""
    current = target(db, job_id, lock=apply)
    if selected and current != selected:
        raise ValueError("Photo source unavailable")
    mine = PhotoPose.job_id == job_id
    if current:
        mine = mine & (PhotoPose.capture_id == current.capture)
    found = db.scalar(select(func.count()).select_from(PhotoPose).where(mine)) or 0
    if apply:
        db.execute(delete(PhotoPose).where(mine))
        if current and found:
            record(db, current, "scan.poses.removed")
        db.commit()
    return found


def recover(
    db: Session,
    storage: ObjectStorage,
    job_id: UUID,
    *,
    apply: bool,
    selected: Target | None = None,
) -> Counter[str]:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        expected = target(db, job_id)
        if selected and expected != selected:
            raise ValueError("Photo source unavailable")
        archive = fetch(db, storage, job_id, root)
        db.rollback()  # the archive read above locks its capture
        return backfill(db, job_id, root, archive, apply=apply, expected=expected)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.scripts.photo_poses")
    parser.add_argument("--job", action="append", type=UUID, required=True)
    parser.add_argument("--undo", action="store_true", help="remove the builds' rows instead")
    parser.add_argument("--apply", action="store_true", help="write the changes")
    args = parser.parse_args(argv)
    # It runs beside the live API: last in line for the processor, first to go for memory.
    os.nice(19)
    die_first()
    logging.disable()
    say = sys.stdout.write
    failed = False
    with get_session_factory()() as db:
        # Resolve the complete batch before the first per-job commit.
        selected: dict[UUID, Target | None] = {}
        if audit.enabled(db):
            try:
                selected = {key: target(db, key) for key in args.job}
            except Exception:
                raise SystemExit("Photo source unavailable") from None
            if len({item.owner for item in selected.values() if item}) > 1:
                raise SystemExit("Choose jobs from one organization")
            db.rollback()
        for key in args.job:
            try:
                if args.undo:
                    count = undo(db, key, apply=args.apply, selected=selected.get(key))
                    say(f"{key}: {'removed' if args.apply else 'would remove'} {count}\n")
                    continue
                found = recover(
                    db, get_storage(), key, apply=args.apply, selected=selected.get(key)
                )
            except Exception as error:
                # A database or validation error quotes the row, and so a position.
                db.rollback()
                known = type(error) is ValueError
                say(f"{key}: failed, {error if known else type(error).__name__}\n")
                failed = True
                continue
            db.rollback()
            if not found:
                say(f"{key}: has its photo positions\n")
                continue
            parts = ", ".join(f"{found[s]} {s}" for s in ("solved", "estimated", "rejected"))
            say(f"{key}: {'wrote' if args.apply else 'would write'} {found.total()} ({parts})\n")
    if failed:
        raise SystemExit(1)
    say(DONE + "\n")


if __name__ == "__main__":
    main()
