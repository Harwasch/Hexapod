"""Reasoned staff operations. Every response is private and transaction-bound."""

from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.deps import DbSession
from app.api.gate import caller_of
from app.models.account import FOUNDER_ACCOUNT_ID
from app.schemas import staff as schema
from app.services import audit, staff
from app.services.errors import ForbiddenError


@dataclass(frozen=True)
class Operation:
    db: Session
    person: UUID
    role: str
    action: str

    def finish(
        self, value: schema.StaffReason, org: UUID = FOUNDER_ACCOUNT_ID, target: UUID | None = None
    ) -> None:
        name = "support.visit" if self.action == "visit" else "staff." + self.action
        audit.record(self.db, org, name, target, recovery=(self.person, value.reason))
        self.db.commit()


def operation(request: Request, db: DbSession) -> Operation:
    person = caller_of(request).person_id
    if not person:
        raise ForbiddenError("Sign in.")
    action = request.scope["route"].path_format.rsplit("/", 1)[-1]
    if action in {"role", "retire"}:
        staff.serialize(db)
    else:
        db.execute(text("SELECT pg_advisory_xact_lock_shared(hashtextextended('staff', 1))"))
    role = staff.authorize(db, person, action)
    db.info["audit"]["actor_kind"] = "staff"
    return Operation(db, person, role, action)


Op = Annotated[Operation, Depends(operation)]
router = APIRouter(prefix="/staff", tags=["staff"], dependencies=[Depends(operation)])


@router.post("/session")
def session(op: Op, value: schema.StaffReason) -> schema.StaffSession:
    op.finish(value)
    return schema.StaffSession(
        person_id=op.person, role=op.role, actions=sorted(staff.ACTIONS[op.role])
    )


@router.post("/role")
def role(op: Op, value: schema.StaffRoleChange) -> None:
    staff.change_role(op.db, op.person, value.person_id, value.role)
    op.finish(value, target=value.person_id)
