"""A stage that runs beside the others (`beside:` in a recipe), with two remote calls out.

The real supervisor, recipe process, `CloudRunner` and `ModalAdapter`, on the stand-in for
Modal of `test_worker_stops`. `t-beside` has photo-mesh's shape: `extra` (the first model)
starts once `one` (the photos) is done, next to `train` and `last` (the finished one).
"""

from __future__ import annotations

import json
import os
import signal
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.models import Job
from app.models.enums import RunStatus
from app.services import jobs as job_service
from app.storage import S3Storage
from app.worker import outputs
from app.worker.pipeline_bridge import CALL_BOOK, AttemptLedger, CallBook
from app.worker.runner import JobSupervisor
from tests.test_worker import make_capture, steps_by_stage, wait_until
from tests.test_worker_stops import (
    alive,
    claimed,
    fake_modal,
    in_background,
    ledger,
    modal_config,
    recipe_process,
)

__all__ = ["fake_modal"]

Queue = Callable[..., Job]


@pytest.fixture
def queued(db: Session, sessions: sessionmaker[Session]) -> Queue:
    def queue(**params: dict[str, Any]) -> Job:
        job = Job(
            capture_id=make_capture(db).id, recipe="t-beside", recipe_version="1", params=params
        )
        db.add(job)
        db.commit()
        claimed(sessions, job)
        return job

    return queue


def calls(run: Path, state: Path) -> dict[str, str]:
    """The call of each stage that has one at work, by stage id."""
    found = {}
    for stage in ("train", "extra"):
        for record in CallBook.read(run / "stages" / stage / CALL_BOOK).calls.values():
            log = state / record.handle.id / "log.txt"
            if log.is_file() and "step 2" in log.read_text():
                found[stage] = record.handle.id
    return found


def both(run: Path, state: Path) -> dict[str, str]:
    assert wait_until(lambda: len(calls(run, state)) == 2, timeout=60), "never both at once"
    return calls(run, state)


def attempts(run: Path, stage: str) -> list[tuple[int, str, str]]:
    entries = AttemptLedger.read(run / "stages" / stage / "attempts.json").entries
    # The stand-in names no GPU, so which of l4's fallbacks it ran on says nothing.
    return [
        (entry.attempt, entry.tier if entry.tier == "cpu8" else "gpu", entry.state)
        for entry in entries
    ]


def test_it_runs_next_to_the_others(
    db: Session,
    sessions: sessionmaker[Session],
    storage: S3Storage,
    tmp_path: Path,
    fake_modal: Path,
    queued: Queue,
) -> None:
    job = queued()
    thread, result = in_background(JobSupervisor(sessions, storage, modal_config(tmp_path)), job.id)
    both(tmp_path / "runs" / str(job.id), fake_modal)
    assert wait_until(
        lambda: (
            {
                stage: step.status
                for stage, step in steps_by_stage(db, job.id).items()
                if stage in ("train", "extra")
            }
            == {"train": RunStatus.IN_PROGRESS, "extra": RunStatus.IN_PROGRESS}
        )
    )
    # Both calls are on their rows, where a worker without this workdir finds them.
    assert wait_until(
        lambda: all(
            "remoteCalls" in (steps_by_stage(db, job.id)[stage].metrics or {})
            for stage in ("train", "extra")
        )
    )
    thread.join(timeout=60)
    assert result == ["complete"]
    rows = steps_by_stage(db, job.id)
    assert {row.status for row in rows.values()} == {RunStatus.COMPLETE}
    assert [rows[stage].ordinal for stage in ("one", "train", "extra", "last")] == [0, 1, 2, 3]
    train, extra = rows["train"], rows["extra"]
    assert extra.started_at and extra.finished_at and train.started_at and train.finished_at
    assert extra.started_at < train.finished_at and extra.finished_at < train.finished_at
    assert extra.metrics["tier"] == "cpu8" and train.metrics["tier"] != "cpu8"
    db.expire_all()
    done = db.get(Job, job.id)
    assert done is not None and done.cost_usd is not None
    # The job's cost has both.
    assert float(done.cost_usd) == pytest.approx(
        extra.metrics["costUsd"] + train.metrics["costUsd"], abs=1e-3
    )


