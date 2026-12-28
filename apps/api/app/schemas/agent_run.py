"""Customer runs of the modeling agent (docs/agent-customers.md)."""

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import AwareDatetime, Field, StrictBool, StrictInt, model_validator

from app.schemas import modeling
from app.schemas.base import CamelModel

RunRoute = Literal["ours", "claude", "computer"]
RunStatus = Literal["queued", "starting", "running", "paused", "done", "failed", "cancelled"]
#: Codes, not sentences: the website puts them into words.
RunReason = Literal[
    "cap_reached",
    "daily_cap",
    "plan_required",
    "allowance_used",
    "plan_limit",
    "idle",
    "max_age",
    "agent_disabled",
    "no_gain",
    "provider_error",
    "refusal",
    "machine_lost",
    "cancelled",
]
#: Why a route can't start right now.
Unavailable = Literal[
    "not_offered",
    "plan_required",
    "allowance_used",
    "run_live",
    "daily_cap",
    "not_ready",
]


class AgentSwitch(modeling.AgentSwitch):
    route: RunRoute | None = None
    text_version: StrictInt | None = None

    @model_validator(mode="after")
    def consent(self) -> Self:
        if (self.route is None) != (self.text_version is None) or (self.route and not self.enabled):
            raise ValueError("Supply route and textVersion together only when enabling")
        return self


class RouteOption(CamelModel):
    route: RunRoute
    available: bool
    consent_version: int
    consented: bool
    reason: Unavailable | None = None
    #: Paid builds left for `ours`, this month's allowance left for the others. Null: unlimited.
    left: int | None = Field(default=None, ge=0)


class RunOptions(CamelModel):
    options: list[RouteOption]


class RunCreate(CamelModel):
    route: RunRoute
    #: `computer` only: which instructions to show.
    client: Literal["claude", "codex"] | None = None


# Keep the existing research RunCreate name in OpenAPI.
class AgentRunCreate(RunCreate):
    pass


class KitRun(CamelModel):
    id: UUID
    route: RunRoute
    status: RunStatus
    reason: RunReason | None
    cap_microusd: int = Field(ge=0)
    #: Settled charges plus what is still reserved.
    spent_microusd: int = Field(ge=0)


class AgentRunRead(KitRun):
    first_version: int | None
    last_version: int | None
    created_at: AwareDatetime
    started_at: AwareDatetime | None
    ended_at: AwareDatetime | None
    #: The work folder is saved, so a paused run can continue.
    saved: bool


class RunCreated(CamelModel):
    run: AgentRunRead
    place_key: str | None = Field(default=None, repr=False)


class RunClaimed(CamelModel):
    place_key: str = Field(repr=False)


class RunState(CamelModel):
    status: Literal["running", "done", "failed", "cancelled"]
    reason: RunReason | None = None
    sandbox_id: str | None = Field(default=None, min_length=1, max_length=128)


class RunBeat(CamelModel):
    state: Literal["running", "paused", "done"]
    reason: RunReason | None = None


class BeatReply(CamelModel):
    stop: bool
    reason: RunReason | None = None


class RunSave(CamelModel):
    size_bytes: int = Field(strict=True, ge=1, le=200_000_000)


class SaveLink(CamelModel):
    url: str = Field(repr=False)


class TerminalLink(CamelModel):
    url: str = Field(repr=False)


Count = Annotated[int, Field(strict=True, ge=0, le=10**12)]


class ModelUnits(CamelModel):
    input_tokens: Count
    cache_write_tokens: Count = 0
    cache_read_tokens: Count = 0
    output_tokens: Count


class MachineUnits(CamelModel):
    core_seconds: Count
    gib_seconds: Count


class JudgeUnits(CamelModel):
    """One proposal always buys one evaluation."""


Units = ModelUnits | MachineUnits | JudgeUnits


class ChargeReserve(CamelModel):
    id: UUID
    kind: Literal["model", "machine", "judge"]
    provider: str = Field(min_length=1, max_length=32)
    model: str | None = Field(default=None, min_length=1, max_length=64)
    units: Units


class ChargeReserved(CamelModel):
    id: UUID
    reserved_microusd: int
    left_microusd: int


class ChargeSettle(CamelModel):
    units: Units | None = None
    unknown: StrictBool = False

    @model_validator(mode="after")
    def outcome(self) -> Self:
        if self.unknown == (self.units is not None):
            raise ValueError("Supply either units or unknown=true")
        return self
