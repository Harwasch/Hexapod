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
from tests.test_organizations import V, login, profile, team
from tests.test_organizations import api as api
from tests.test_organizations import sent as sent
from tests.test_phone_app_access import PHONE
from tests.test_phone_app_access import settings as phone_settings
from tests.test_phone_history import phone as phone
from tests.test_phone_place_reads import HEADER, give_model, make, statuses
from tests.test_phone_place_reads import key as key
from tests.test_places import rooms as rooms
from tests.test_scan_lockdown import locked as locked
from tests.test_team_exit import join, state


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


@pytest.mark.parametrize("shared", ["team", "home"])
def test_place_of_several_people(
    api: TestClient, db: Session, sent: list[str], shared: str
) -> None:
    settings: Settings = state(api).settings
    settings.scan_lockdown = "full"
    settings.api_phone_key_hash = phone_settings().api_phone_key_hash
    settings.livekit_url = "ws://localhost"
    settings.livekit_api_secret, settings.livekit_api_key = uuid4().hex, uuid4().hex
    mine = {**PHONE, HEADER: str(uuid4())}
    place = make(api, mine)
    give_model(db, place)
    assert statuses(api, place, mine) == [200, 200, 200]

    owner = login(api, "a")
    if shared == "team":
        owner = team(api, owner)
    member = join(api, sent, owner, "b", "viewer")
    row = db.get_one(Scene, UUID(place))
    row.owner_id = UUID(profile(api, owner)["organization"]["id"])
    db.commit()

    other = login(api, "c")
    other_team = team(api, other)
    for headers in (mine, {**PHONE, HEADER: str(uuid4())}, other, other_team):
        assert {*statuses(api, place, headers)} <= {401, 404}
    assert statuses(api, place, mine) == [404, 404, 404]
    assert statuses(api, place, {}) == [401, 401, 401]
    for headers in (owner, member, {"Authorization": member["Authorization"]}):
        assert statuses(api, place, headers) == [200, 200, 200]
        # A member on the phone that made the place is a member, not that phone.
        assert statuses(api, place, {**headers, HEADER: mine[HEADER]}) == [200, 200, 200]
    assert api.post(V + "/organization/leave", headers=member).is_success
    assert statuses(api, place, member) == [404, 404, 404]
    left = {"Authorization": member["Authorization"], HEADER: mine[HEADER]}
    assert statuses(api, place, left) == [404, 404, 404]
    assert statuses(api, place, mine) == [404, 404, 404]
