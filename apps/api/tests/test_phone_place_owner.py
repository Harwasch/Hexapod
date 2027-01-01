"""A phone that isn't signed in loses a place once a customer or an organization owns it."""

from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.account import FOUNDER_ACCOUNT_ID, Account, SupportGrant
from app.models.base import utcnow
from app.models.scene import Scene
from tests.test_phone_history import phone as phone
from tests.test_phone_place_reads import HEADER, give_model, make, statuses
from tests.test_phone_place_reads import key as key
from tests.test_places import rooms as rooms
from tests.test_scan_lockdown import locked as locked


@pytest.mark.parametrize("organizations", [False, True])
def test_owned_elsewhere(
    locked: TestClient, key: dict[str, str], db: Session, organizations: bool
) -> None:
    settings: Settings = locked.app.state.settings  # type: ignore[attr-defined]
    assert not settings.organizations
    mine = {**key, HEADER: str(uuid4())}
    place = make(locked, mine)
    give_model(db, place)
    settings.organizations = organizations
    try:
        assert statuses(locked, place, mine) == [200, 200, 200]
        owner = Account(id=uuid4())
        db.add(owner)
        db.flush()
        row = db.get_one(Scene, UUID(place))
        row.owner_id = owner.id
        db.commit()
        assert statuses(locked, place, mine) == [404, 404, 404]
        # Help the owner asked us for is ours to give, not the phone's.
        db.add(
            SupportGrant(
                owner_id=owner.id,
                scene_id=row.id,
                reason="Help",
                expires_at=utcnow() + timedelta(hours=1),
            )
        )
        db.commit()
        assert statuses(locked, place, mine) == [404, 404, 404]
        row.owner_id = FOUNDER_ACCOUNT_ID
        db.commit()
        assert statuses(locked, place, mine) == [200, 200, 200]
    finally:
        settings.organizations = False
