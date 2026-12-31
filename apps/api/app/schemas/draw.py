"""Owner and live service wire types for drawing one place camera."""

import math
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, FiniteFloat, StrictBool, StrictInt, model_validator
from pydantic.json_schema import SkipJsonSchema

from app.schemas.base import CamelModel

DrawModel = Literal["atlas", "worldverse"]
DrawState = Literal["queued", "collecting", "drawing", "done", "failed"]
DrawReason = Literal[
    "unplaced", "stale", "no_frame", "blurry", "hidden", "over_limit", "no_pose", "aspect_mismatch"
]
# Keep in sync with tools/live/draw/contract.py. Never relay provider messages.
DrawCode = Literal[
    "no_context",
    "no_guide",
    "no_frame",
    "unplaced",
    "invalid_bundle",
    "over_limit",
    "unavailable",
    "rejected",
    "provider_error",
    "invalid_output",
    "timeout",
    "cancelled",
    "internal",
]
Number = Annotated[FiniteFloat, Field(strict=True)]
Amount = Annotated[Number, Field(ge=0)]
EncodedImage = Annotated[
    str, Field(min_length=1, max_length=8_388_608, description="Base64 PNG or JPEG at 1280x720")
]


class DrawCamera(CamelModel):
    """OpenGL camera-to-place xyz metres, XYZW. Top-left pixel centre (.5, .5)."""

    pose: Annotated[list[Number], Field(min_length=7, max_length=7)]
    width: Literal[1280]
    height: Literal[720]
    fx: Annotated[Number, Field(gt=0)]
    fy: Annotated[Number, Field(gt=0)]
    cx: Number
    cy: Number

    @model_validator(mode="after")
    def unit_rotation(self) -> Self:
        # Same float32 allowance as the worker (32 single precision epsilons).
        if not math.isclose(math.hypot(*self.pose[3:]), 1, abs_tol=32 * 2**-23):
            raise ValueError("Expected a unit quaternion")
        return self


class DrawRequest(CamelModel):
    camera: DrawCamera
    model: DrawModel
    hidden_sensor_id: UUID | None = None
    idempotency_key: UUID
    automatic: StrictBool = False

    @model_validator(mode="after")
    def visible(self) -> Self:
        if self.automatic and self.hidden_sensor_id is not None:
            raise ValueError("Cannot hide a camera in Auto")
        return self


class DrawSensor(CamelModel):
    id: UUID
    name: str
    simulated: bool


class DrawStatus(CamelModel):
    enabled: bool
    models: list[DrawModel]
    request_limit_usd: Amount
    daily_limit_usd: Amount
    remaining_usd: Amount = Field(description="Balance for the first enabled model")
    remaining_by_model_usd: dict[DrawModel, Amount] = Field(default_factory=dict)
    picture_usd: dict[DrawModel, Amount | None] = Field(default_factory=dict)
    resets_at: AwareDatetime
    sensors: list[DrawSensor]


class DrawSkipped(CamelModel):
    sensor_id: UUID
    reason: DrawReason


class DrawScore(CamelModel):
    score: Literal["good", "bad"] | None


DrawStep = Literal[
    "capture",
    "read_scan",
    "choose_photos",
    "live_depth",
    "scan_photos",
    "authorize",
    "model",
    "finish",
]
StepSeconds = dict[DrawStep, Annotated[Number, Field(ge=0, le=3600)]]


CONTEXT_SLOTS = 128


class DrawLivePhoto(CamelModel):
    source: Literal["live"]
    sensor_id: UUID
    offset_ms: Annotated[StrictInt, Field(ge=-1000, le=1000)]


class DrawScanPhoto(CamelModel):
    source: Literal["scan"]
    sensor_id: UUID
    revision: Annotated[StrictInt, Field(gt=0, le=2**53 - 1)]


Photos = Annotated[
    list[DrawLivePhoto | DrawScanPhoto], Field(min_length=1, max_length=CONTEXT_SLOTS)
]


class DrawContext(CamelModel):
    slots: int
    photos: Photos
    live: int
    scan: int


class DrawDiagnostics(CamelModel):
    step: DrawStep
    step_seconds: StepSeconds


