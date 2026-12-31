"""The trusted runner submits data, never executable instructions for the API."""

import base64
import math
import struct
import zlib
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, FiniteFloat, StrictBool, model_validator

from app.schemas.base import CamelModel
from app.schemas.scene import Material, Name, Pose, RevisionRead, TilePart

#: The runner's two models. Only they submit `POST /agent/versions`.
Role = Literal["opus", "astra"]
#: Who wrote a stored version: a runner model, a customer's agent over MCP, or the owner's
#: edits. Who reviewed it: the other runner model, or the server's judge for MCP proposals
#: (measured, never the author's own say-so); edits are not reviewed.
Author = Literal["opus", "astra", "customer", "owner"]
Reviewer = Literal["opus", "astra", "judge"]
Key = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]


class Metrics(CamelModel):
    psnr: FiniteFloat
    lpips: FiniteFloat
    depth_mm: FiniteFloat = Field(ge=0)


class CameraSample(CamelModel):
    ref: Name
    before: Metrics
    repeat: Metrics
    score: Metrics


class MetricDecision(CamelModel):
    repeat_spread: FiniteFloat
    paired_se: FiniteFloat
    noise: FiniteFloat
    gain_threshold: FiniteFloat
    verdict: Literal["gain", "within", "regression"]


class Comparison(CamelModel):
    psnr: MetricDecision
    lpips: MetricDecision
    depth_mm: MetricDecision


def validate_photo(raw: bytes) -> None:
    """ATX1 has fixed-size grid data and exactly one bounded zlib RGB stream."""
    header = struct.Struct("<4s4H11d")
    if len(raw) < header.size:
        raise ValueError("Truncated photo")
    magic, w, h, width, height, *camera = header.unpack_from(raw)
    if (
        magic != b"ATX1"
        or not (2 <= w <= 160 and 2 <= h <= 120)
        or not (1 <= width <= 1920 and 1 <= height <= 1920 and width * height <= 2073600)
        or not all(math.isfinite(x) and abs(x) <= 1e7 for x in camera)
        or not any(camera[3:7])
        or min(camera[7:9]) < 1
    ):
        raise ValueError("Invalid photo camera")
    start = header.size + 2 * w * h
    end = start + (w - 1) * (h - 1)
    mask = raw[start:end]
    if end >= len(raw) or not any(mask) or max(mask) > 3:
        raise ValueError("Invalid face mask")
    depth = struct.unpack_from(f"<{w * h}H", raw, header.size)
    for i, flags in enumerate(mask):
        a = i + i // (w - 1)
        for bit, corner in ((1, a), (2, a + w + 1)):
            if flags & bit and not all(150 <= depth[j] <= 10000 for j in (corner, a + 1, a + w)):
                raise ValueError("Invalid face depth")
    size = width * height * 3
    stream = zlib.decompressobj()
    try:
        rgb = stream.decompress(raw[end:], size + 1)
    except zlib.error as exc:
        raise ValueError("Invalid texture") from exc
    if len(rgb) != size or not stream.eof or stream.unused_data:
        raise ValueError("Invalid texture length")


class ObjectModel(CamelModel):
    mesh_format: Literal["triangles-v1", "photo-v1"] = "triangles-v1"
    mesh_base64: str | None = Field(default=None, max_length=1_400_000)

    @model_validator(mode="after")
    def check_mesh(self) -> "ObjectModel":
        if self.mesh_base64 is None:
            if self.mesh_format == "photo-v1":
                raise ValueError("Missing photo")
            return self
        raw = base64.b64decode(self.mesh_base64, validate=True)
        if not raw or len(raw) > 1_000_000:
            raise ValueError("Invalid mesh size")
        if self.mesh_format == "photo-v1":
            validate_photo(raw)
        elif len(raw) % 48 or not all(
            math.isfinite(v) for xyz in struct.iter_unpack("<3f4x", raw) for v in xyz
        ):
            raise ValueError("Invalid triangle preview")
        return self

    key: Key
    stage: Literal["shell", "big", "small", "movers"]
    name: Name
    parts: list[TilePart] = Field(min_length=1, max_length=100)
    bounds: list[FiniteFloat] = Field(min_length=6, max_length=6)
    # Hints the agent fills for the live-camera and robot threads: the object's class
    # (chair, table, door, rock; `name` stays its display name), whether it can move, what
    # it is made of, and for a door where it hinges. Unknown is null.
    class_name: Name | None = Field(default=None, alias="class")
    movable: StrictBool | None = None
    material: Material | None = None
    hinge: Literal["left", "right", "top"] | None = None
    # Owner edits, carried from version to version by key; a proposal cannot set them.
    offset: Pose | None = None
    hidden: bool = False
    #: The version of the last owner edit to this object.
    edited: int | None = None
    #: Hints the owner set (`class`, `movable`): later proposals keep the owner's values.
    pinned: list[Literal["class", "movable"]] = Field(default_factory=list, max_length=2)


class Nudge(CamelModel):
    """A request for another modeling pass. The Simulator's Run button sends only its source."""

    text: str | None = Field(default=None, min_length=1, max_length=500)
    source: Literal["owner", "simulator"] = "owner"

    @model_validator(mode="after")
    def need_text(self) -> "Nudge":
        if self.text is None:
            if self.source != "simulator":
                raise ValueError("Missing text")
            self.text = "Simulator run"
        return self


class Task(Nudge):
    text: str = Field(min_length=1, max_length=500)
    region: Name | None = None
    id: UUID
    due: AwareDatetime