def test_nobody_waits_for_it(
    db: Session,
    sessions: sessionmaker[Session],
    storage: S3Storage,
    tmp_path: Path,
    fake_modal: Path,
    queued: Queue,
) -> None:
    job = queued(train={"iterations": 3}, extra={"iterations": 200})
    started = time.monotonic()
    assert JobSupervisor(sessions, storage, modal_config(tmp_path)).run(job.id) == "complete"
    assert time.monotonic() - started < 45
    rows = steps_by_stage(db, job.id)
    assert rows["last"].status is RunStatus.COMPLETE and rows["extra"].status is RunStatus.ERROR
    assert len(ledger(fake_modal, "cancelled.txt")) == 1
    assert attempts(tmp_path / "runs" / str(job.id), "extra") == [(1, "cpu8", "failed")]


@pytest.mark.parametrize("failing", [1, 9])
def test_its_failure_is_its_own_and_the_second_try_is_on_the_other_machine(
    db: Session,
    sessions: sessionmaker[Session],
    storage: S3Storage,
    tmp_path: Path,
    fake_modal: Path,
    queued: Queue,
    failing: int,
) -> None:
    job = queued(train={"iterations": 16}, extra={"failing_attempts": failing, "iterations": 2})
    assert JobSupervisor(sessions, storage, modal_config(tmp_path)).run(job.id) == "complete"
    rows = steps_by_stage(db, job.id)
    well = failing == 1
    assert rows["extra"].status is (RunStatus.COMPLETE if well else RunStatus.ERROR)
    assert rows["extra"].attempt == 2 and rows["train"].attempt == 1
    assert attempts(tmp_path / "runs" / str(job.id), "extra") == [
        (1, "cpu8", "failed"),
        (2, "gpu", "succeeded" if well else "failed"),
    ]
    db.expire_all()
    done = db.get(Job, job.id)
    assert done is not None and done.error is None


def test_a_deploy_leaves_both_calls_and_the_next_worker_has_both(
    db: Session,
    sessions: sessionmaker[Session],
    storage: S3Storage,
    tmp_path: Path,
    fake_modal: Path,
    queued: Queue,
) -> None:
    job = queued(train={"iterations": 16}, extra={"iterations": 14})
    stop = threading.Event()
    thread, result = in_background(
        JobSupervisor(sessions, storage, modal_config(tmp_path)), job.id, stop
    )
    ids = both(tmp_path / "runs" / str(job.id), fake_modal)
    stop.set()
    thread.join(timeout=30)
    assert result == ["lost"]
    assert ledger(fake_modal, "cancelled.txt") == []
    rows = steps_by_stage(db, job.id)
    for stage in ("train", "extra"):
        assert rows[stage].metrics["detached"] is True
        assert rows[stage].metrics["remoteCalls"][""]["id"] == ids[stage]

    claimed(sessions, job, "worker-b")
    worker = JobSupervisor(sessions, storage, modal_config(tmp_path, "worker-b"))
    assert worker.run(job.id) == "complete"
    assert sorted(ledger(fake_modal, "spawned.txt")) == sorted(ids.values()), "two calls, not four"
    rows = steps_by_stage(db, job.id)
    assert {row.status for row in rows.values()} == {RunStatus.COMPLETE}
    assert {row.attempt for row in rows.values()} == {1}


