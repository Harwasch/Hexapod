"""Only structured reasons belong in shared activity."""

from typing import Literal
from uuid import UUID

from app.schemas.organizations import Model

StaffRole = Literal["support", "operator", "admin"]
Reason = Literal[
    "support", "billing", "abuse", "recovery", "scim", "suspension", "privacy", "access"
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
