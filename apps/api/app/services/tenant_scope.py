"""Scope the handler's session only after the gate has resolved its owner."""

from uuid import UUID

from fastapi import Request
from sqlalchemy import Connection, event, text
from sqlalchemy.orm import Session, SessionTransaction

# Identity changes can span home and team, including serialized per-person quotas.
# Use the matched operation, never a prefix or a client-supplied path parameter.
IDENTITY = {
    # Pending identities may have no live membership. Personal files and choices
    # follow a person across teams, including while handing off the last team.
    ("GET", "/privacy/pending"),
    ("POST", "/privacy/cancel"),
    ("POST", "/privacy/agree"),
    ("GET", "/privacy"),
    ("POST", "/privacy"),
    ("GET", "/privacy/export/{part}"),
    ("GET", "/organizations"),
    ("POST", "/organizations"),
    ("POST", "/invites/accept"),
    ("POST", "/me/founder"),
    ("POST", "/guest-scans/claim"),
    ("POST", "/guest-scans/import"),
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

    person = str(db.info.get("tenant_person") or "")
    run_key = str(db.info.get("run_key", ""))
    camera = str(db.info.get("camera_parent", ""))

    @event.listens_for(db, "after_begin")
    def scope(_: Session, txn: SessionTransaction, c: Connection) -> None:
        if not txn.nested:
            if snapshot:
                # PostgreSQL requires this before the first SELECT, including the binder.
                c.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            c.execute(
                text("""SELECT public.teloverse_scope(:tenant,:place),
                        set_config('teloverse.run_key',:run_key,true),
                        set_config('teloverse.person',:person,true),
                        set_config('teloverse.camera',:camera,true),
                        set_config('teloverse.bridge',:bridge,true),
                        set_config('teloverse.billing',:billing,true)"""),
                {
                    "tenant": tenant,
                    "place": place,
                    "person": person,
                    "run_key": run_key,
                    "camera": camera,
                    "bridge": db.info.get("bridge_request", ""),
                    "billing": getattr(db.info.get("billing"), "billing", "off"),
                },
            )


def protect(request: Request, db: Session) -> None:
    caller = request.state.caller
    if caller.kind not in ("customer", "place-key"):
        return
    path = request.scope["route"].path_format.removeprefix("/api/v1")
    if path.startswith("/staff/") and request.app.state.settings.staff_login:
        # Per-operation staff authorization and support grants span tenants.
        return
    if (request.method, path) in IDENTITY:
        return
    place = caller.place_key.scene_id if caller.place_key else caller.shared_place
    if caller.place_key:
        if (request.method, path) == ("POST", "/places/{scene_id}/browser-camera/link"):
            db.info["camera_parent"] = caller.place_key.key_id
        elif path in ("/mcp", "/agent/run", "/agent/run/beat", "/agent/run/save"):
            db.info["run_key"] = caller.place_key.key_id
    if caller.person_id:
        db.info["tenant_person"] = caller.person_id
    bind(db, caller.owner_id, place)