class DrawJob(DrawScore):
    context: DrawContext | None = None
    automatic: bool = False
    failed_stage: Literal["queued", "collecting", "preparing", "drawing", "saving"] | None = None
    step: DrawStep | None = None
    step_seconds: StepSeconds | None = None
    id: UUID
    status: DrawState
    stage: Literal["queued", "collecting", "preparing", "drawing", "saving", "done", "failed"]
    camera: DrawCamera
    model: DrawModel
    hidden_sensor_id: UUID | None
    instant: int | None = Field(description="Common UTC Unix millisecond, set at claim")
    created_at: AwareDatetime
    started_at: AwareDatetime | None
    deadline: AwareDatetime
    finished_at: AwareDatetime | None
    reserved_usd: Amount
    cost_usd: Amount | None
    seconds: Amount | None
    model_version: str | None
    error_code: DrawCode | None
    skipped: list[DrawSkipped]
    picture_url: str | None
    real_photo_url: str | None
    real_photo_offset_ms: int | None
    cleanup_pending: bool = False
    unconfirmed_assets: Annotated[StrictInt, Field(ge=0)] = 0


class DrawClaimRequest(CamelModel):
    warm: StrictBool = False


class DrawClaim(CamelModel):
    # Workers omit the new fields altogether when an older API claims the job.
    record_context: bool = True
    lease: UUID
    job: DrawJob


class DrawLease(CamelModel):
    step: DrawStep | None = None
    step_seconds: StepSeconds | None = None
    lease: UUID


class DrawProgress(CamelModel):
    photos: Photos | None = None
    diagnostics: DrawDiagnostics | None = None
    atlas_frames: Annotated[StrictInt, Field(ge=1, le=16)] | None = None
    lease: UUID
    stage: Literal["preparing", "drawing", "saving"]
    real_photo_offset_ms: StrictInt | None = None
    calibration_version: StrictInt | None = None
    real_photo_camera: DrawCamera | None = None
    estimate_usd: Amount | None = None
    skipped: list[DrawSkipped] = Field(default_factory=list)
    # Worker-to-API provenance only. Never serialize or advertise in OpenAPI.
    source_sensor_ids: SkipJsonSchema[list[UUID]] = Field(
        default_factory=list, exclude=True, repr=False
    )

    @model_validator(mode="after")
    def stage_fields(self) -> Self:
        if self.stage != "drawing" and (self.photos is not None or self.diagnostics is not None):
            raise ValueError("Report context only at authorization")
        if self.photos is not None:
            if self.atlas_frames is not None and self.atlas_frames != len(self.photos):
                raise ValueError("Incorrect frame count")
            if not {p.sensor_id for p in self.photos}.issubset(self.source_sensor_ids):
                raise ValueError("Missing photo source")
        if self.atlas_frames is not None and self.stage != "drawing":
            raise ValueError("Expected frame count only at authorization")
        if (self.stage == "drawing") != (self.estimate_usd is not None):
            raise ValueError("Supply an estimate only when entering drawing")
        if self.stage != "preparing" and self.real_photo_offset_ms is not None:
            raise ValueError("Supply capture offset when preparing")
        if self.real_photo_offset_ms is None:
            if self.calibration_version is not None or self.real_photo_camera is not None:
                raise ValueError("Expected a held camera")
        elif (
            self.real_photo_camera is None or self.real_photo_camera.fx != self.real_photo_camera.fy
        ):
            raise ValueError("Supply the square-pixel held camera")
        if self.stage != "drawing" and self.skipped:
            raise ValueError("Report skipped sensors when entering drawing")
        if len({s.sensor_id for s in self.skipped}) != len(self.skipped):
            raise ValueError("Duplicate sensor")
        return self


OperationId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]+$", max_length=256)]


class DrawOperation(CamelModel):
    lease: UUID
    stage: Literal["operation"]
    operation_id: OperationId
    terminal: StrictBool


class DrawRecovery(CamelModel):
    job_id: UUID
    lease: UUID
    operation_id: OperationId | None
    camera: DrawCamera
    frames: int
    start: int
    end: float


class DrawCleanup(CamelModel):
    terminal: StrictBool = False
    lease: UUID
    stage: Literal["cleanup"]
    unconfirmed_assets: Annotated[StrictInt, Field(ge=0)]


class DrawFinish(CamelModel):
    diagnostics: DrawDiagnostics | None = None
    unconfirmed_assets: Annotated[StrictInt, Field(ge=0)] = 0
    lease: UUID
    picture: EncodedImage
    real_photo: EncodedImage | None = None
    seconds: Amount
    cost_usd: Amount
    model_version: Annotated[str, Field(min_length=1, max_length=160)]


class DrawFail(CamelModel):
    diagnostics: DrawDiagnostics | None = None
    lease: UUID
    error_code: DrawCode
    billed: StrictBool
    cost_usd: Amount | None = None

    @model_validator(mode="after")
    def cost(self) -> Self:
        if not self.billed and self.cost_usd:
            raise ValueError("Unbilled failure cannot have a cost")
        return self
