"""A customer deleting their account (App Store rule 5.1.1(v)).

Everything goes at once from the customer's view: places are soft-deleted, keys and
support grants stop working, and the account can't sign in. The restore window then
runs as for any deleted place, and place_retention.purge + full_delete remove the rows
and files and write the receipts.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models.account import FOUNDER_ACCOUNT_ID, Account, PlaceKey, SupportGrant
from app.models.base import utcnow
from app.models.scene import Scene
from app.services import place_retention
from app.services.errors import ForbiddenError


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
    db.execute(
        update(PlaceKey)
        .where(PlaceKey.owner_id == account_id, PlaceKey.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    db.execute(
        update(SupportGrant)
        .where(SupportGrant.owner_id == account_id, SupportGrant.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    return now + place_retention.RETENTION
