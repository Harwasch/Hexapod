"""Scope the handler's session only after the gate has resolved its owner."""

from uuid import UUID

from fastapi import Request
from sqlalchemy import Connection, event, text
from sqlalchemy.orm import Session, SessionTransaction

# Identity changes can span home and team, including serialized per-person quotas.
# Use the matched operation, never a prefix or a client-supplied path parameter.
IDENTITY = {
    ("GET", "/organizations"),
    ("POST", "/organizations"),
    ("POST", "/invites/accept"),
    ("POST", "/me/founder"),
    ("POST", "/guest-scans/claim"),
    ("POST", "/places/pairing/redeem"),
    ("DELETE", "/me"),
    ("POST", "/organization/leave"),
    ("POST", "/organization/transfer"),
    ("PATCH", "/memberships/{person_id}"),
    ("DELETE", "/memberships/{person_id}"),
    ("POST", "/invites"),
    ("POST", "/invites/{invite_id}/resend"),
}


def bind(db: Session, tenant: UUID, place: UUID | None, *, snapshot: bool = False) -> None:
    if db.in_transaction() or db.identity_map:
        raise RuntimeError("Expected a fresh handler session")

    db.info["tenant_scope"] = (tenant, place)

    @event.listens_for(db, "after_begin")
    def scope(_: Session, txn: SessionTransaction, c: Connection) -> None:
        if not txn.nested:
            if snapshot:
                # PostgreSQL requires this before the first SELECT, including the binder.
                c.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            c.execute(
                text("SELECT public.teloverse_scope(:tenant,:place)"),
                {"tenant": tenant, "place": place},
            )


def protect(request: Request, db: Session) -> None:
    caller = request.state.caller
    if caller.kind not in ("customer", "place-key"):
        return
    path = request.scope["route"].path_format.removeprefix("/api/v1")
    if (request.method, path) in IDENTITY:
        return
    place = caller.place_key.scene_id if caller.place_key else caller.shared_place
    bind(db, caller.owner_id, place)
