"""Legal requirement B1: the modeling agent stays off until the person says yes."""

from uuid import UUID, uuid4

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from alembic import command
from app.config import get_settings
from app.models.account import FOUNDER_ACCOUNT_ID
from app.models.agent_consent import AgentConsent
from app.models.scene import Scene
from tests.test_places import rooms, start  # noqa: F401  (the live-room fixture)

SCENES = "/api/v1/scenes"


def test_every_new_place_starts_with_the_agent_off(rooms: TestClient, db: Session) -> None:  # noqa: F811
    made = [
        rooms.post(SCENES, json={"name": "Desk"}).json()["id"],
        rooms.post(SCENES, json={"name": "Live", "scanId": str(uuid4())}).json()["id"],
        rooms.post("/api/v1/places/pairing", json={"name": "Paired"}).json()["placeId"],
        start(rooms)[1],
    ]
    db.expire_all()
    for place in made:
        assert rooms.get(f"{SCENES}/{place}").json()["agentEnabled"] is False
        assert rooms.get(f"{SCENES}/{place}/agent").json()["agentEnabled"] is False
        row = db.get(Scene, UUID(place))
        assert row is not None and row.agent_enabled is False


def test_each_yes_and_withdrawal_is_recorded(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    place = client.post(SCENES, json={"name": "Desk"}).json()["id"]
    switch = f"{SCENES}/{place}/agent/enabled"
    yes = client.put(switch, json={"enabled": True, "source": "simulator"}).json()
    assert yes["enabled"] and yes["consentSource"] == "simulator"
    token = uuid4().hex
    monkeypatch.setattr(get_settings(), "api_write_token", token)
    owner = {"Authorization": "Bearer " + token}
    no = client.put(switch, json={"enabled": False, "source": "web"}, headers=owner).json()
    assert not no["enabled"] and no["consentSource"] == "web" and no["consentAt"] > yes["consentAt"]
    assert client.get(switch, headers=owner).json() == no
    assert (
        client.put(switch, json={"enabled": True, "source": "phone"}, headers=owner).status_code
        == 422
    )
    rows = db.scalars(
        select(AgentConsent).where(AgentConsent.scene_id == UUID(place)).order_by(AgentConsent.seq)
    ).all()
    assert [(r.enabled, r.actor_kind, r.source, r.actor_id) for r in rows] == [
        (True, "open", "simulator", None),
        (False, "owner_token", "web", FOUNDER_ACCOUNT_ID),
    ]


def test_0061_keeps_existing_switches(
    client: TestClient, engine: Engine, alembic_config: Config, db: Session
) -> None:
    on, off = uuid4(), uuid4()
    db.close()
    command.downgrade(alembic_config, "0060_mcp_tools")
    try:
        with engine.begin() as connection:
            for sid, value in ((on, "DEFAULT"), (off, "false")):
                connection.execute(
                    text(
                        "INSERT INTO scenes (id, name, phone_owned, keep_improving, version,"
                        f" created_at, agent_enabled) VALUES (:id, 'Old', false, false, 0, now(), {value})"
                    ),
                    {"id": sid},
                )
    finally:
        command.upgrade(alembic_config, "head")
    later = uuid4()
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO scenes (id, name, phone_owned, keep_improving, version, created_at)"
                " VALUES (:id, 'Raw writer', false, false, 0, now())"
            ),
            {"id": later},
        )
        rows = connection.execute(
            text("SELECT id, agent_enabled FROM scenes WHERE id IN (:a, :b, :c)"),
            {"a": on, "b": off, "c": later},
        ).all()
        values = {row[0]: row[1] for row in rows}
    assert values == {on: True, off: False, later: False}
