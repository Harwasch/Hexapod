"""Progress within a build's stages: the tools' own counters, timed, and the forecast."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.models import Capture, CaptureFile, Job
from app.models.base import utcnow
from app.models.enums import CaptureKind, RunStatus, UploadStatus
from app.models.job import JobStep
from app.services import scan_progress
from app.worker import steps
from app.worker.pipeline_bridge import Workdir
from app.worker.runner import JobSupervisor, _RunState
from app.worker.tool_progress import MAX_PHASES, LogTrack, StageTrack, tool_name

GLOG = "I20261228 19:06:27.478888 10414 feature_extraction.cc:254] "


def test_tools_are_named_without_paths() -> None:
    assert tool_name("colmap feature_extractor --database_path /x/a.db") == (
        "colmap feature_extractor"
    )
    assert tool_name("/venv/bin/ffmpeg-linux-x86_64-v7.0.2 -i /x/rgb.mov") == "ffmpeg"
    assert tool_name("/usr/bin/python3 /app/arkit_refine.py --source /x") == "arkit_refine.py"
    assert tool_name("TextureMesh dense.mvs") == "TextureMesh"


def test_a_log_becomes_timed_phases(tmp_path: Path) -> None:
    log = tmp_path / "log.txt"
    log.write_text("")
    reader = LogTrack(StageTrack(100.0))
    steps = [
        (110, "$ colmap feature_extractor --x\n" + GLOG + "Processed file [1/4]\n"),
        (120, GLOG + "Processed file [3/4]\n" + GLOG + "Processed fi"),
        (130, "le [4/4]\n"),
        (135, "$ DensifyPointCloud scene.mvs\n"),
        (140, "Estimated depth-maps 1 (10.00%, 1s, ETA 9s)...\n"),
        (150, "Estimated depth-maps 10 (100%, 10s)\nFused depth-maps 5 (50.00%, 1s, ETA 1s)...\n"),
    ]
    seen = []
    for now, text in steps:
        with log.open("a") as handle:
            handle.write(text)
        reader.read(log, now)
        seen.append((reader.track.name, reader.track.fraction))
    assert seen == [
        ("colmap feature_extractor: Processed file", 0.25),
        ("colmap feature_extractor: Processed file", 0.75),
        ("colmap feature_extractor: after Processed file", None),
        ("DensifyPointCloud", None),
        ("DensifyPointCloud: Estimated depth-maps", 0.1),
        ("DensifyPointCloud: Fused depth-maps", 0.5),
    ]
    spent = reader.track.finished(160)["spent"]
    assert spent[0] == ["start", 10]
    assert spent[-1] == ["DensifyPointCloud: Fused depth-maps", 10]
    assert sum(seconds for _, seconds in spent) == 60


def test_a_repeated_counter_is_its_next_pass_and_ffmpeg_reads_its_clock() -> None:
    track = StageTrack(0.0)
    track.line("$ DensifyPointCloud a", 1)
    for now, percent in ((2, "90.00"), (3, "5.00")):
        track.line(f"Geometric-consistent estimated depth-maps 1 ({percent}%, 1s, ETA 1s)...", now)
    assert track.name.endswith("depth-maps #2") and track.fraction == 0.05
    track.line("$ /x/ffmpeg-linux -i rgb.mov", 4)
    track.line("  Duration: 00:01:00.00, start: 0.000000, bitrate: 204 kb/s", 5)
    track.line("frame=   50 fps= 12 q=2.0 size=N/A time=00:00:30.00 bitrate=N/A speed=6x", 6)
    assert (track.name, track.fraction) == ("ffmpeg", 0.5)
    for n in range(MAX_PHASES * 2):
        track.line(f"$ tool{n}", 7)
    assert len(track.spent) == MAX_PHASES


def test_a_tool_running_side_by_side_is_one_phase() -> None:
    """As a real build of 2026-12-30 logged it: two of its areas' counters in turn, 35 "passes"."""
    track = StageTrack(0.0)
    track.line("$ DensifyPointCloud dense.mvs", 1)
    track.line("Fused depth-maps 9 (100%, 48s)", 50)
    for now in range(60, 100, 2):  # the tool's own line did not arrive
        track.line("Points inserted 900 (90.00%, 9s, ETA 1s)...", now)
        track.line("Points weighted 100 (10.00%, 1s, ETA 9s)...", now)
        track.line("$ ReconstructMesh dense.mvs", now)
    assert (track.name, track.fraction) == ("ReconstructMesh", None)
    track.line("$ TextureMesh dense.mvs", 110)
    track.line("Decimated faces 5 (50.00%, 1s, ETA 1s)...", 112)
    assert (track.name, track.fraction) == ("TextureMesh: Decimated faces", 0.5)
    names = [name for name, _ in track.spent]
    assert names[-2:] == ["ReconstructMesh", "TextureMesh"] and len(names) == 6
    assert ["ReconstructMesh", 50] in track.spent


