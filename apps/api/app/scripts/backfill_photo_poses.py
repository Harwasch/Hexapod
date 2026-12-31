"""Recover one build from a local mirror of runs/ or its worker directory.

uv run python -m app.scripts.backfill_photo_poses JOB ROOT [--archive UNPACKED] [--apply]
"""

import argparse
import gzip
import json
import sys
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_session_factory
from app.models import Job
from app.models.scene import PhotoPose, SceneScan
from app.services.scan_build import MESH_RECIPE, surface_of
from app.worker import photo_poses
from app.worker.pipeline_bridge import recover_photo_poses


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
    db: Session, job_id: UUID, root: Path, archive: Path | None = None, *, apply: bool = False
) -> int:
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
    if (
        db.scalar(
            select(PhotoPose.frame_us)
            .where(PhotoPose.job_id == job_id, PhotoPose.first == first)
            .limit(1)
        )
        is not None
    ):
        return 0
    rows = photo_poses.cameras(db, scan, job_id, first, saved(db, job, root, archive))
    if apply:
        photo_poses.replace(db, job_id, rows)
        db.commit()
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", type=UUID)
    parser.add_argument("root", type=Path)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    with get_session_factory()() as db:
        try:
            n = backfill(db, args.job, args.root, args.archive, apply=args.apply)
        except (OSError, ValueError, KeyError) as error:
            raise SystemExit(str(error)) from error
    sys.stdout.write(f"{'applied' if args.apply else 'dry run'}: {n} photo poses\n")


if __name__ == "__main__":
    main()
