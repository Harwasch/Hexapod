"""Start a Focus area run from the scan's finished build instead of from the video.

The automatic build already picked the photos and solved the cameras, and its outputs are
in the private bucket under `runs/<its job>/`. A Focus area only changes the mesh stage, so
its run takes those outputs as its own finished stages. Nothing new is stored, and deleting
the scan already deletes them (`services/full_delete.py`).

The run starts from the video, as before, when the build is not whole (an older build has no
LiDAR file, a file is missing or changed) or when it kept too few photos of the area and
the video has more.
"""

from __future__ import annotations

import logging
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Job, JobStep
from app.models.enums import RunStatus
from app.models.scene import SceneScan
from app.storage import ObjectStorage
from app.storage.parallel import each
from app.worker.outputs import sizes_under
from app.worker.pipeline_bridge import (
    ArtifactRef,
    Plan,
    StepResult,
    Workdir,
    checksum_of,
    focus_of,
    focus_photos,
)

log = logging.getLogger(__name__)

#: A build of a long scan is thinned to the recipe's `max_frames` over the whole of it.
#: With fewer photos of the area than this, picking again from the video is worth its time.
ENOUGH_PHOTOS = 40


@dataclass(frozen=True)
class Kept:
    ref: ArtifactRef
    key: str


@dataclass(frozen=True)
class Build:
    """What a finished build kept of every stage before the mesh, in stage order."""

    job_id: uuid.UUID
    stages: dict[str, tuple[str, tuple[Kept, ...]]]
    focus: Any
    #: The photos the build may have at most: at that number, some were left out.
    max_frames: int


def find(
    db: Session, job: Job, plan: Plan, stage_params: dict[str, dict[str, Any]]
) -> Build | None:
    """The build a Focus area `job` can start from, as plain values, or None."""
    *earlier, mesh = plan.stages
    # A stage switched off for this run (the quick build) has nothing to take over.
    earlier = [
        stage for stage in earlier if stage_params.get(stage.id, {}).get("enabled") is not False
    ]
    focus = stage_params.get(mesh.id, {}).get("focus")
    if focus is None or not earlier:
        return None
    scan = db.scalar(select(SceneScan).where(SceneScan.improve_job_id == job.id))
    built = db.get(Job, scan.build_job_id) if scan is not None and scan.build_job_id else None
    if (
        built is None
        or built.capture_id != job.capture_id
        or built.recipe != job.recipe
        or built.status is not RunStatus.COMPLETE
    ):
        return None
    rows = {
        row.stage_id: row for row in db.scalars(select(JobStep).where(JobStep.job_id == built.id))
    }
    stages = {}
    for stage in earlier:
        row = rows.get(stage.id)
        if row is None or row.status is not RunStatus.COMPLETE or row.impl != stage.impl.name:
            return None
        kept = []
        by_name = {a.storage_key.rsplit("/", 1)[-1]: a for a in row.artifacts}
        for decl in stage.impl.produces:
            artifact = by_name.get(decl.name)
            if artifact is None or artifact.checksum is None or artifact.bytes is None:
                return None
            ref = ArtifactRef(
                name=decl.name,
                stage_id=stage.id,
                path=f"stages/{stage.id}/out/{decl.name}",
                kind=decl.kind,
                content_type=artifact.content_type or "application/octet-stream",
                bytes=artifact.bytes,
                checksum=artifact.checksum,
            )
            kept.append(Kept(ref, artifact.storage_key))
        stages[stage.id] = (stage.impl.name, tuple(kept))
    return Build(built.id, stages, focus, int(str(earlier[0].params.get("max_frames", 0))))


def fetch(storage: ObjectStorage, build: Build, workdir_root: Path) -> bool:
    """Put the build's outputs in the workdir as finished stages. False: start over."""
    work = Workdir.create(workdir_root)
    try:
        # The cameras and the LiDAR are small and say whether the photos are worth fetching.
        kept = [k for _, stage in build.stages.values() for k in stage]
        for item in sorted(kept, key=lambda k: k.ref.name == "frames"):
            if item.ref.name == "frames" and not _enough(build, workdir_root):
                break
            _download(storage, item, workdir_root / item.ref.path)
        else:
            for stage_id, (impl, stage) in build.stages.items():
                StepResult(
                    stage_id=stage_id,
                    impl=impl,
                    runner="kept",
                    attempt=1,
                    duration_s=0.0,
                    artifacts=tuple(k.ref for k in stage),
                    metrics={"startedFrom": str(build.job_id)},
                    log_path=work.relative(work.log_path(stage_id)),
                    summary="kept from the finished build",
                ).write(work.step_path(stage_id))
            return True
    except Exception:
        # Every failure has the same answer, the full run, which reports its own.
        log.warning("worker: build %s cannot be started from", build.job_id, exc_info=True)
    for stage_id in build.stages:
        work.step_path(stage_id).unlink(missing_ok=True)
        shutil.rmtree(work.out_dir(stage_id), ignore_errors=True)
    return False


def _enough(build: Build, root: Path) -> bool:
    paths = {k.ref.name: root / k.ref.path for _, stage in build.stages.values() for k in stage}
    focus = focus_of(build.focus)
    if focus is None:
        return False
    with np.load(paths["lidar.npz"]) as planes:
        near, rest = focus_photos(paths["poses"], focus, dict(planes))
    thinned = len(near) + len(rest) >= 0.9 * build.max_frames
    log.info("worker: %d of the build's %d photos see the area", len(near), len(near) + len(rest))
    return bool(near) and (len(near) >= ENOUGH_PHOTOS or not thinned)


def _download(storage: ObjectStorage, item: Kept, target: Path) -> None:
    shutil.rmtree(target, ignore_errors=True)
    if item.ref.kind == "file":
        target.parent.mkdir(parents=True, exist_ok=True)
        storage.download_file(item.key, target)
    else:
        members = sorted(sizes_under(storage, f"{item.key}/"))
        for folder in {(target / member).parent for member in members} | {target}:
            folder.mkdir(parents=True, exist_ok=True)
        each(lambda member: storage.download_file(f"{item.key}/{member}", target / member), members)
    if checksum_of(target) != item.ref.checksum:
        raise ValueError(f"{item.ref.name} is not what the build recorded")