STAGES = [
    ("normalize", "phone_frames"),
    ("pose", "colmap"),
    ("quick", "quick_mesh_lods"),
    ("mesh", "textured_mesh_lods"),
]


def build(db: Session, *, size: int, status: RunStatus, created: datetime, **job: Any) -> Job:
    capture = Capture(slug=f"hex-{uuid.uuid4()}", name="Room", kind=CaptureKind.VIDEO)
    db.add(capture)
    db.flush()
    db.add(
        CaptureFile(
            capture_id=capture.id,
            filename="scan.zip",
            content_type="application/zip",
            bytes=size,
            storage_key=f"captures/{capture.id}/scan.zip",
            status=UploadStatus.COMPLETE,
        )
    )
    row = Job(
        capture_id=capture.id,
        recipe="photo-mesh",
        recipe_version="1",
        status=status,
        created_at=created,
        **job,
    )
    db.add(row)
    db.flush()
    return row


def finished_build(db: Session, now: datetime) -> Job:
    """100 photos: 100 s of frames, 100 s of cameras, 200 s to the first model, 600 more."""
    start = now - timedelta(days=1)
    job = build(
        db,
        size=1000,
        status=RunStatus.COMPLETE,
        created=start,
        finished_at=start + timedelta(seconds=1000),
    )
    at = start
    for i, ((stage, impl), seconds) in enumerate(zip(STAGES, (100, 100, 200, 600), strict=True)):
        metrics: dict[str, Any] = {"frames": 100} if stage == "normalize" else {}
        if stage == "pose":
            metrics["phases"] = {
                "spent": [["start", 20], ["colmap x: Processed file", 60], ["refine.py", 20]]
            }
        db.add(
            JobStep(
                job_id=job.id,
                stage_id=stage,
                ordinal=i,
                impl=impl,
                status=RunStatus.COMPLETE,
                started_at=at,
                finished_at=at + timedelta(seconds=seconds),
                metrics=metrics,
            )
        )
        at += timedelta(seconds=seconds)
    db.commit()
    return job


def running_build(
    db: Session, now: datetime, done: int, elapsed: float, metrics: dict[str, Any] | None = None
) -> tuple[Job, JobStep]:
    """200 photos, twice the finished one, in its stage number `done`."""
    job = build(
        db,
        size=2000,
        status=RunStatus.IN_PROGRESS,
        created=now - timedelta(hours=1),
        lease_expires_at=now + timedelta(seconds=30),
    )
    for i, (stage, impl) in enumerate(STAGES[: done + 1]):
        last = i == done
        db.add(
            JobStep(
                job_id=job.id,
                stage_id=stage,
                ordinal=i,
                impl=impl,
                status=RunStatus.IN_PROGRESS if last else RunStatus.COMPLETE,
                started_at=now - timedelta(seconds=elapsed),
                finished_at=None if last else now,
                metrics=(metrics or {}) if last else {"frames": 200} if i == 0 else {},
            )
        )
    db.commit()
    step = db.query(JobStep).filter_by(job_id=job.id, ordinal=done).one()
    return job, step


