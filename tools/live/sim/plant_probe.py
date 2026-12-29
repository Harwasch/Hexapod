"""Inspect rejected SIFT poses on public plant samples. No bypass or retry."""

import json
import sys
from unittest.mock import patch

import cv2
import numpy as np

from register import adjust, automatic
from register.diagnostics import Trace, record, support
from register.retrieval import describe, shortlist
from register.solve import errors
from sim.placement import TEST_VIEWS, load


def probe(index: int, prior: bool) -> dict:
    frames, truth, samples = load(f"plant-{index}")
    selection = shortlist({i: describe(f.rgb) for i, f in enumerate(frames)}, samples[0])
    views = [v for i in selection if (v := automatic.reference(frames[i], robust_depth=True))]
    trials: list[tuple[str, np.ndarray, float]] = []

    def observe(gate: str, **values: float) -> None:
        record(gate, **values)
        # Read the exact failed iterate. The public return value is None.
        local = sys._getframe(1).f_locals
        if gate == "bundleLens" and "params" in local:
            trials.append(("clipped", local["params"][:11].copy(), 0))
        if gate == "patchCount":
            trials.append(("patchStart", local["p"].copy(), int(values["matches"])))
        if gate == "stability":
            trials.append(("stability", local.get("adjusted", local["p"]).copy(), values["deg"]))
        if gate == "bundleSpread" and not values["success"]:
            trials.append(("bundle", local["params"][:11].copy(), values["sigmaM"]))
        if gate == "spread":
            trials.append(("sparse", local["p"].copy(), int(local["mask"].sum())))

    def fixed(
        gate: str, xyz: np.ndarray, xy: np.ndarray, mask: np.ndarray, area: int, **values: float
    ) -> None:
        support(gate, xyz, xy, mask, area, **values)
        if gate == "spread":
            trials.append(("fixed", sys._getframe(1).f_locals["p"].copy(), int(mask.sum())))

    strategy = automatic.Strategy(tapo=True, chance=True, pool=True, lens_prior=prior)
    with (
        Trace(30) as trace,
        patch.object(adjust, "record", observe),
        patch.object(automatic, "record", observe),
        patch.object(automatic, "record_support", fixed),
    ):
        result = automatic.locate(
            views, samples[0], temporal=tuple(samples[1:]), check_patches=True, strategy=strategy
        )
    assert result["registration"] == "lost"
    return {
        "index": index,
        "prior": prior,
        "reason": result["reason"],
        "last": trace.steps[-2:],
        "rejected": [(gate, n, *errors(automatic.pose_of(p), truth)) for gate, p, n in trials],
    }


if __name__ == "__main__":
    cv2.setNumThreads(1)
    for i in TEST_VIEWS:
        for prior in (False, True):
            print(json.dumps(probe(i, prior)), flush=True)
