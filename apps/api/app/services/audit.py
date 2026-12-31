"""Small, content-free records in the caller's transaction."""

from ipaddress import ip_address
from uuid import UUID

from fastapi import Request
from sqlalchemy import insert
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.account import AuditEvent
from app.services.ratelimit import client_address


def context(db: Session, request: Request) -> None:
    settings = request.app.state.settings
    if not settings.organizations:
        return
    caller = getattr(request.state, "caller", None)
    person = getattr(caller, "person_id", None)
    key = getattr(caller, "place_key", None)
    try:
        ip = str(ip_address(client_address(request, settings)))
    except ValueError:
        ip = None
    # Never copy arbitrary header text into the activity stream or a spreadsheet.
    agent = request.headers.get("user-agent", "")
    family = next(
        (
            label
            for label in ("Edg", "Firefox", "Chrome", "Safari", "CFNetwork", "curl", "testclient")
            if label in agent
        ),
        "Other",
    )
    db.info["audit"] = dict(
        actor_id=person or getattr(key, "key_id", None),
        actor_kind="person"
        if person
        else "staff"
        if caller and caller.kind == "operator"
        else "key"
        if caller and caller.kind != "anonymous"
        else "system",
        ip=ip,
        user_agent=family,
    )


def enabled(db: Session) -> bool:
    """Workers have no HTTP context. They use the process switch."""
    if "audit" in db.info:
        return db.info["audit"] is not None
    return get_settings().organizations


def record(
    db: Session,
    org: UUID,
    action: str,
    target: UUID | None,
    *,
    role: str | None = None,
    person: UUID | None = None,
    recovery: tuple[UUID, str] | None = None,
) -> None:
    if not enabled(db):
        return
    fields = db.info.get("audit", {"actor_kind": "system"}).copy()
    if person:
        fields.update(actor_kind="person", actor_id=person)
    if recovery:
        fields.update(actor_kind="staff", actor_id=recovery[0])
    fields.update(
        account_id=org,
        action=action,
        target_id=target,
        detail={"reason": recovery[1]} if recovery else {"role": role} if role else {},
    )
    scope = db.info.get("tenant_scope")
    if scope and scope[1] is not None:
        # A place grant can append but cannot SELECT, even via RETURNING.
        db.connection().execute(insert(AuditEvent).inline().values(**fields))
    else:
        db.add(AuditEvent(**fields))
