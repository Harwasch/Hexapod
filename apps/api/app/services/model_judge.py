"""The judge seam for proposals the API takes itself (MCP `propose_model`).

The judge renders a model from the held-out cameras and measures it against their
photos (`tools/live/agent/judge.py` `evaluate`, run on Modal). The API never decides by
itself whether a proposal is better: it hands the judge frame references, the parent
model (with the owner's edits) and the candidate, then puts the judge's per-camera
measurements through the same ratchet as the runner (`model_ratchet.assess`).

The judge is `judge_place` in the runner's Modal app (`tools/live/agent/modal_app.py`,
AGENT_JUDGE_APP names the deployed app). It gets the frames' stored bytes from here, so it
needs no credentials of its own. With AGENT_JUDGE_APP unset, propose_model answers
`judge_unavailable` before it reserves anything. Tests inject a fake through `get_judge`.

What a judge returns is checked here, because some of it reaches a builder:
- `samples` exactly one per held camera, in order (the ratchet refuses anything else);
- `overlays`, the builder-visible error maps, must be coarse greyscale PNGs (at most
  64 x 48): a heat map of where the model is wrong, not a picture of a held view;
- `renders`, the held photo and candidate render pairs, stay with the owner (the
  Simulator's compare view) and are never offered to a builder.
"""

from __future__ import annotations

import importlib
import importlib.util
import io
import logging
import math
from typing import Any, Protocol
from uuid import UUID

from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat

from app.api.deps import SettingsDep
from app.schemas.base import CamelModel

OVERLAY_MAX = (64, 48)
RENDER_MAX_BYTES = 2_000_000
#: Cold start, a queue of one and the judge's own 300 s limit.
JUDGE_SECONDS = 600

log = logging.getLogger(__name__)


class JudgeUnavailableError(RuntimeError):
    pass


class FrameRef(BaseModel):
    id: str
    version: int
    pose: list[float]
    #: The stored keyframe (T2KF), as a reader gets it.
    pixels: bytes = Field(repr=False)


class JudgeRequest(BaseModel):
    scene_id: UUID
    #: Only for a first version: the photo-mesh baseline is built from these.
    train: list[FrameRef]
    held: list[FrameRef]
    #: The parent version's objects with offsets and hidden flags; empty means the
    #: classical photo mesh is the baseline, as for the runner's first version.
    old: list[dict[str, Any]]
    new: list[dict[str, Any]]


class Region(CamelModel):
    """A part of the place where the candidate is worst, in place coordinates."""

    bounds: list[FiniteFloat] = Field(min_length=6, max_length=6)
    psnr: FiniteFloat
    lpips: FiniteFloat
    depth_mm: FiniteFloat
    #: Index into the result's overlays, if one shows this region.
    overlay: int | None = None


class Render(BaseModel):
    ref: str
    photo: bytes
    render: bytes


class JudgeResult(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    before: dict[str, float]
    score: dict[str, float]
    samples: list[dict[str, Any]]
    regions: list[Region] = Field(default_factory=list, max_length=16)
    overlays: list[bytes] = Field(default_factory=list, max_length=16)
    renders: list[Render] = Field(default_factory=list, max_length=16)


class Judge(Protocol):
    #: The upper bound one evaluation may cost, reserved against the scan's 500 cents.
    cents: int

    @property
    def available(self) -> bool: ...

    def evaluate(self, request: JudgeRequest) -> JudgeResult: ...


class UnavailableJudge:
    cents = 0

    @property
    def available(self) -> bool:
        return False

    def evaluate(self, request: JudgeRequest) -> JudgeResult:
        raise JudgeUnavailableError("The hosted judge is not connected yet")


class ModalJudge:
    def __init__(self, app: str, cents: int) -> None:
        self.app, self.cents = app, cents

    @property
    def available(self) -> bool:
        return importlib.util.find_spec("modal") is not None

    def evaluate(self, request: JudgeRequest) -> JudgeResult:
        def rows(frames: list[FrameRef]) -> list[dict[str, Any]]:
            return [f.model_dump(include={"id", "pose", "pixels"}) for f in frames]

        try:
            modal = importlib.import_module("modal")
            call = modal.Function.from_name(self.app, "judge_place").spawn(
                {
                    "train": rows(request.train),
                    "held": rows(request.held),
                    "old": request.old,
                    "new": request.new,
                }
            )
            try:
                answer = call.get(timeout=JUDGE_SECONDS)
            except TimeoutError:
                # Not left queued or billing for an answer nobody waits for.
                call.cancel(terminate_containers=True)
                raise
            return JudgeResult.model_validate(answer)
        except Exception as exc:
            # The far side's message can quote a held frame's id, so it goes to the log only.
            log.warning("model judge failed", exc_info=exc)
            raise JudgeUnavailableError("The judge did not answer; try again later") from exc


def get_judge(settings: SettingsDep) -> Judge:
    if not settings.agent_judge_app:
        return UnavailableJudge()
    return ModalJudge(settings.agent_judge_app, settings.agent_judge_cents)


def check(result: JudgeResult, held: list[str]) -> None:
    """Refuse a judge answer that could leak a held view or that the ratchet cannot use."""
    if [row.get("ref") for row in result.samples] != held:
        raise ValueError("judge samples do not match the held cameras")
    for overlay in result.overlays:
        with Image.open(io.BytesIO(overlay)) as image:
            if image.format != "PNG" or image.mode != "L":
                raise ValueError("an overlay must be a greyscale PNG")
            if image.width > OVERLAY_MAX[0] or image.height > OVERLAY_MAX[1]:
                raise ValueError("an overlay must be coarse")
    for region in result.regions:
        if region.overlay is not None and not 0 <= region.overlay < len(result.overlays):
            raise ValueError("region overlay out of range")
    for render in result.renders:
        if render.ref not in held:
            raise ValueError("render of an unknown camera")
        for jpeg in (render.photo, render.render):
            if jpeg[:3] != b"\xff\xd8\xff" or len(jpeg) > RENDER_MAX_BYTES:
                raise ValueError("renders must be JPEGs")
    for metrics in (result.before, result.score):
        if not all(math.isfinite(v) for v in metrics.values()):
            raise ValueError("nonfinite judge metrics")
