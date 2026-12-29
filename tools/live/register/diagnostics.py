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
        return {"frames": self.frames, "decision": decision, "steps": list(self.steps)}


def record(gate: str, **values: float) -> None:
    steps = _active.get()
    if steps is None:
        return
    # Keep the final decision even if future solvers add more trials.
    if len(steps) >= 128:
        # A pooled seed can add another full focal sweep. Evict a redundant
        # coarse failure first and keep both the rejection and the stale flag.
        discard = next(
            (
                i
                for i, step in enumerate(steps)
                if step["gate"] == "coarse" and not step["values"].get("success")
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
