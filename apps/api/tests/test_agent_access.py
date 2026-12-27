"""Who may switch the modeling agent on, work with it and see what it is judged on."""

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.account import FOUNDER_ACCOUNT_ID
from app.models.agent_consent import AgentConsent
from app.models.scene import SceneScan
from tests.test_places import ROOT
from tests.test_places import rooms as rooms
from tests.test_scan_lockdown import OPERATOR, World, bearer, make_world
from tests.test_scan_lockdown import locked as locked

WORKER = "modeling-worker-token-" + "x" * 32
CLAIM = {"region": "0,0", "fingerprint": "f" * 64, "scan": None, "task": None}


@pytest.fixture
def world(locked: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch) -> World:
    monkeypatch.setattr(get_settings(), "agent_write_token", WORKER)
    return make_world(locked, db)


def switch(client: TestClient, place: str, who: dict[str, str], on: bool = True) -> Any:
    body = {"enabled": on, "source": "simulator"}
    return client.put(f"{ROOT}/{place}/agent/enabled", headers=who, json=body)


def test_only_the_owner_switches_the_agent_and_consent_names_them(
    locked: TestClient, db: Session, world: World
) -> None:
    before = locked.get(f"{ROOT}/{world.place}/agent/enabled", headers=world.alice)
    assert before.json()["enabled"] is False
    assert switch(locked, world.place, world.bob).status_code == 404
    assert switch(locked, world.place, OPERATOR).status_code == 404
    assert switch(locked, world.place, world.alice).json()["enabled"] is True
    assert switch(locked, world.founder_place, OPERATOR).is_success
    rows = {
        row.scene_id: (row.actor_kind, row.actor_id) for row in db.scalars(select(AgentConsent))
    }
    assert rows == {
        uuid.UUID(world.place): ("customer", world.alice_id),
        uuid.UUID(world.founder_place): ("owner_token", FOUNDER_ACCOUNT_ID),
    }


def test_our_home_worker_never_works_on_a_customers_place(
    locked: TestClient, db: Session, world: World
) -> None:
    """It runs on our personal plans. Neither the customer's yes to the agent nor their
    yes to our support opens their place to it."""
    assert switch(locked, world.place, world.alice).is_success
    assert switch(locked, world.founder_place, OPERATOR).is_success
    granted = locked.post(
        f"/api/v1/places/{world.place}/support", headers=world.alice, json={"reason": "help"}
    )
    assert granted.is_success, granted.text
    worker = bearer(WORKER)

    def claim(place: str) -> Any:
        scan = db.scalar(select(SceneScan.id).where(SceneScan.scene_id == uuid.UUID(place)))
        body = {**CLAIM, "scan": str(scan)}
        return locked.post(f"{ROOT}/{place}/agent/claim", headers=worker, json=body)

    assert claim(world.place).status_code == 404
    assert world.place not in {p["id"] for p in locked.get(ROOT, headers=worker).json()}
    assert locked.get(f"{ROOT}/{world.place}/snapshot", headers=worker).status_code == 404
    ours = claim(world.founder_place)
    assert ours.is_success, ours.text


def test_a_place_key_sees_no_keyframe_pixels_and_no_runner_routes(
    locked: TestClient, world: World
) -> None:
    """Held-out frames judge its proposals, and the runner's routes trust its scores."""
    made = locked.post(
        f"/api/v1/places/{world.place}/keys",
        headers=world.alice,
        json={"label": "My agent", "scopes": ["place:read", "model:propose"]},
    )
    key = bearer(made.json()["key"])
    scene = f"{ROOT}/{world.place}"
    for tail in ("/previews/1", "/thumbnail/1", "/library/agent/1/queue", "/agent"):
        assert locked.get(scene + tail, headers=key).status_code == 403, tail
    for tail in ("/claim", "/steps", "/versions", "/tasks"):
        assert locked.post(scene + "/agent" + tail, headers=key, json={}).status_code == 403, tail
    assert switch(locked, world.place, key).status_code == 403
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "place_summary"}}
    answer = locked.post("/api/v1/mcp", headers=key, json=call).json()["result"]
    assert answer["structuredContent"]["place"]["id"] == world.place
    assert answer["structuredContent"]["agentEnabled"] is False
    assert locked.get("/api/v1/mcp", headers=key).status_code == 405
    assert locked.post("/api/v1/mcp", headers=world.alice, json=call).status_code == 403


def test_the_claim_itself_refuses_a_customers_place(db: Session, world: World) -> None:
    """Behind the gate as well, so a deployment that isn't enforcing owners yet is safe."""
    from starlette.requests import Request

    from app.api.gate import Caller
    from app.api.v1.modeling import claim
    from app.models.scene import Scene
    from app.schemas.modeling import Claim
    from app.services.errors import ConflictError

    place = db.get(Scene, uuid.UUID(world.place))
    assert place is not None
    place.agent_enabled = True
    db.commit()
    request = Request({"type": "http", "state": {}})
    request.state.caller = Caller("agent", FOUNDER_ACCOUNT_ID)
    with pytest.raises(ConflictError, match="customers' places"):
        claim(place.id, Claim.model_validate(CLAIM), db, request)
