"""The trusted runner submits data, never executable instructions for the API."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, FiniteFloat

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
    key: Key
    stage: Literal["shell", "big", "small", "movers"]
    name: Name
    parts: list[TilePart] = Field(min_length=1, max_length=100)
    bounds: list[FiniteFloat] = Field(min_length=6, max_length=6)


class Nudge(CamelModel):
    text: str = Field(min_length=1, max_length=500)


class Task(Nudge):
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
