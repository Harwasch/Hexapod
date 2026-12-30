"""The guide has no schema for a confirmation, control input or landing command."""

import math
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictFloat, model_validator
from shapely.geometry import Polygon

from app.schemas.base import CamelModel

Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_./:-]{1,96}$")]
Coordinate = Annotated[StrictFloat, Field(ge=-1e6, le=1e6, allow_inf_nan=False)]
Point = Annotated[list[Coordinate], Field(min_length=2, max_length=2)]
Percent = Annotated[StrictFloat, Field(ge=0, le=100, allow_inf_nan=False)]
Detail = Literal["overview", "standard", "fine"]
Direction = Literal["N", "S", "E", "W", "NE", "NW", "SE", "SW"]


class MissionOutline(CamelModel):
    id: Identifier
    name: str = Field(min_length=1, max_length=128)
    source: Literal["scan", "parcel", "building", "plan", "spin", "drawn", "walked", "found"]
    outline: list[Point] = Field(min_length=3, max_length=512)
    error: StrictFloat = Field(ge=0, le=1e6, allow_inf_nan=False)
    floor: Coordinate | None = None
    ceiling: Coordinate | None = None

    @model_validator(mode="after")
    def simple(self) -> Self:
        if (self.floor is None) != (self.ceiling is None) or (
            self.floor is not None and self.ceiling is not None and self.floor >= self.ceiling
        ):
            raise ValueError("Invalid volume")
        polygon = Polygon(self.outline)
        if not polygon.is_valid or polygon.area <= 0:
            raise ValueError("Invalid outline")
        return self


class Candidate(MissionOutline):
    # Unit vector in spin x,z. Plans must supply their own north for directional edits.
    plan_north: Point | None = None
    coverage: StrictFloat = Field(0, ge=0, le=1, allow_inf_nan=False)
    battery_percent: Percent = 0
    selected: StrictBool = False


class Moment(CamelModel):
    event: Literal["adjacent", "finished", "stalled", "blocked", "batteryShort", "spoken"]
    target: Identifier | None = None
    obstacle: Literal["closedDoor", "glass", "dark"] | None = None
    phase: Literal["takingOff", "flying", "landing", "fault", "landed"]
    battery_percent: Percent
    can_ask: StrictBool


class GuideRequest(CamelModel):
    scan_id: UUID
    instruction: str = Field("", max_length=800)
    candidates: list[Candidate] = Field(max_length=64)
    phone_north: Point | None = None
    height_limit: Coordinate
    moment: Moment | None = None
    pictures: list[Annotated[str, Field(max_length=180_000)]] = Field(
        default_factory=list, max_length=4, repr=False
    )

    @model_validator(mode="after")
    def grounded(self) -> Self:
        ids = {a.id for a in self.candidates}
        if len(ids) != len(self.candidates) or (self.moment is None and not self.instruction):
            raise ValueError("Missing instruction or duplicate IDs")
        if self.moment and self.moment.target is not None and self.moment.target not in ids:
            raise ValueError("Unknown target")
        for vector in [self.phone_north, *(a.plan_north for a in self.candidates)]:
            if vector is not None and math.hypot(*vector) == 0:
                raise ValueError("Missing north")
        return self


class Reply(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    ids: list[str]

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if len(self.ids) > 64 or len(set(self.ids)) != len(self.ids):
            raise ValueError("Invalid IDs")
        return self


class Selection(Reply):
    action: Literal["select", "corner", "side", "except", "clarify", "draw"]
    direction: Direction | None
    exclude: list[str]
    detail: Detail
    lower: float | None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if self.action in ("corner", "side"):
            if not self.direction or len(self.direction) != (2 if self.action == "corner" else 1):
                raise ValueError("Missing direction")
        elif self.direction is not None:
            raise ValueError("Unexpected direction")
        if self.action in ("clarify", "draw"):
            if self.ids or self.exclude or self.lower is not None:
                raise ValueError("Unexpected edit")
        elif not self.ids or (self.action == "except" and not self.exclude):
            raise ValueError("Empty edit")
        if len(self.exclude) > 64 or set(self.exclude).intersection(self.ids):
            raise ValueError("Invalid exclusion")
        return self


class Advice(Reply):
    action: Literal["nothing", "ask", "reorder", "skip"]

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if (self.action == "nothing") != (not self.ids) or (
            self.action == "ask" and len(self.ids) != 1
        ):
            raise ValueError("Invalid advice")
        return self


class Proposal(CamelModel):
    scan: list[MissionOutline]
    avoid: list[MissionOutline]
    order: list[str]
    detail: Detail
    height_limit: Coordinate
    question: Literal["Which area?", "Draw or walk the edge?"] | None = None