@pytest.fixture
def now(monkeypatch: pytest.MonkeyPatch) -> datetime:
    fixed = utcnow()
    monkeypatch.setattr(scan_progress, "utcnow", lambda: fixed)
    return fixed


@pytest.mark.parametrize(
    ("done", "elapsed", "stage", "fraction", "left", "step", "old"),
    [
        # Half the frames, then all the cameras: 75 + 200 s.
        (0, 75, "aligning", 0.25, 275, "aligning", 0.25),
        (1, 100, "aligning", 0.75, 100, "aligning", 0.75),
        # An older phone has one bar over both models; the first is a quarter of them.
        (2, 150, "first", 0.5, 150, "meshing", 0.125),
        (3, 450, "final", 0.5, 450, "meshing", 0.625),
    ],
)
def test_a_running_stage_is_forecast_from_past_builds(
    db: Session,
    now: datetime,
    done: int,
    elapsed: float,
    stage: str,
    fraction: float,
    left: int,
    step: str,
    old: float,
) -> None:
    finished_build(db, now)
    job, _ = running_build(db, now, done, elapsed)
    shown = scan_progress.job_progress(db, job)
    assert shown.stages == ["aligning", "first", "final"]
    assert (shown.stage, shown.pace, shown.step) == (stage, "running", step)
    assert shown.stage_fraction == pytest.approx(fraction, abs=0.002)
    assert shown.remaining_s == pytest.approx(left, abs=2)
    assert shown.fraction == pytest.approx(old, abs=0.002)


def test_the_tools_own_counter_beats_the_clock(db: Session, now: datetime) -> None:
    finished_build(db, now)
    # Planned 40 + 120 + 40 s. The counter is at half after 90 s: 90 more, then 40.
    phases = {
        "name": "colmap x: Processed file",
        "since": now.timestamp() - 90,
        "fraction": 0.5,
        "spent": [["start", 40]],
    }
    job, _ = running_build(db, now, 1, 130, {"phases": phases})
    shown = scan_progress.job_progress(db, job)
    assert shown.stage_fraction == pytest.approx(0.5 + 0.5 * 0.5, abs=0.002)
    assert shown.remaining_s == pytest.approx(130, abs=2)


def test_a_late_stage_gives_no_time_and_says_slow_then_a_lost_worker(
    db: Session, now: datetime
) -> None:
    finished_build(db, now)
    job, step = running_build(db, now, 1, 250)
    late = scan_progress.job_progress(db, job)
    assert (late.remaining_s, late.pace) == (None, "running")
    assert late.stage_fraction is not None and late.stage_fraction < 1
    step.started_at = now - timedelta(seconds=500)
    db.commit()
    assert scan_progress.job_progress(db, job).pace == "slow"
    step.started_at = now - timedelta(seconds=200)
    job.lease_expires_at = now - timedelta(seconds=100)
    db.commit()
    lost = scan_progress.job_progress(db, job)
    assert (lost.pace, lost.remaining_s) == ("restarting", None)
    # The bar stands where the worker was last seen, not where the clock is.
    assert lost.stage_fraction == pytest.approx(0.75, abs=0.002)


def test_no_comparable_build_makes_nothing_up(db: Session, now: datetime) -> None:
    job, _ = running_build(db, now, 1, 100)
    shown = scan_progress.job_progress(db, job)
    assert (shown.stage, shown.stage_fraction, shown.remaining_s) == ("aligning", None, None)


def test_another_options_builds_say_how_far_but_not_how_long(db: Session, now: datetime) -> None:
    finished_build(db, now)
    job, step = running_build(db, now, 1, 100)
    job.params = {"quick": {"enabled": False}, "mesh": {"max_texture_size": 8192}}
    db.commit()
    shown = scan_progress.job_progress(db, job)
    assert shown.stages == ["aligning", "final"] and shown.remaining_s is None
    assert shown.stage_fraction == pytest.approx(0.75, abs=0.002)
    # Nor whether it is slow.
    step.started_at = now - timedelta(seconds=2000)
    db.commit()
    assert scan_progress.job_progress(db, job).pace == "running"


