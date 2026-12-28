"""Customer runs of the modeling agent (docs/agent-customers.md)."""

from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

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
    "machine_lost",
    "cancelled",
]
#: Why a route can't start right now.
Unavailable = Literal[
    "not_offered",
    "plan_required",
    "allowance_used",
    "agent_disabled",
    "run_live",
    "daily_cap",
    "not_ready",
]


class RouteOption(CamelModel):
    route: RunRoute
    available: bool
    reason: Unavailable | None = None
    #: Paid builds left for `ours`, this month's allowance left for the others. Null: unlimited.
    left: int | None = Field(default=None, ge=0)


class RunOptions(CamelModel):
    options: list[RouteOption]


class RunCreate(CamelModel):
    route: RunRoute
    #: `computer` only: which instructions to show.
    client: Literal["claude", "codex"] | None = None


class AgentRunRead(CamelModel):
    id: UUID
    route: RunRoute
    status: RunStatus
    reason: RunReason | None
    cap_microusd: int = Field(ge=0)
    #: Settled charges plus what is still reserved.
    spent_microusd: int = Field(ge=0)
    first_version: int | None
    last_version: int | None
    created_at: AwareDatetime
    started_at: AwareDatetime | None
    ended_at: AwareDatetime | None
    #: The work folder is saved, so a paused run can continue.
    saved: bool