def test_a_cancel_stops_both_calls(
    db: Session,
    sessions: sessionmaker[Session],
    storage: S3Storage,
    tmp_path: Path,
    fake_modal: Path,
    queued: Queue,
) -> None:
    job = queued(train={"iterations": 60}, extra={"iterations": 60})
    thread, result = in_background(JobSupervisor(sessions, storage, modal_config(tmp_path)), job.id)
    ids = both(tmp_path / "runs" / str(job.id), fake_modal)
    job_service.cancel_job(db, job.id)
    thread.join(timeout=30)
    assert result == ["cancelled"]
    assert sorted(ledger(fake_modal, "cancelled.txt")) == sorted(ids.values())
    pids = [int((fake_modal / call / "pid").read_text()) for call in ids.values()]
    assert wait_until(lambda: not any(alive(pid) for pid in pids), timeout=5)
    rows = steps_by_stage(db, job.id)
    assert rows["train"].status is rows["extra"].status is RunStatus.CANCELLED
    assert not any("remoteCalls" in (row.metrics or {}) for row in rows.values())


def test_a_crash_leaves_both_for_the_retry(
    db: Session,
    sessions: sessionmaker[Session],
    storage: S3Storage,
    tmp_path: Path,
    fake_modal: Path,
    queued: Queue,
) -> None:
    job = queued(train={"iterations": 20}, extra={"iterations": 16})
    thread, result = in_background(JobSupervisor(sessions, storage, modal_config(tmp_path)), job.id)
    run = tmp_path / "runs" / str(job.id)
    ids = both(run, fake_modal)
    child = recipe_process()
    assert child is not None
    os.kill(child, signal.SIGKILL)
    thread.join(timeout=60)
    assert result == ["complete"]
    assert sorted(ledger(fake_modal, "spawned.txt")) == sorted(ids.values())
    # Picked up by the second attempt, and priced at the machine it runs on.
    assert attempts(run, "extra") == [(2, "cpu8", "succeeded")]


def test_a_failure_beside_it_does_not_stop_it(
    db: Session,
    sessions: sessionmaker[Session],
    storage: S3Storage,
    tmp_path: Path,
    fake_modal: Path,
    queued: Queue,
) -> None:
    """The finished model's stage fails and is tried again; the first model goes on."""
    job = queued(train={"iterations": 16, "failing_attempts": 1}, extra={"iterations": 14})
    assert JobSupervisor(sessions, storage, modal_config(tmp_path)).run(job.id) == "complete"
    run = tmp_path / "runs" / str(job.id)
    assert attempts(run, "train") == [(1, "gpu", "failed"), (2, "gpu", "succeeded")]
    assert attempts(run, "extra") == [(1, "cpu8", "succeeded")]
    assert len(ledger(fake_modal, "spawned.txt")) == 3
    assert ledger(fake_modal, "cancelled.txt") == []


