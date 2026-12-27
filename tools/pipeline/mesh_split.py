"""The scan mesh with its photo depth on a GPU and everything else on a CPU container.

Of the 71 minutes a 315-photo scan's mesh stage takes, about 6 use the GPU
(`DensifyPointCloud` estimating depth maps). `infra/modal/app.py` deploys two functions for
it: `run_stage_mesh_split`, a CPU container that owns the stage, and
`run_stage_mesh_depth_l4`, which it calls once for the depth maps and which ends as soon as
they are in the bucket. The stage, its outputs and its progress are what they are without
the split, so nothing outside Modal sees two steps.

The depth maps go container to bucket to container and are deleted when the stage ends:
uncompressed they are gigabytes, which is why this is not two recipe stages (a stage's
outputs also come back to the worker's own disk).
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any, Protocol

import live
import remote
from artifacts import ArtifactDecl
from cloud import StageRequest, Transfer, container_billing
from modal_adapter import MESH_CPU_TIER, START_MARKER

DMAPS = "dmaps"
IMPL = "mesh_depth"
#: The longest the CPU container waits for the depth maps, the queue for a GPU included.
#: The function itself is limited to two hours (`infra/modal/app.py`).
DEPTH_WAIT_S = 3 * 3600.0


class Spawnable(Protocol):
    def spawn(self, request: dict[str, Any]) -> Any: ...


def depth_request(request: StageRequest) -> StageRequest:
    """The same inputs and parameters, for the depth maps alone, under keys of its own."""
    return replace(
        request,
        impl=IMPL,
        inputs={k: v for k, v in request.inputs.items() if k in ("frames", "poses")},
        produces=(ArtifactDecl(DMAPS, kind="dir"),),
        checkpoint_key=f"{request.checkpoint_key}-depth",
        outputs_key=f"{request.outputs_key}-depth",
    )


def run(
    document: dict[str, Any],
    transfer: Transfer,
    depth: Spawnable,
    finish: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    """The whole stage: depth maps from `depth`, then `finish` with them as an input."""
    entered = time.time()
    request = StageRequest.from_dict(document)
    asked = depth_request(request)
    # The line that says this call has started, and the step the viewer shows meanwhile.
    remote.say(f"{START_MARKER}photo depth on a GPU")
    step = {"phase": "mesh", "done": 2, "total": 5, "attempt": request.attempt}
    remote.say(live.MODEL_TAG + json.dumps(step))
    try:
        outcome, billed_s = _estimate(asked, depth)
        with_maps = {**request.inputs, DMAPS: f"{asked.outputs_key}/{DMAPS}"}
        result = finish(replace(request, inputs=with_maps).to_dict())
    finally:
        _discard(transfer, asked.outputs_key)
    result["metrics"] = {
        **result["metrics"],
        # This container has been up since before the depth maps, not since `finish`.
        "remoteEnteredAt": round(entered, 3),
        # What `ModalAdapter` prices the two containers from.
        "remoteTier": MESH_CPU_TIER,
        "depthTier": request.tier,
        "depthBilledS": round(billed_s, 3),
        "depthBytes": int(outcome.get("uploadedBytes") or 0),
    }
    return result


def _estimate(asked: StageRequest, depth: Spawnable) -> tuple[Mapping[str, Any], float]:
    submitted = time.time()
    call = depth.spawn(asked.to_dict())
    try:
        outcome: Mapping[str, Any] = call.get(timeout=DEPTH_WAIT_S)
    except BaseException as error:
        # Cancelled, out of time or failed: a GPU must not carry on for a stage that ended.
        try:
            call.cancel(terminate_containers=True)
        except Exception as refused:
            remote.say(f"mesh_split: could not cancel the depth call: {refused!r}")
        if type(error) is TimeoutError:
            # The builtin means "still running" to `ModalAdapter.poll`.
            raise RuntimeError(f"no depth maps after {DEPTH_WAIT_S:.0f} s") from error
        raise
    waited = time.time() - submitted
    figured = container_billing(outcome.get("metrics") or {}, submitted, waited)
    return outcome, waited if figured is None else figured[0]


def _discard(transfer: Transfer, key: str) -> None:
    """Never fatal: a finished stage is not failed by scratch it could not remove."""
    try:
        transfer.delete(key)
    except Exception as error:
        remote.say(f"mesh_split: could not delete {key}: {error!r}")
