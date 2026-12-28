"""A stage that runs beside the others: the recipe, the plan and the executor's part.

What it does with two remote calls out is tested through the worker
(`apps/api/tests/test_worker_beside.py`)."""

from __future__ import annotations

import json
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import arkit_ingest
import mesh_lods
import sfm
from cloud import (
    CALL_BOOK,
    AttemptLedger,
    CallBook,
    CallRecord,
    CloudRunner,
    Placement,
    Poll,
    RemoteHandle,
)
from conftest import make_recipe, seeded_workdir
from contracts import StepResult
from errors import (
    CancelRequested,
    PipelineError,
    RecipeError,
    RemoteTimeoutError,
    UnresolvedArtifactError,
)
from executor import RunResult, execute
from plan import PlannedStage, plan_recipe
from providers import Rate
from recipe import load_recipe
from runners import Runner, RunnerSet, StopFlag, StubRunner
from workdir import Workdir


def test_the_first_model_waits_for_nothing_but_the_photos() -> None:
    plan = plan_recipe(load_recipe("photo-mesh"))
    quick = next(stage for stage in plan.stages if stage.id == "quick")
    assert quick.beside == "normalize"
    assert set(quick.inputs) == {"frames", "frames_meta.json", "lidar.npz"}
    assert quick.gpu is not None
    assert (quick.gpu.tier, quick.gpu.fallback) == ("cpu8", "l4")
    # During the scan nothing is solved, and the cameras come from the stage before it.
    live = plan_recipe(load_recipe("live-mesh")).stages[-1]
    assert live.beside is None and "poses" in live.inputs


def stage(name: str, impl: str, **more: Any) -> dict[str, Any]:
    return {"id": name, "impl": impl, **more}


def test_it_follows_an_earlier_stage_and_nobody_reads_it() -> None:
    frames = stage("frames", "phone_frames")
    with pytest.raises(RecipeError, match="not an earlier stage"):
        make_recipe([frames, stage("q", "quick_mesh_lods", beside="later")], inputs=["upload"])
    with pytest.raises(UnresolvedArtifactError):
        plan_recipe(
            make_recipe(
                [
                    frames,
                    stage("pose", "colmap", beside="frames"),
                    stage("mesh", "textured_mesh_lods"),
                ],
                inputs=["upload"],
            )
        )


class Together(StubRunner):
    """Runs beside itself: the first model ends once `lets_go` has started, or never."""

    def __init__(self, lets_go: str = "", fails: int = 0, mesh_waits: int = 0) -> None:
        self.lets_go, self.fails, self.mesh_waits = lets_go, fails, mesh_waits
        self.go, self.tried = threading.Event(), threading.Semaphore(0)
        self.flag = StopFlag()
        self.ran: list[tuple[str, int, str]] = []

    def beside(self, stop: StopFlag) -> Runner:
        self.flag = stop
        return self

    def run(self, stage: PlannedStage, workdir: Workdir, attempt: int = 1) -> StepResult:
        assert stage.gpu is not None
        self.ran.append((stage.id, attempt, stage.gpu.tier))
        if stage.id == self.lets_go:
            self.go.set()
        if stage.id == "mesh":
            for _ in range(self.mesh_waits):
                assert self.tried.acquire(timeout=10)
        if stage.id == "quick":
            while not self.go.is_set():
                self.flag.sleep(0.01)
            if attempt <= self.fails:
                self.tried.release()
                raise PipelineError("broken")
        return super().run(stage, workdir, attempt)


class Told:
    def __init__(self) -> None:
        self.lines: list[tuple[str, str]] = []

    def stage_started(self, stage: PlannedStage, attempt: int) -> None:
        self.lines.append(("started", stage.id))

    def stage_finished(self, stage: PlannedStage, result: StepResult) -> None:
        self.lines.append(("finished", stage.id))

    def stage_skipped(self, stage: PlannedStage, result: StepResult) -> None:
        self.lines.append(("skipped", stage.id))

    def stage_failed(self, stage: PlannedStage, attempt: int, error: BaseException) -> None:
        self.lines.append((type(error).__name__, stage.id))


