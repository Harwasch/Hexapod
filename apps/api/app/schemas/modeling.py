"""The trusted runner submits data, never executable instructions for the API."""

import base64
import math
import struct
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, FiniteFloat, field_validator, model_validator

from app.schemas.base import CamelModel
from app.schemas.scene import Name, RevisionRead, TilePart

Role = Literal["opus", "astra"]
Key = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]


class Metrics(CamelModel):
    psnr: FiniteFloat
    lpips: FiniteFloat
    depth_mm: FiniteFloat = Field(ge=0)

    def improves(self, old: "Metrics") -> bool:
        return (
            self != old
            and self.psnr >= old.psnr
            and self.lpips <= old.lpips
            and self.depth_mm <= old.depth_mm
        )


class ObjectModel(CamelModel):
    mesh_base64: str | None = Field(default=None, max_length=1_400_000)

    @field_validator("mesh_base64")
    @classmethod
    def triangles(cls, value: str | None) -> str | None:
        if value is not None:
            raw = base64.b64decode(value, validate=True)
            if (
                not raw
                or len(raw) % 48
                or not all(
                    math.isfinite(v) for xyz in struct.iter_unpack("<3f4x", raw) for v in xyz
                )
            ):
                raise ValueError("Invalid triangle preview")
        return value

    key: Key
    stage: Literal["shell", "big", "small", "movers"]
    name: Name
    parts: list[TilePart] = Field(min_length=1, max_length=100)
    bounds: list[FiniteFloat] = Field(min_length=6, max_length=6)


class Nudge(CamelModel):
    text: str = Field(min_length=1, max_length=500)


class Task(Nudge):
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
    objects: list[ObjectModel] = Field(min_length=1, max_length=64)
    # Opaque source and notes restored only inside a new sandbox.
    source: str = Field(max_length=1_400_000)

    @model_validator(mode="after")
    def size_limit(self) -> "ModelDraft":
        if sum(len(o.mesh_base64 or "") for o in self.objects) > 4_194_304:
            raise ValueError("Oversized model")
        return self


class ModelVersion(CamelModel):
    version: int
    region: Name
    at: AwareDatetime
    author: Role
    reviewer: Role
    score: Metrics
    before: Metrics
    changed: list[str]
    removed: list[str]
    restored: int | None = None


class AgentStatus(CamelModel):
    tasks: list[Task] = []
    steps: list[Step] = []
    versions: list[ModelVersion] = []
    lease: Lease | None = None
    completed: dict[str, str] = {}
    retry_at: AwareDatetime | None = None
    reserved_cents: dict[str, int] = {}


class Publication(CamelModel):
    version: ModelVersion
    revisions: list[RevisionRead]
