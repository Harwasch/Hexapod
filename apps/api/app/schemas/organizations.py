"""Customer-facing organization API. Internal principals and credential digests stay private."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints
from pydantic.alias_generators import to_camel

Role = Literal["owner", "admin", "editor", "viewer"]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        max_length=320,
        pattern=r"^[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+$",
    ),
]


class Model(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True, extra="forbid"
    )


class NameInput(Model):
    name: Name


class PersonRead(Model):
    id: UUID
    name: str
    email: str | None
    photo_key: str | None
    created_at: datetime


class OrganizationRead(Model):
    id: UUID
    name: str
    kind: Literal["personal", "team"]
    role: Role
    links_allowed: bool
    max_link_days: Literal[7, 30, 90, 365]
    purge_after: datetime | None
    suspended: bool
    read_only: bool = False
    plan: str


class MyProfile(PersonRead):
    missing_policy: str | None = None
    home_organization_id: UUID
    organization: OrganizationRead


class OrganizationUpdate(Model):
    name: Name | None = None
    links_allowed: bool | None = None
    max_link_days: Literal[7, 30, 90, 365] | None = None


class Transfer(Model):
    person_id: UUID


class OrganizationDeletion(Model):
    purge_after: datetime


class OrganizationMember(PersonRead):
    role: Role
    joined_at: datetime


class RoleChange(Model):
    role: Role


class InvitationInput(RoleChange):
    email: Email


class OrganizationInviteRead(Model):
    id: UUID
    email: str
    role: Role
    expires_at: datetime


class RedeemToken(Model):
    token: SecretStr = Field(min_length=43, max_length=43)


class ShareByEmail(Model):
    email: Email
    role: Literal["viewer", "editor"]


class LinkInput(Model):
    days: Literal[7, 30, 90, 365] = 7


class PlaceShareRead(Model):
    id: UUID
    email: str | None
    role: Literal["viewer", "editor"]
    expires_at: datetime | None


class PlaceShareDelivery(PlaceShareRead):
    delivery: Literal["sent", "unknown", "unconfigured"] = "unconfigured"


class IssuedShareLink(PlaceShareRead):
    token: str


class SharedSession(Model):
    scene_id: UUID
    bearer: str
    expires_at: datetime


class ActivityRead(Model):
    id: int
    account_id: UUID
    actor_kind: Literal["person", "key", "staff", "system"]
    actor_id: UUID | None
    action: str
    target_id: UUID | None
    ip: str | None
    user_agent: str | None
    at: datetime
    detail: dict[str, str]
    actor_name: str | None = None
    target_name: str | None = None


class Entitlements(Model):
    plan: str
    owned_teams: int
    seats: int | None
    storage_bytes: int | None
    daily_builds: int
    daily_scans: int
    places: int
    sso: bool
    activity_log: bool


class HandOver(Model):
    organization_id: UUID
    action: Literal["transfer"]
    person_id: UUID


class CloseTeam(Model):
    organization_id: UUID
    action: Literal["delete"]


class DeletePerson(Model):
    teams: list[HandOver | CloseTeam] = Field(default_factory=list)


class Successor(Model):
    person_id: UUID
    name: str
    email: str | None
    role: Role


class TeamDecision(Model):
    organization_id: UUID
    name: str
    members: list[Successor]


class DecisionsRequired(Model):
    code: Literal["ownership_required"] = "ownership_required"
    teams: list[TeamDecision]