def run(root: Path, gpu: Together, **options: Any) -> tuple[RunResult, Told]:
    told = Told()
    runners = RunnerSet(cpu=StubRunner(), gpu=gpu)
    workdir = seeded_workdir(root)
    return execute(load_recipe("photo-mesh"), workdir, runners, observer=told, **options), told


def test_the_mesh_starts_while_it_runs(tmp_path: Path) -> None:
    # It is let go only once the mesh runs: in order, this would never end.
    done, told = run(tmp_path / "run", Together(lets_go="mesh"))
    assert told.lines.index(("started", "quick")) < told.lines.index(("finished", "pose"))
    assert "real" in done.by_name


def test_it_is_stopped_when_the_rest_is_done(tmp_path: Path) -> None:
    done, told = run(tmp_path / "run", Together())
    assert told.lines[-1] == (CancelRequested.__name__, "quick")
    assert "real" in done.by_name and "quick" not in done.by_name


def test_a_second_try_goes_to_the_other_machine_and_the_run_goes_on(tmp_path: Path) -> None:
    gpu = Together(lets_go="quick", fails=2, mesh_waits=2)
    done, _ = run(tmp_path / "run", gpu)
    assert [entry for entry in gpu.ran if entry[0] == "quick"] == [
        ("quick", 1, "cpu8"),
        ("quick", 2, "l4"),
    ]
    assert "real" in done.by_name and "quick" not in done.by_name


def test_a_dropped_one_never_runs(tmp_path: Path) -> None:
    gpu = Together()
    run(tmp_path / "run", gpu, drop=["quick"])
    assert [entry[0] for entry in gpu.ran] == ["normalize", "pose", "mesh"]


def test_a_copy_of_the_cloud_runner_shares_the_money_and_not_the_attempt() -> None:
    class Adapter:
        name, interruptible = "x", False

    runner = CloudRunner(Placement.of(Adapter()), None)  # type: ignore[arg-type]
    flag = StopFlag()
    other = runner.beside(flag)
    assert other._running_usd is runner._running_usd
    assert other._input_locks is runner._input_locks and other._made is not runner._made
    flag.set(CancelRequested())
    with pytest.raises(CancelRequested):
        other._sleep(5)


