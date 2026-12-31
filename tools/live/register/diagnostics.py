"""Numeric-only placement observations, isolated across worker threads."""

import math
from contextvars import ContextVar, Token
from types import TracebackType
from typing import Self

import cv2
import numpy as np

_active: ContextVar[list[dict] | None] = ContextVar("placement_gates", default=None)
_REASONS = {
    "Need a phone depth scan": "scan",
    "Too little texture": "texture",
    "Too few scan matches": "matches",
    "Uncertain geometry": "geometry",
    "Uncertain patch geometry": "patch",
    "Night view disagrees with daytime calibration": "night",
}


class Trace:
    def __init__(self, frames: int):
        self.frames = frames
        self.steps: list[dict] = []
        self.ordinals: list[int] = []
        self.token: Token

    def __enter__(self) -> Self:
        self.token = _active.set(self.steps)
        return self

    def __exit__(
        self, kind: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        _active.reset(self.token)

    def payload(self, result: dict) -> dict:
        decision = (
            "registered"
            if result.get("registration") == "registered"
            else _REASONS.get(result.get("reason") or "", "error")
        )
        # The solver indexes only usable views. Report scan ordinals even
        # when some retrieved photos have no valid depth or descriptors.
        steps = []
        for step in self.steps:
            values = step["values"]
            view = int(values.get("view", -1))
            if step["gate"] != "scan" and 0 <= view < len(self.ordinals):
                step = {
                    "gate": step["gate"],
                    "values": dict(values, view=float(self.ordinals[view])),
                }
            steps.append(step)
        return {"frames": self.frames, "decision": decision, "steps": steps}


def record(gate: str, **values: float) -> None:
    steps = _active.get()
    if steps is None:
        return
    # Keep the final decision even if future solvers add more trials.
    if len(steps) >= 128:
        # Preserve the shortlist, per-photo counts and strongest focal
        # trial per view even when every seed reaches refinement.
        best: dict[float, int] = {}
        discard = None
        for i, step in enumerate(steps):
            if step["gate"] != "coarse":
                continue
            v = step["values"]
            view = v.get("view", -1)
            if view in best:
                previous = best[view]
                discard = (
                    i
                    if v.get("inliers", 0) <= steps[previous]["values"].get("inliers", 0)
                    else previous
                )
                break
            best[view] = i
        if discard is None:
            discard = next(
                (
                    i
                    for i, step in enumerate(steps)
                    if step["gate"] not in ("scan", "texture", "photo", "coarse")
                ),
                1,
            )
        steps.pop(discard)
    steps.append(
        {
            "gate": gate,
            "values": {k: round(float(v), 7) for k, v in values.items() if math.isfinite(v)},
        }
    )


def support(
    gate: str, xyz: np.ndarray, xy: np.ndarray, mask: np.ndarray, area: int, **values: float
) -> None:
    if _active.get() is None:
        return
    count = int(mask.sum())
    if count >= 3:
        values["coveragePct"] = (
            100 * cv2.contourArea(cv2.convexHull(xy[mask].astype(np.float32))) / area
        )
        try:
            values["spreadM2"] = float(np.linalg.eigvalsh(np.cov(xyz[mask].T))[0])
        except np.linalg.LinAlgError:
            pass
    record(gate, matches=len(mask), inliers=count, ratio=count / len(mask), **values)