def test_finished_beside_an_unfinished_stage_it_is_not_run_again(
    db: Session,
    sessions: sessionmaker[Session],
    storage: S3Storage,
    tmp_path: Path,
    fake_modal: Path,
    queued: Queue,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Its worker stopped between its end and its row: the next one finishes the row."""
    job = queued(train={"iterations": 24}, extra={"iterations": 3})
    stop = threading.Event()
    supervisor = JobSupervisor(sessions, storage, modal_config(tmp_path))
    record = supervisor._record_finished

    def stopped(db: Session, job: Job, step: Any, *rest: Any) -> None:
        if step.stage_id == "extra":
            stop.set()
        record(db, job, step, *rest)

    monkeypatch.setattr(supervisor, "_record_finished", stopped)
    assert supervisor.run(job.id, stop=stop) == "lost"
    assert steps_by_stage(db, job.id)["extra"].status is RunStatus.IN_PROGRESS
    claimed(sessions, job, "worker-b")
    worker = JobSupervisor(sessions, storage, modal_config(tmp_path, "worker-b"))
    assert worker.run(job.id) == "complete"
    assert steps_by_stage(db, job.id)["extra"].status is RunStatus.COMPLETE
    assert len(ledger(fake_modal, "spawned.txt")) == 2
    out = tmp_path / "runs" / str(job.id) / "stages" / "extra" / "out" / "extra.json"
    assert json.loads(out.read_text())["attempt"] == 1


def test_the_cost_cap_counts_both(
    db: Session,
    sessions: sessionmaker[Session],
    storage: S3Storage,
    tmp_path: Path,
    fake_modal: Path,
    queued: Queue,
) -> None:
    """Each runs for 30 s: under a cent on the L4 and half of that on the cpu8, neither at
    the cap, which the two together reach after about 25."""
    job = queued(train={"iterations": 60}, extra={"iterations": 60})
    worker = JobSupervisor(sessions, storage, modal_config(tmp_path, cost_cap_usd=0.0105))
    worker.run(job.id)
    assert ledger(fake_modal, "cancelled.txt"), "a call was stopped at the cap"


def test_a_storage_that_loses_the_first_model_does_not_end_the_run(
    db: Session,
    sessions: sessionmaker[Session],
    storage: S3Storage,
    tmp_path: Path,
    fake_modal: Path,
    queued: Queue,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job = queued(train={"iterations": 8}, extra={"iterations": 2})
    upload = outputs.upload_artifact

    def broken(store: Any, root: Path, job_id: Any, ref: Any, **options: Any) -> Any:
        if ref.stage_id == "extra":
            raise OSError("the bucket answered 500")
        return upload(store, root, job_id, ref, **options)

    monkeypatch.setattr(outputs, "upload_artifact", broken)
    assert JobSupervisor(sessions, storage, modal_config(tmp_path)).run(job.id) == "complete"
    rows = steps_by_stage(db, job.id)
    assert rows["extra"].status is RunStatus.ERROR and rows["last"].status is RunStatus.COMPLETE


def test_a_stop_while_the_first_stage_is_stored_keeps_it_and_both_calls(
    db: Session,
    sessions: sessionmaker[Session],
    storage: S3Storage,
    tmp_path: Path,
    fake_modal: Path,
    queued: Queue,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Preparing the first stage again made it unfinished, and the calls after it stale."""
    job = queued(train={"iterations": 16}, extra={"iterations": 14})
    run = tmp_path / "runs" / str(job.id)
    stop = threading.Event()
    supervisor = JobSupervisor(sessions, storage, modal_config(tmp_path))

    def interrupted(*_: Any) -> None:
        both(run, fake_modal)
        stop.set()
        raise outputs.UploadStopped("one")

    monkeypatch.setattr(supervisor, "_record_finished", interrupted)
    assert supervisor.run(job.id, stop=stop) == "lost"
    claimed(sessions, job, "worker-b")
    worker = JobSupervisor(sessions, storage, modal_config(tmp_path, "worker-b"))
    assert worker.run(job.id) == "complete"
    assert len(ledger(fake_modal, "spawned.txt")) == 2
    assert ledger(fake_modal, "cancelled.txt") == []
    assert steps_by_stage(db, job.id)["one"].attempt == 1


def test_the_call_of_one_given_up_on_is_cancelled(
    db: Session,
    sessions: sessionmaker[Session],
    storage: S3Storage,
    tmp_path: Path,
    fake_modal: Path,
    queued: Queue,
) -> None:
    """Its worker crashed in its last attempt: nobody would watch that call any more."""
    job = queued(train={"iterations": 16}, extra={"iterations": 200})
    once = modal_config(tmp_path, max_attempts=2)
    thread, result = in_background(JobSupervisor(sessions, storage, once), job.id)
    run = tmp_path / "runs" / str(job.id)
    ids = both(run, fake_modal)
    row = steps_by_stage(db, job.id)["extra"]
    row.attempt = 2
    db.commit()
    child = recipe_process()
    assert child is not None
    os.kill(child, signal.SIGKILL)
    thread.join(timeout=60)
    assert result == ["complete"]
    assert ledger(fake_modal, "cancelled.txt") == [ids["extra"]]
