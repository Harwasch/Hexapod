from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, FiniteFloat, model_validator

from app.schemas.base import CamelModel
from app.schemas.scene import Name, Pose

Score = Annotated[FiniteFloat, Field(ge=0, le=1)]
Positive = Annotated[FiniteFloat, Field(gt=0)]
Size = tuple[Positive, Positive, Positive]
Color = Annotated[int, Field(ge=0, le=0xFFFFFF)]
Version = Annotated[int, Field(ge=1)]


class PhysicalProperties(CamelModel):
    mass_kg: Positive | None = None
    friction: FiniteFloat | None = Field(default=None, ge=0)


class ObjectClass(CamelModel):
    name: Name
    version: Version
    primitive: Literal["box", "cylinder", "capsule"]
    min_size: Size
    max_size: Size
    articulation: list[Name]
    physics: PhysicalProperties

    @model_validator(mode="after")
    def valid_range(self) -> Self:
        if any(lo > hi for lo, hi in zip(self.min_size, self.max_size, strict=True)):
            raise ValueError("Reversed size range")
        return self


class ObjectEvidence(CamelModel):
    frame: Name
    score: Score
    jpeg: Annotated[str, Field(pattern=r"^/9j/[a-zA-Z0-9+/]+=*$", max_length=40000)]


class ObjectPart(CamelModel):
    pose: Pose
    size: Size
    color: Color


class ObjectInstance(ObjectPart):
    id: UUID
    version: Version
    class_name: Name
    class_version: Version
    stage: Literal["big", "small", "movers"]
    appearance: Annotated[list[Score], Field(min_length=3, max_length=64)]
    match: Literal["known", "changed", "new instance", "new class"]
    confidence: Score
    before: Score
    score: Score
    evidence: Annotated[list[ObjectEvidence], Field(min_length=1, max_length=8)]
    parts: Annotated[list[ObjectPart], Field(max_length=128)]
    properties: dict[Name, list[FiniteFloat] | str | int | PhysicalProperties]
    simulated: bool
    bounds: Annotated[list[FiniteFloat], Field(min_length=6, max_length=6)]

    @model_validator(mode="after")
    def checked(self) -> Self:
        if self.score < self.before:
            raise ValueError("Held-out regression")
        if any(low > high for low, high in zip(self.bounds[:3], self.bounds[3:], strict=True)):
            raise ValueError("Reversed bounds")
        return self


class ObjectLibrary(CamelModel):
    classes: list[ObjectClass]
    instances: list[ObjectInstance]
