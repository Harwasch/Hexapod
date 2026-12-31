"""Only structured reasons belong in shared activity."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints

from app.schemas.organizations import Model, OrganizationInviteRead
from app.schemas.scene import SceneRead

StaffRole = Literal["support", "operator", "admin"]
Reason = Literal[
    "support",
    "billing",
    "abuse",
    "recovery",
    "scim",
    "suspension",
    "privacy",
    "access",
    "customer_request",
]


class StaffReason(Model):
    reason: Reason


class StaffSession(Model):
    person_id: UUID
    role: str
    actions: list[str]


class StaffRoleChange(StaffReason):
    person_id: UUID
    role: StaffRole | None


class StaffPage(StaffReason):
    offset: int = Field(default=0, ge=0, le=1000000)


class StaffSearch(StaffPage):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=320)]


class StaffOrganization(StaffReason):
    organization_id: UUID


class StaffVisit(StaffOrganization):
    place_id: UUID


class StaffInvite(StaffOrganization):
    invite_id: UUID


class StaffMember(StaffOrganization):
    person_id: UUID


class StaffAdjustment(StaffOrganization):
    amount: int = Field(strict=True, gt=0, le=99_999_999)
    reference: UUID


class StaffPerson(Model):
    id: UUID
    name: str
    email: str | None
    role: str
    deleted_at: datetime | None


class StaffSummary(Model):
    id: UUID
    name: str
    kind: str
    suspended_at: datetime | None
    deleted_at: datetime | None
    owner_required: bool


class StaffBuild(Model):
    id: UUID
    recipe: str
    status: str
    created_at: datetime
    cost_usd: float | None


class StaffPayment(Model):
    reference: UUID
    name: str
    currency: str
    decimals: int
    available: int


class StaffCustomer(StaffSummary):
    people: list[StaffPerson]
    invites: list[OrganizationInviteRead]
    places: list[UUID]
    plan: str
    daily_builds: int
    daily_scans: int
    storage_bytes: int
    generated_bytes: int | None
    builds: list[StaffBuild]
    adjustments: bool
    adjustment_uncertain: bool = False
    payments: list[StaffPayment] = Field(default_factory=list)


class StaffPlace(Model):
    scene: SceneRead
    thumbnail: str | None


class StaffRequest(Model):
    id: UUID
    name: str
    email: str
    notes: str
    created_at: datetime
    video_received_at: datetime | None
