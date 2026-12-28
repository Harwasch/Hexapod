"""The container's half, driven here.

`remote.execute` is what a Modal function calls, and the reason it takes a `Transfer`
rather than reaching for a bucket is so that this file can be the thing that proves it.
Everything below runs in this process against `LocalTransfer`: the fetch, the run, the
interval checkpoint sync, the upload, and what comes back.

The one thing it cannot prove is that Modal calls it correctly — that is
`infra/modal/app.py`, which nothing here can execute. The split exists so the untestable
part is as small as an image, a GPU and one call.
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest
from remote_stages import GATE, LEAKED, LEFT, READS, RELEASE, SLOW, TIMED

import host
import remote
from adapters import LocalTransfer
from artifacts import ArtifactDecl
from cloud import StageRequest, Transfer
from cloud_stages import BROKEN, COUNTED
from phases import parse_flat


def request_for(
    impl: str,
    *,
    produces: tuple[ArtifactDecl, ...],
    inputs: dict[str, str] | None = None,
    every_s: float = 60.0,
) -> StageRequest:
    return StageRequest(
        recipe="t",
        run_id="run-1",
        stage_id="train",
        impl=impl,
        attempt=1,
        tier="l4",
        preemptible=True,
        params={},
        inputs=inputs or {},
        produces=produces,
        checkpoint_key="runs/run-1/train/checkpoint",
        outputs_key="runs/run-1/train/transfer/out",
        checkpoint_every_s=every_s,
    )


def test_a_stage_runs_and_its_outputs_are_uploaded(tmp_path: Path) -> None:
    transfer = LocalTransfer(tmp_path / "bucket")
    outcome = remote.execute(
        request_for("t_cloud_counts", produces=(COUNTED,)),
        transfer,
        tmp_path / "sandbox",
        impl_modules=("cloud_stages",),
    )
    assert outcome.metrics["iterations"] == 4
    assert outcome.summary == "counted to 4"
    assert outcome.uploaded_bytes > 0
    # Uploaded under the outputs key, by artifact name, which is what `CloudRunner` pulls
    # back and checks against what the stage declared it produces.
    assert (tmp_path / "bucket" / "runs/run-1/train/transfer/out" / COUNTED.name).is_file()


def test_inputs_are_fetched_by_artifact_name(tmp_path: Path) -> None:
    """The container fetches its own bytes; the key is the pipeline's, the name is the
    stage's, and `run_stage` resolves `ctx.input("seed")` to `inputs/seed`."""
    transfer = LocalTransfer(tmp_path / "bucket")
    source = tmp_path / "seed.txt"
    source.write_text("from the bucket", encoding="utf-8")
    transfer.put("runs/run-1/transfer/inputs/seed", source)

    outcome = remote.execute(
        request_for(
            "t_remote_reads",
            produces=(READS,),
            inputs={"seed": "runs/run-1/transfer/inputs/seed"},
        ),
        transfer,
        tmp_path / "sandbox",
        impl_modules=("remote_stages",),
    )
    assert outcome.fetched_bytes == len("from the bucket")
    assert outcome.metrics["chars"] == len("from the bucket")


def test_a_linked_input_is_fetched_from_where_its_files_are(tmp_path: Path) -> None:
    transfer = LocalTransfer(tmp_path / "bucket")
    for key in ("captures/a/scan.hexcap", "captures/b/live/1.hexseg"):
        (tmp_path / "bucket" / key).parent.mkdir(parents=True)
        (tmp_path / "bucket" / key).write_text(key, encoding="utf-8")
    request = replace(
        request_for("t_remote_reads", produces=(READS,), inputs={"upload": "runs/none"}),
        linked={
            "upload": {
                "scan.hexcap": "captures/a/scan.hexcap",
                "live/1.hexseg": "captures/b/live/1.hexseg",
                "live/lost.hexseg": "captures/b/live/lost.hexseg",
            }
        },
    )
    assert StageRequest.from_dict(json.loads(json.dumps(request.to_dict()))) == request
    moved = remote._fetch(request, transfer, tmp_path / "box")
    upload = tmp_path / "box/inputs/upload"
    found = sorted(p.relative_to(upload).as_posix() for p in upload.rglob("*") if p.is_file())
    assert found == ["live/1.hexseg", "scan.hexcap"]
    assert moved == len("captures/a/scan.hexcap") + len("captures/b/live/1.hexseg")