class Claim(CamelModel):
    region: Name
    fingerprint: Key
    scan: UUID | None
    task: UUID | None = None


class Lease(Claim):
    id: UUID
    expires: AwareDatetime


class Step(CamelModel):
    lease: UUID
    action: Literal[
        "building", "checking", "reviewing", "touches", "blocked", "rejected", "done", "reserve"
    ]
    reason: Name | None = None
    reserve_cents: int = Field(default=0, ge=0, le=500)
    schedule_seconds: int | None = Field(default=None, ge=60, le=86400)


class StepRecord(CamelModel):
    """A stored step: the runner's lease steps and every MCP tool call, oldest first."""

    seq: int
    at: AwareDatetime | None = None
    action: Literal[
        "building",
        "checking",
        "reviewing",
        "touches",
        "blocked",
        "rejected",
        "done",
        "reserve",
        "tool",
        "warning",
    ]
    tool: str | None = None
    note: str | None = None
    cost_cents: int = 0
    lease: UUID | None = None
    reason: Name | None = None
    reserve_cents: int = 0
    schedule_seconds: int | None = None


class ModelDraft(CamelModel):
    lease: UUID
    parent: int = Field(ge=0)
    author: Role
    reviewer: Role
    approved: bool
    evidence: list[Name] = Field(min_length=1, max_length=256)
    held: list[Name] = Field(min_length=1, max_length=256)
    before: Metrics
    score: Metrics
    samples: list[CameraSample] = Field(min_length=1, max_length=256)
    objects: list[ObjectModel] = Field(min_length=1, max_length=64)
    # Opaque source and notes restored only inside a new sandbox.
    source: str = Field(max_length=1_400_000)

    @model_validator(mode="after")
    def size_limit(self) -> "ModelDraft":
        if sum(len(o.mesh_base64 or "") for o in self.objects) > 4_194_304:
            raise ValueError("Oversized model")
        return self


class StoredModel(ModelDraft):
    # Pre-ratchet versions remain readable and restorable. Only new submissions
    # require samples, and only the server can attach the computed comparison.
    samples: list[CameraSample] = Field(default_factory=list, max_length=256)
    comparison: Comparison | None = None
    # MCP proposals hold no lease; edits have no reviewer.
    lease: UUID | None = None  # type: ignore[assignment]
    author: Author  # type: ignore[assignment]
    reviewer: Reviewer | None  # type: ignore[assignment]
    #: Where the judge's held-out renders for this version are stored, if anywhere.
    judge_run: UUID | None = None


class VisibleModel(StoredModel):
    """Every reference in a stored model may be hidden from the reader."""

    evidence: list[Name] = Field(max_length=256)
    held: list[Name] = Field(max_length=256)


class ObjectEdit(CamelModel):
    id: Key
    # A rigid delta [x, y, z, qx, qy, qz, qw] applied after the object's current offset.
    pose: Pose | None = None
    hidden: StrictBool | None = None
    # The owner's corrections to the agent's hints; they stick across later proposals.
    movable: StrictBool | None = None
    class_name: Name | None = Field(default=None, alias="class")

    @model_validator(mode="after")
    def some_change(self) -> "ObjectEdit":
        if (self.pose, self.hidden, self.movable, self.class_name) == (None, None, None, None):
            raise ValueError("An edit moves or hides an object")
        if self.pose is not None and math.hypot(*self.pose[3:]) < 1e-6:
            raise ValueError("Invalid rotation")
        return self


class ModelEdits(CamelModel):
    edits: list[ObjectEdit] = Field(min_length=1, max_length=64)


class ModelVersion(CamelModel):
    version: int
    region: Name
    at: AwareDatetime
    author: Author
    reviewer: Reviewer | None
    # "edited": the owner's edits, not re-measured; score and before are the parent's.
    provenance: Literal["inferred", "edited"] = "inferred"
    score: Metrics
    before: Metrics
    changed: list[str]
    removed: list[str]
    restored: int | None = None
    comparison: Comparison | None = None


class AgentSwitch(CamelModel):
    enabled: StrictBool
    #: Where the person flipped it, for the consent record.
    source: Literal["simulator", "web", "api"] = "api"


class AgentEnabled(CamelModel):
    enabled: StrictBool
    #: The latest consent record (a yes or a withdrawal); null before the first switch.
    consent_at: AwareDatetime | None = None
    consent_source: Literal["simulator", "web", "api"] | None = None


class AgentStatus(CamelModel):
    agent_enabled: bool = False
    tasks: list[Task] = []
    #: The newest 50 steps, oldest first. `stepsBefore`, when set, pages to older ones.
    steps: list[StepRecord] = []
    steps_before: int | None = None
    versions: list[ModelVersion] = []
    lease: Lease | None = None
    completed: dict[str, str] = {}
    retry_at: AwareDatetime | None = None
    reserved_cents: dict[str, int] = {}


class Publication(CamelModel):
    version: ModelVersion
    revisions: list[RevisionRead]
    #: Not refusals: e.g. two movable objects, or one and the shell, overlapping > 1 cm.
    warnings: list[str] = []


class ComparePair(CamelModel):
    """One held-out camera: its photo and the judge's render of the version, as 15-minute
    links, with that camera's measurements where the version kept them."""

    ref: str
    photo_url: str
    render_url: str
    before: Metrics | None = None
    score: Metrics | None = None


class VersionCompare(CamelModel):
    version: int
    provenance: Literal["inferred", "edited"]
    before: Metrics
    score: Metrics
    comparison: Comparison | None
    #: Empty when the judge's renders were not stored (runner versions, edits).
    pairs: list[ComparePair]