def test_the_first_build_of_a_recipe_borrows_the_phone_scans_stages(
    db: Session, now: datetime
) -> None:
    finished_build(db, now)
    job, _ = running_build(db, now, 1, 100)
    job.recipe = "browser-mesh"
    db.commit()
    shown = scan_progress.job_progress(db, job)
    assert shown.stages == ["aligning", "final"]
    assert shown.stage_fraction == pytest.approx(0.75, abs=0.002)
    assert shown.remaining_s is None


def test_a_scans_own_track_does_not_make_its_build_another_kind(db: Session, now: datetime) -> None:
    past = finished_build(db, now)
    job, _ = running_build(db, now, 1, 100)
    past.recipe = job.recipe = "browser-mesh"
    past.params, job.params = ({"pose": {"track": [{"t": t}]}} for t in (1, 2))
    db.commit()
    shown = scan_progress.job_progress(db, job)
    assert shown.stage_fraction == pytest.approx(0.75, abs=0.002)
    assert shown.remaining_s == pytest.approx(100, abs=2)


def test_a_queued_build_waits(db: Session, now: datetime) -> None:
    job = build(db, size=1, status=RunStatus.NOT_STARTED, created=now)
    db.commit()
    shown = scan_progress.job_progress(db, job)
    assert (shown.stage, shown.stage_fraction, shown.pace) == ("aligning", 0.0, "waiting")


def test_the_worker_times_a_stage_and_keeps_it_when_it_ends(
    db: Session, now: datetime, tmp_path: Path
) -> None:
    _, step = running_build(db, now, 1, 100)
    log = Workdir(tmp_path).log_path("pose")
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("$ an earlier attempt\n")
    state = _RunState(log_from={"pose": log.stat().st_size})
    with log.open("a") as handle:
        handle.write("$ colmap feature_extractor\n" + GLOG + "Processed file [1/4]\n")
    JobSupervisor._report_running(db, step, tmp_path, state)
    assert step.metrics["phases"]["fraction"] == 0.25
    names = [name for name, _ in step.metrics["phases"]["spent"]]
    assert names == ["start", "colmap feature_extractor"]  # not the earlier attempt's tool
    JobSupervisor._report_phases(db, step, tmp_path, state, ended=True)
    steps.finish_step(
        db, step, metrics={"registered": 4}, log_key=None, checkpoint_key=None, artifacts=[]
    )
    assert step.metrics["registered"] == 4
    assert step.metrics["phases"]["spent"][-1][0] == "colmap feature_extractor: Processed file"


def test_the_first_model_beside_the_others(db: Session, now: datetime) -> None:
    """It starts with the photos cut, while they are aligned, and may come to nothing."""
    finished_build(db, now)
    job, pose = running_build(db, now, 1, 100)
    quick = JobStep(
        job_id=job.id,
        stage_id="quick",
        ordinal=2,
        impl="quick_mesh_lods",
        status=RunStatus.IN_PROGRESS,
        started_at=now - timedelta(seconds=100),
        metrics={},
    )
    db.add(quick)
    db.commit()

    def shown() -> str | None:
        return scan_progress.job_progress(db, job).stage

    assert shown() == "aligning"
    assert scan_progress.job_progress(db, job).stages == ["aligning", "first", "final"]
    pose.status = RunStatus.COMPLETE
    db.add(
        JobStep(
            job_id=job.id,
            stage_id="mesh",
            ordinal=3,
            impl="textured_mesh_lods",
            status=RunStatus.IN_PROGRESS,
            started_at=now,
            metrics={},
        )
    )
    db.commit()
    assert shown() == "first"
    quick.status = RunStatus.ERROR
    db.commit()
    assert shown() == "final"
    # The build fails for what stopped it, not for the first model.
    db.query(JobStep).filter_by(job_id=job.id, ordinal=3).one().metrics = {"modelPhase": "texture"}
    job.status = RunStatus.ERROR
    db.commit()
    assert scan_progress.job_progress(db, job).failed_step == "texturing"