@pytest.mark.parametrize("name", ["../out/model.glb", "/etc/passwd", ""])
def test_a_linked_file_stays_inside_its_input(tmp_path: Path, name: str) -> None:
    request = replace(
        request_for("t_remote_reads", produces=(READS,), inputs={"upload": "k"}),
        linked={"upload": {name: "k"}},
    )
    with pytest.raises(ValueError, match="unsafe"):
        remote._fetch(request, LocalTransfer(tmp_path / "bucket"), tmp_path / "box")


def test_a_checkpoint_left_by_an_earlier_attempt_comes_back(tmp_path: Path) -> None:
    """Resume, which is the whole reason the checkpoint key is in the request.

    `t_cloud_counts` counts from whatever `checkpoint/progress.json` says, so seeding the
    bucket with iteration 3 and asking for 4 must do one iteration's work, not four.
    """
    transfer = LocalTransfer(tmp_path / "bucket")
    earlier = tmp_path / "earlier"
    earlier.mkdir()
    (earlier / "progress.json").write_text(json.dumps({"iteration": 3}), encoding="utf-8")
    transfer.put("runs/run-1/train/checkpoint", earlier)

    sandbox = tmp_path / "sandbox"
    remote.execute(
        request_for("t_cloud_counts", produces=(COUNTED,)),
        transfer,
        sandbox,
        impl_modules=("cloud_stages",),
    )
    assert json.loads((sandbox / "checkpoint" / "progress.json").read_text())["iteration"] == 4


def test_the_checkpoint_is_synced_while_the_stage_is_still_running(tmp_path: Path) -> None:
    """The point of a syncer rather than one upload at the end.

    A container that is taken back does not get to run its upload, so a checkpoint that
    only appears when the stage finishes is worth nothing to the attempt that is killed.
    This holds the stage open and asserts the checkpoint reached the bucket before it
    returned — which is only possible if something beside the stage put it there.
    """
    transfer = LocalTransfer(tmp_path / "bucket")
    synced = tmp_path / "bucket" / "runs/run-1/train/checkpoint" / "progress.json"
    GATE.clear()

    outcome: list[remote.RemoteOutcome] = []
    runner = threading.Thread(
        target=lambda: outcome.append(
            remote.execute(
                request_for("t_remote_slow", produces=(SLOW,), every_s=0.05),
                transfer,
                tmp_path / "sandbox",
                impl_modules=("remote_stages",),
            )
        ),
        daemon=True,
    )
    runner.start()
    try:
        for _ in range(200):  # up to 10s, and normally the first or second look
            if synced.is_file():
                break
            threading.Event().wait(0.05)
        assert synced.is_file(), "the checkpoint never reached the bucket while running"
        assert json.loads(synced.read_text())["iteration"] == 7
    finally:
        GATE.set()
        runner.join(timeout=15.0)
    assert not runner.is_alive()
    assert outcome and outcome[0].summary == "slow"
    # And it says so: the syncs it made while the stage ran, what they moved and how long
    # they took, beside the final sync and `out/` -- where a call's seconds went.
    metrics = outcome[0].metrics
    assert isinstance(metrics["remoteSyncs"], int) and metrics["remoteSyncs"] >= 1
    assert metrics["remoteSyncBytes"] > 0 and metrics["remoteSyncS"] >= 0
    assert metrics["remoteFinalSyncBytes"] > 0 and metrics["remoteOutputBytes"] > 0
    assert metrics["remoteUploadS"] == pytest.approx(
        metrics["remoteFinalSyncS"] + metrics["remoteOutputS"], abs=0.02
    )
    assert metrics["remoteTotalS"] >= metrics["remoteStageS"]
    assert abs(float(metrics["remoteStartedAt"]) - time.time()) < 60.0


def test_a_failed_stage_raises_and_uploads_nothing(tmp_path: Path) -> None:
    """The exception is the contract: `poll` classifies what `get` re-raises.

    And `out/` stays where it is. A half-written artifact from a failed attempt would be
    wiped by the next attempt's `prepare_stage` anyway, after being paid for twice.
    """
    transfer = LocalTransfer(tmp_path / "bucket")
    with pytest.raises(RuntimeError, match="ran out of memory"):
        remote.execute(
            request_for("t_cloud_breaks", produces=(BROKEN,)),
            transfer,
            tmp_path / "sandbox",
            impl_modules=("cloud_stages",),
        )
    assert not (tmp_path / "bucket" / "runs/run-1/train/transfer/out").exists()


