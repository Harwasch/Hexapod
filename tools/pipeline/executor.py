"""Run a recipe: validate everything, then run the stages in order.

A stage marked `beside` another starts when that one is done and runs on a thread next to
the stages that follow (`_Beside`). Where its runner cannot do that it runs in its turn.

The executor knows about ordering, artifacts and runner selection. It knows nothing about
splats, poses, COLMAP or GPUs, which is why adding an implementation never touches it.

Two seams exist for the worker (A7), and neither of them lets the API into this project:

* an **observer** is told when each stage starts, finishes, is skipped or fails, so a
  caller can write a step transition *while the run is going on* rather than reading the
  RunResult at the end. It is a plain callback protocol -- no HTTP, no database, no
  knowledge of what the observer does with it;
* **skip** and **attempts** are how a run resumes. A stage whose previous `step.json` is
  still in the workdir can be skipped, and its result is read back rather than recomputed,
  so `artifacts.json` after a resumed run says the same thing as after a fresh one.
"""

from __future__ import annotations

import json
import shutil
import threading
from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

from artifacts import ArtifactManifest, ArtifactRef
from contracts import StepResult
from errors import (
    CancelRequested,
    CostCapError,
    DetachRequested,
    RemoteTimeoutError,
    ResumeError,
    StopRequested,
)
from plan import Plan, PlannedStage, check_inputs, plan_recipe
from recipe import Recipe, load_recipe
from runners import Runner, RunnerSet, StopFlag
from workdir import Workdir

__all__ = ["RunResult", "StageObserver", "execute", "execute_recipe"]


#: What a stage beside the others gets in all: its own tier, then its fallback.
BESIDE_ATTEMPTS = 2


class StageObserver(Protocol):
    """What a caller is told, as it happens.

    Every method may raise: the exception propagates out of `execute` untouched, which is
    how A7 stops a run between stages when the job has been cancelled.

    A stage beside the others is reported from its own thread, so calls may overlap.
    """

    def stage_started(self, stage: PlannedStage, attempt: int) -> None: ...

    def stage_finished(self, stage: PlannedStage, result: StepResult) -> None: ...

    def stage_skipped(self, stage: PlannedStage, result: StepResult) -> None: ...

    def stage_failed(self, stage: PlannedStage, attempt: int, error: BaseException) -> None: ...


@dataclass(frozen=True)
class RunResult:
    recipe: str
    recipe_version: int
    steps: tuple[StepResult, ...]
    artifacts: tuple[ArtifactRef, ...]

    @property
    def by_name(self) -> Mapping[str, ArtifactRef]:
        return {artifact.name: artifact for artifact in self.artifacts}

    def artifact(self, name: str) -> ArtifactRef:
        return self.by_name[name]


def execute(
    recipe: Recipe,
    workdir: Workdir,
    runners: RunnerSet,
    *,
    observer: StageObserver | None = None,
    skip: Collection[str] = (),
    attempts: Mapping[str, int] | None = None,
    drop: Collection[str] = (),
    beside_attempts: int = BESIDE_ATTEMPTS,
) -> RunResult:
    """Validate, then run every stage in order.

    Nothing is created and no stage is invoked until the whole recipe resolves: an unknown
    impl, an unproduced input or a GPU stage with no GPU runner all fail here, before the
    first stage does any work.

    `skip` names stages whose previous result in this workdir stands. `attempts` gives the
    attempt number to record for a stage that is about to run -- A2's `job_steps.attempt`,
    which counts a resumed or preempted stage rather than pretending it ran once. `drop`
    names stages beside the others that are given up on: the run goes on without them.
    `beside_attempts` is how many attempts such a stage gets, earlier processes' included.
    """
    plan = plan_recipe(recipe)
    check_inputs(recipe, workdir)
    for stage in plan.stages:
        runners.for_stage(stage)
    _check_resumable(plan, workdir, skip)
    workdir.stages_dir.mkdir(parents=True, exist_ok=True)
    _write_plan(plan, workdir)
    results: dict[str, StepResult] = {}
    beside = _Beside(workdir, runners, observer, results, beside_attempts)

    def number(stage: PlannedStage) -> int:
        return (attempts or {}).get(stage.id, 1)

    try:
        for stage in plan.stages:
            if stage.id in skip:
                results[stage.id] = StepResult.read(workdir.step_path(stage.id))
                if observer is not None:
                    observer.stage_skipped(stage, results[stage.id])
            elif stage.beside is not None:
                if stage.id not in drop and not beside.started(stage):
                    beside.run(stage, number(stage))
            else:
                results[stage.id] = _run(stage, workdir, runners, observer, number(stage))
            for extra in plan.stages:
                if extra.beside == stage.id and extra.id not in (*skip, *drop):
                    beside.start(extra, number(extra))
    except StopRequested as stop:
        beside.stop(stop)
        raise
    except BaseException:
        # The run may be tried again, and what runs beside it is still good: it is left
        # going, written down, for the next process to pick up.
        beside.stop(DetachRequested())
        raise
    # What was wanted is made. Nobody waits for an extra.
    beside.stop(CancelRequested())
    steps = tuple(results[stage.id] for stage in plan.stages if stage.id in results)
    artifacts = tuple(ref for step in steps for ref in step.artifacts)
    ArtifactManifest(entries=artifacts).write(workdir.manifest_path)
    return RunResult(
        recipe=recipe.name,
        recipe_version=recipe.version,
        steps=steps,
        artifacts=artifacts,
    )