def test_without_solved_cameras_it_uses_the_phones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from test_mesh_lods import context

    row = {
        "intrinsics": [900, 0, 320, 0, 900, 240, 0, 0, 1],
        "imageWidth": 640,
        "imageHeight": 480,
        "transform": [1, 0, 0, 0.5, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
    }
    count = arkit_ingest.MIN_TRACKED_FRAMES + 1
    rows = [{**row, "index": n, "trackingState": "normal"} for n in range(count)]
    rows.append({**row, "index": count, "trackingState": "limited"})
    meta = tmp_path / "frames_meta.json"
    meta.write_text(json.dumps({"arkit": rows, "frames": [{"name": "frame_00000.jpg"}]}))
    ctx = context(tmp_path)
    inputs = {k: v for k, v in ctx.inputs.items() if k != "poses"}
    ctx = replace(
        ctx, _inputs={**inputs, "frames_meta.json": meta, "lidar.npz": tmp_path / "lidar.npz"}
    )
    seen: list[int] = []

    def build(ctx: Any, target: str) -> str:
        seen.append(sfm.read_model(ctx.input("poses")).registered)
        return target

    monkeypatch.setattr(mesh_lods, "build", build)
    mesh_lods.quick(ctx)
    assert seen == [count]


def test_no_call_is_started_after_a_stop_and_one_being_started_is_waited_for() -> None:
    flag = StopFlag()
    starting, go = threading.Event(), threading.Event()

    def submit() -> None:
        with flag.submitting():
            starting.set()
            assert go.wait(10)

    thread = threading.Thread(target=submit)
    thread.start()
    assert starting.wait(10)
    flag.set(CancelRequested())
    assert not flag.settled(0.05)
    go.set()
    assert flag.settled(10)
    thread.join()
    with pytest.raises(CancelRequested), flag.submitting():
        raise AssertionError("started")


def test_a_timeout_or_a_spent_allowance_gets_no_second_try(tmp_path: Path) -> None:
    gpu = Together(lets_go="quick", fails=2, mesh_waits=1)
    run(tmp_path / "one", gpu, beside_attempts=1)
    assert [entry[1] for entry in gpu.ran if entry[0] == "quick"] == [1]

    class Late(Together):
        def run(self, stage: PlannedStage, workdir: Workdir, attempt: int = 1) -> StepResult:
            try:
                return super().run(stage, workdir, attempt)
            except PipelineError as error:
                raise RemoteTimeoutError("r", stage.id, "i", "p", "late") from error

    late = Late(lets_go="quick", fails=2, mesh_waits=1)
    run(tmp_path / "two", late)
    assert [entry[1] for entry in late.ran if entry[0] == "quick"] == [1]


def test_the_cap_counts_a_call_once_while_it_ends(tmp_path: Path) -> None:
    """Read between a call's end and its ledger, its cost was missing or there twice."""

    class Adapter:
        name, interruptible = "x", False

        def rate(self, tier: str) -> Rate:
            return Rate(usd_per_hour=3600.0, source="test")

    adapter = Adapter()
    runner = CloudRunner(Placement.of(adapter), None, cost_cap_usd=100.0)  # type: ignore[arg-type]
    other = runner.beside(StopFlag())
    work = Workdir.create(tmp_path / "run")

    def context(stage: str) -> Any:
        work.stage_dir(stage).mkdir(parents=True)
        return SimpleNamespace(
            stage_id=stage,
            attempts_path=work.attempts_path(stage),
            attempt=1,
            recipe="r",
            log=lambda line: None,
        )

    mine, theirs = context("pose"), context("quick")
    seen: set[float] = set()
    ended = threading.Event()

    def ends() -> None:
        for n in range(200):
            other._running_usd["quick"] = 1.0
            done = Poll(state="succeeded", billed_s=1.0)
            other._record(adapter, theirs, "l4", done, AttemptLedger(), call=str(n))  # type: ignore[arg-type]
        ended.set()

    other._running_usd["quick"] = 1.0
    thread = threading.Thread(target=ends)
    thread.start()
    while not ended.is_set():
        seen.add(round(runner._spent(mine), 6))
    thread.join()
    assert 0.0 not in seen
    assert runner._spent(mine) == pytest.approx(1.0)


def test_a_call_that_would_not_be_cancelled_is_kept_and_never_picked_up(tmp_path: Path) -> None:
    class Adapter:
        name, interruptible, refuses = "x", False, True

        def cancel(self, handle: RemoteHandle) -> None:
            if self.refuses:
                raise OSError("no answer")

    adapter = Adapter()
    runner = CloudRunner(Placement.of(adapter), None)  # type: ignore[arg-type]
    work = Workdir.create(tmp_path / "run")
    path = work.stage_dir("mesh") / CALL_BOOK
    record = CallRecord(RemoteHandle(id="c1", provider="x", tier="l4"), 0.0, 1, None)
    CallBook(path).put("", record)
    assert runner.reap(work, keep=None) == []
    book = CallBook.read(path)
    assert [r.handle.id for r in book.calls.values()] == ["c1"]
    assert book.idle and "" not in book.calls
    # The stage's own call beside it is left alone; the stale one is tried again.
    own = CallRecord(RemoteHandle(id="c2", provider="x", tier="l4"), 0.0, 2, None)
    book.put("", own)
    adapter.refuses = False
    assert runner.reap(work, keep="mesh") == ["c1"]
    assert list(CallBook.read(path).calls) == [""]