def test_a_stage_s_own_timeout_leaves_the_container_as_something_else(tmp_path: Path) -> None:
    """On the client, the builtin `TimeoutError` is Modal saying "no output yet", and
    `ModalAdapter.poll` reads it that way. A stage that let its own out would be polled
    forever, so it has to arrive as a failure that says what happened."""
    with pytest.raises(RuntimeError, match="the stage timed out") as caught:
        remote.execute(
            request_for("t_remote_times_out", produces=(TIMED,)),
            LocalTransfer(tmp_path / "bucket"),
            tmp_path / "sandbox",
            impl_modules=("remote_stages",),
        )
    assert not isinstance(caught.value, TimeoutError)
    assert isinstance(caught.value.__cause__, TimeoutError)


def test_an_empty_checkpoint_never_overwrites_a_good_one(tmp_path: Path) -> None:
    """The attempt that most needs its checkpoint is the one that would lose it.

    `t_remote_reads` writes no checkpoint at all, so the final sync has an empty
    directory in hand. Putting that would replace the earlier attempt's progress with
    nothing.
    """
    transfer = LocalTransfer(tmp_path / "bucket")
    earlier = tmp_path / "earlier"
    earlier.mkdir()
    (earlier / "keep.json").write_text(json.dumps({"iteration": 9}), encoding="utf-8")
    transfer.put("runs/run-1/train/checkpoint", earlier)
    source = tmp_path / "seed.txt"
    source.write_text("x", encoding="utf-8")
    transfer.put("runs/run-1/transfer/inputs/seed", source)

    # The stage reads its input and writes nothing into checkpoint/, but the fetch put
    # the earlier attempt's file there -- so this also pins that a resumed checkpoint is
    # re-uploaded intact rather than being treated as empty.
    remote.execute(
        request_for(
            "t_remote_reads", produces=(READS,), inputs={"seed": "runs/run-1/transfer/inputs/seed"}
        ),
        transfer,
        tmp_path / "sandbox",
        impl_modules=("remote_stages",),
    )
    kept = tmp_path / "bucket" / "runs/run-1/train/checkpoint" / "keep.json"
    assert json.loads(kept.read_text())["iteration"] == 9


def test_a_sync_that_throws_does_not_take_the_stage_down(tmp_path: Path) -> None:
    """A checkpoint is insurance. Losing the insurance must not lose the run."""

    class BrokenPut(LocalTransfer):
        def put(self, key: str, source: Path) -> int:
            if key.endswith("checkpoint"):
                raise OSError("the bucket said no")
            return super().put(key, source)

    transfer: Transfer = BrokenPut(tmp_path / "bucket")
    outcome = remote.execute(
        request_for("t_cloud_counts", produces=(COUNTED,), every_s=0.05),
        transfer,
        tmp_path / "sandbox",
        impl_modules=("cloud_stages",),
    )
    assert outcome.metrics["iterations"] == 4
    assert outcome.uploaded_bytes > 0


def test_the_outcome_survives_a_round_trip_as_json(tmp_path: Path) -> None:
    """It crosses a process boundary as a dict, so it has to be one."""
    transfer = LocalTransfer(tmp_path / "bucket")
    outcome = remote.execute(
        request_for("t_cloud_counts", produces=(COUNTED,)),
        transfer,
        tmp_path / "sandbox",
        impl_modules=("cloud_stages",),
    )
    document = json.loads(json.dumps(outcome.to_dict()))
    assert document["metrics"]["iterations"] == 4
    assert document["summary"] == "counted to 4"
    assert document["uploadedBytes"] > 0


# --- a warm container: what one call leaves for the next --------------------------------