def _run(
    stage: PlannedStage,
    workdir: Workdir,
    runners: RunnerSet,
    observer: StageObserver | None,
    attempt: int,
    runner: Runner | None = None,
) -> StepResult:
    stage = _placed(stage, attempt)
    if observer is not None:
        observer.stage_started(stage, attempt)
    try:
        result = (runner or runners.for_stage(stage)).run(stage, workdir, attempt)
    except BaseException as error:
        # A detached stage beside the others has not failed: the next process has it.
        detached = stage.beside is not None and isinstance(error, DetachRequested)
        if observer is not None and not detached:
            observer.stage_failed(stage, attempt, error)
        raise
    if observer is not None:
        observer.stage_finished(stage, result)
    return result


def _placed(stage: PlannedStage, attempt: int) -> PlannedStage:
    """`stage` on the tier this attempt goes to (`GpuRequest.fallback`)."""
    if attempt <= 1 or stage.gpu is None or stage.gpu.fallback is None:
        return stage
    gpu = replace(stage.gpu, tier=stage.gpu.fallback)
    return replace(stage, stage=replace(stage.stage, gpu=gpu))


#: How long a stage beside the others has to stop: a poll, and cancelling its call. Under
#: the worker's `terminate_grace_s`, after which this whole process is killed.
STOP_S = 12.0
#: How much longer to wait for one that is just starting a remote call: gone before the
#: call's id is written down, nobody could find that call to stop it.
SUBMIT_S = 120.0


class _Beside:
    """The stages of one run that go on beside the others, each on a thread.

    Whatever happens to one stays here: it is reported, and tried once more where the
    recipe names another tier for that, and the run neither fails nor waits."""

    def __init__(
        self,
        workdir: Workdir,
        runners: RunnerSet,
        observer: StageObserver | None,
        results: dict[str, StepResult],
        most: int = BESIDE_ATTEMPTS,
    ) -> None:
        self._most = most
        self._workdir = workdir
        self._runners = runners
        self._observer = observer
        self._results = results
        self._running: dict[str, tuple[threading.Thread, StopFlag]] = {}

    def started(self, stage: PlannedStage) -> bool:
        return stage.id in self._running

    def start(self, stage: PlannedStage, attempt: int) -> None:
        """Start it now, if its runner can run it beside another stage."""
        flag = StopFlag()
        runner = self._runners.for_stage(stage).beside(flag)
        if runner is None:
            return
        thread = threading.Thread(
            target=self.run, args=(stage, attempt, runner), name=f"beside-{stage.id}", daemon=True
        )
        self._running[stage.id] = (thread, flag)
        thread.start()

    def run(self, stage: PlannedStage, attempt: int, runner: Runner | None = None) -> None:
        """Run it to its end here. Only a stop of the whole process gets out of a stage
        that runs in its turn; on a thread of its own there is nobody to raise to."""
        while True:
            try:
                self._results[stage.id] = _run(
                    stage, self._workdir, self._runners, self._observer, attempt, runner
                )
                return
            except StopRequested:
                if runner is None:
                    raise
                return
            except (CostCapError, RemoteTimeoutError):
                return
            except Exception:
                if attempt >= self._most or stage.gpu is None or stage.gpu.fallback is None:
                    return
                attempt += 1

    def stop(self, why: StopRequested) -> None:
        """End what still runs and wait for it to have done so."""
        for thread, flag in self._running.values():
            if thread.is_alive():
                flag.set(why)
        for thread, flag in self._running.values():
            thread.join(STOP_S)
            if thread.is_alive() and flag.settled(SUBMIT_S):
                thread.join(STOP_S)


def execute_recipe(
    name_or_path: str | Path,
    workdir: Path,
    runners: RunnerSet,
    seed: Mapping[str, Path] | None = None,
    *,
    observer: StageObserver | None = None,
    skip: Collection[str] = (),
    attempts: Mapping[str, int] | None = None,
) -> RunResult:
    """Convenience for the CLI and, in A7, for the worker: load, seed the inputs, run.

    `seed` maps a recipe input name to a file or directory to copy into the workdir. A7
    fetches the capture's bytes out of object storage into exactly these paths.
    """
    recipe = load_recipe(name_or_path)
    work = Workdir.create(Path(workdir))
    for name, source in (seed or {}).items():
        _seed(work, name, Path(source))
    return execute(recipe, work, runners, observer=observer, skip=skip, attempts=attempts)


def _check_resumable(plan: Plan, workdir: Workdir, skip: Collection[str]) -> None:
    """A stage may only be skipped if its previous result is still here.

    Checked with the rest of the planning, before anything runs, so a workdir that was
    cleaned up between attempts fails loudly rather than producing a run whose
    `artifacts.json` is quietly missing half of it.
    """
    known = {stage.id for stage in plan.stages}
    for stage_id in sorted(skip):
        if stage_id not in known:
            raise ResumeError(plan.recipe.name, stage_id, "<not a stage of this recipe>")
        path = workdir.step_path(stage_id)
        if not path.exists():
            raise ResumeError(plan.recipe.name, stage_id, workdir.relative(path))


def _seed(workdir: Workdir, name: str, source: Path) -> None:
    target = workdir.input_path(name)
    if source.is_dir():
        shutil.copytree(source, target, dirs_exist_ok=True)
        return
    target.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target / source.name)


def _write_plan(plan: Plan, workdir: Workdir) -> None:
    """`recipe.json`: the recipe exactly as executed, plus where each artifact comes from.

    A run is reproducible from this file alone -- which is what the admin console's
    side-by-side comparison of two runs (A10) reads.
    """
    document = {
        "recipe": plan.recipe.to_dict(),
        "origins": dict(sorted(plan.origins.items())),
        "gpuStages": list(plan.gpu_stages),
    }
    workdir.recipe_path.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", "utf-8")
