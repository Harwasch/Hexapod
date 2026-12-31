"""Customer-facing organization API. Internal principals and credential digests stay private."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, SecretStr, StringConstraints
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
    suspended: bool
    plan: str


class MyProfile(PersonRead):
    organization: OrganizationRead


class OrganizationUpdate(Model):
    name: Name | None = None
    links_allowed: bool | None = None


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
    expires_at: AwareDatetime


class PlaceShareRead(Model):
    id: UUID
    email: str | None
    role: Literal["viewer", "editor"]
    expires_at: datetime | None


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