def _alive(pid: int) -> bool:
    """Running, not merely a zombie waiting to be reaped."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return False
    return stat.rsplit(")", 1)[-1].split()[0] != "Z"


needs_proc = pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="needs /proc")


@needs_proc
def test_a_head_call_then_a_part_in_the_same_process_leave_it_as_they_found_it(
    tmp_path: Path,
) -> None:
    """Modal keeps a container warm, so a part can land where the head just ran, and the
    two calls share one Python process. Whatever the head started -- here a trainer-shaped
    process tree it never waited for -- must be gone before the part runs, or the part
    shares its CPU and GPU with it. The part then runs, and leaves nothing either."""
    transfer = LocalTransfer(tmp_path / "bucket")
    threads_before = set(threading.enumerate())
    children_before = host._children(os.getpid())

    head = remote.execute(
        request_for("t_remote_leaks", produces=(LEFT,), every_s=0.05),
        transfer,
        tmp_path / "head",
        impl_modules=("remote_stages",),
        host_every_s=0.05,
    )

    leaked = list(LEAKED["pids"])
    assert len(leaked) == 2
    assert not any(_alive(pid) for pid in leaked), "the head's processes outlived it"
    assert head.metrics["remoteReaped"] == 2
    assert head.metrics["remoteLeftoverThreads"] == 0
    assert host._children(os.getpid()) == children_before
    # The syncer and the machine's sampler were joined, not left for the next call.
    assert set(threading.enumerate()) <= threads_before

    part = remote.execute(
        request_for("t_cloud_counts", produces=(COUNTED,), every_s=0.05),
        transfer,
        tmp_path / "part",
        impl_modules=("cloud_stages",),
        host_every_s=0.05,
    )

    assert part.metrics["iterations"] == 4
    assert part.metrics["remoteReaped"] == 0 and part.metrics["remoteLeftoverThreads"] == 0
    assert host._children(os.getpid()) == children_before
    assert set(threading.enumerate()) <= threads_before


@needs_proc
def test_a_call_that_fails_still_leaves_nothing_running(tmp_path: Path) -> None:
    """The failure path is where a trainer is most likely to be abandoned."""
    children_before = host._children(os.getpid())
    with pytest.raises(RuntimeError, match="gave up"):
        remote.execute(
            request_for("t_remote_leaks_and_fails", produces=(LEFT,)),
            LocalTransfer(tmp_path / "bucket"),
            tmp_path / "sandbox",
            impl_modules=("remote_stages",),
        )
    assert not any(_alive(pid) for pid in LEAKED["pids"])
    assert host._children(os.getpid()) == children_before


def test_a_thread_a_call_leaves_running_is_named_and_counted(tmp_path: Path) -> None:
    """A thread cannot be killed from outside; it is reported, so its source gets fixed."""
    try:
        outcome = remote.execute(
            request_for("t_remote_leaks_a_thread", produces=(LEFT,)),
            LocalTransfer(tmp_path / "bucket"),
            tmp_path / "sandbox",
            impl_modules=("remote_stages",),
        )
        assert outcome.metrics["remoteLeftoverThreads"] == 1
    finally:
        RELEASE.set()


def test_the_machine_the_stage_ran_on_is_reported(tmp_path: Path) -> None:
    """`remoteHost`: what the GPU and the CPU were doing while the stage ran, sampled
    beside it -- the figures that tell a starved call from a slow GPU."""
    looks = iter(range(1_000))

    def probe() -> dict[str, float | str]:
        n = next(looks)
        return {
            "gpu": "NVIDIA L4",
            "gpuUtil": 30.0 if n % 2 else 90.0,
            "smMHz": 2040.0,
            "load": 6.0,
            "throttledS": 10.0 + n,
            "throttle": 0x4 if n == 1 else 0,
        }

    outcome = remote.execute(
        request_for("t_cloud_counts", produces=(COUNTED,)),
        LocalTransfer(tmp_path / "bucket"),
        tmp_path / "sandbox",
        impl_modules=("cloud_stages",),
        host_probe=probe,
        host_every_s=3600.0,
    )

    assert outcome.metrics["remoteGpu"] == "NVIDIA L4"
    machine = parse_flat(outcome.metrics["remoteHost"])
    # Two looks, at the start and the end, however short the stage.
    assert machine["samples"] == 2
    assert machine["gpuUtil"] == pytest.approx(60.0) and machine["gpuUtilMin"] == 30.0
    assert machine["throttledS"] == pytest.approx(1.0)
    assert machine["throttle"] == 4.0
    assert machine["cpuS"] >= 0 and "cores" in machine


def test_a_probe_that_throws_is_not_a_stage_that_fails(tmp_path: Path) -> None:
    def probe() -> dict[str, float | str]:
        raise OSError("nvidia-smi: no devices")

    outcome = remote.execute(
        request_for("t_cloud_counts", produces=(COUNTED,)),
        LocalTransfer(tmp_path / "bucket"),
        tmp_path / "sandbox",
        impl_modules=("cloud_stages",),
        host_probe=probe,
    )
    assert outcome.metrics["iterations"] == 4
    assert "remoteGpu" not in outcome.metrics
