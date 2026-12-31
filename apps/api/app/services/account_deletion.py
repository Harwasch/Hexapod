"""A customer deleting their account (App Store rule 5.1.1(v)).

Everything goes at once from the customer's view: places are soft-deleted, keys and
support grants stop working, and the account can't sign in. The restore window then
runs as for any deleted place, and place_retention.purge + full_delete remove the rows
and files and write the receipts.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, aliased

from app.config import Settings
from app.models import Capture, Site
from app.models.account import (
    FOUNDER_ACCOUNT_ID,
    Account,
    Membership,
    Person,
    PlaceKey,
    SupportGrant,
)
from app.models.base import utcnow
from app.models.privacy import AccountErasure, Notice
from app.models.scene import Scene
from app.services import audit, invite_mail, place_retention
from app.services.errors import ConflictError, ForbiddenError, GoneError


def request(db: Session, account_id: uuid.UUID, now: datetime | None = None) -> datetime:
    """Mark the account and its places deleted. Returns when the purge may run."""
    if account_id == FOUNDER_ACCOUNT_ID:
        raise ForbiddenError("The founder account can't be deleted.")
    now = now or utcnow()
    account = db.get(Account, account_id, with_for_update=True)
    if account is None:
        raise ForbiddenError("No such account.")
    account.deleted_at = account.deleted_at or now
    for place in db.scalars(
        select(Scene)
        .where(Scene.owner_id == account_id, Scene.deleted_at.is_(None))
        .with_for_update()
    ):
        place_retention.delete_place(db, place, now)
    audit.record(db, account_id, "account.deleted", account_id)
    for model, action in ((PlaceKey, "key.revoked"), (SupportGrant, "support.revoked")):
        stmt = (
            update(model)
            .where(model.owner_id == account_id, model.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        if audit.enabled(db):
            for key in db.scalars(stmt.returning(model.id)):
                audit.record(db, account_id, action, key)
        else:
            db.execute(stmt)
    return now + place_retention.RETENTION


def personal(db: Session, person: Person, *, lock: bool = False) -> Account | None:
    """Re-evaluate last ownership under the same organization locks used by transfers."""
    query = (
        select(Account, Membership.role)
        .join(Membership)
        .where(Membership.person_id == person.id, Account.deleted_at.is_(None))
        .order_by(Account.id)
    )
    rows = db.execute(query.with_for_update() if lock else query).all()
    home = None
    for org, role in rows:
        if role != "owner":
            continue
        if org.id == FOUNDER_ACCOUNT_ID:
            return None
        if org.principal_id == person.principal_id and org.kind == "personal":
            if org.suspended_at or db.scalar(
                select(Membership.person_id).where(
                    Membership.account_id == org.id, Membership.person_id != person.id
                )
            ):
                return None
            home = org
        elif not db.scalar(
            select(Membership.person_id)
            .join(Person)
            .where(
                Membership.account_id == org.id,
                Membership.person_id != person.id,
                Membership.role == "owner",
                Person.deleted_at.is_(None),
            )
        ):
            return None
    return home


def impact(db: Session, person: Person) -> dict[str, object] | None:
    org = personal(db, person)
    if not org:
        return None
    items = [
        "Profile, consent and sign-in records",
        "Sessions and linked logins",
        "Team memberships",
        "Reports and scan requests",
        "Downloads, keys and support access",
    ]
    for model, label in ((Scene, "places"), (Capture, "uploads"), (Site, "sites")):
        count = db.scalar(select(func.count()).where(model.owner_id == org.id))
        items.append(f"{count} personal {label}")
    return {"items": items, "eraseAt": utcnow() + place_retention.RETENTION}


def schedule(db: Session, person_id: uuid.UUID, subject: str, email: str | None) -> datetime:
    person = db.get_one(Person, person_id)
    org = personal(db, person, lock=True)
    db.refresh(person, with_for_update=True)
    if not org or person.deleted_at or org.principal_id != person.principal_id:
        raise ConflictError("Transfer or delete your organization first.")
    now = utcnow()
    when = request(db, org.id, now)
    person.deleted_at = now
    db.add(
        AccountErasure(
            account_id=org.id, person_id=person.id, subject=subject, email=email, requested_at=now
        )
    )
    if email:
        db.add(Notice(email=email, event="requested", at=now))
    audit.record(db, org.id, "person.deleted", person.id)
    return when


def cancel(db: Session, person_id: uuid.UUID) -> None:
    ticket = db.scalar(
        select(AccountErasure).where(AccountErasure.person_id == person_id).with_for_update()
    )
    if not ticket:
        raise ConflictError("No pending deletion.")
    org = db.get_one(Account, ticket.account_id, with_for_update=True)
    person = db.get_one(Person, person_id, with_for_update=True)
    now = utcnow()
    if (
        now >= ticket.requested_at + place_retention.RETENTION
        or org.deleted_at != ticket.requested_at
        or person.deleted_at != ticket.requested_at
    ):
        raise GoneError("Cancellation period ended.")
    for place in db.scalars(
        select(Scene)
        .where(Scene.owner_id == org.id, Scene.deleted_at == ticket.requested_at)
        .with_for_update()
    ):
        place_retention.restore_place(db, place, now)
    org.deleted_at = person.deleted_at = None
    if ticket.email:
        db.add(Notice(email=ticket.email, event="cancelled"))
    db.delete(ticket)
    audit.record(db, org.id, "account.restored", person.id)


def deliver(
    db: Session, settings: Settings, send: Callable[[str, str], None] | None = None
) -> bool:
    """One committed notice per transaction. A relay outage leaves it queued."""
    if not settings.rights:
        return False
    # Several relays may drain the queue, in order for any one recipient.
    prior = aliased(Notice)
    waiting = select(prior.id).where(prior.email == Notice.email, prior.id < Notice.id).exists()
    row = db.scalar(
        select(Notice)
        .where(~waiting)
        .order_by(Notice.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if not row:
        return False
    deadline = (row.at + place_retention.RETENTION).isoformat()
    message = {
        "requested": f"Account deletion requested. Sign in to cancel before {deadline}.",
        "cancelled": "Account deletion cancelled.",
        "done": "Account deletion done.",
    }[row.event]
    if send:
        send(row.email, message)
    elif settings.invite_smtp_host and settings.invite_from:
        relay = invite_mail.SMTP(
            settings.invite_smtp_host,
            settings.invite_smtp_port,
            settings.invite_from,
            settings.public_web_base,
        )
        relay.message(row.email, "Teloverse account deletion", message)
    else:
        raise ConflictError("Configure the mail relay.")
    db.delete(row)
    db.commit()
    return True
