from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID

from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, text
from sqlalchemy.orm import Session

from alembic import command
from app.api.v1.modeling import record_step
from tests.modeling_fixtures import agent_on

ROOT = "/api/v1/scenes"


@contextmanager
def counted(engine: Engine) -> Iterator[list[str]]:
    statements: list[str] = []

    def count(*args: Any) -> None:
        statements.append(args[2])

    event.listen(engine, "before_cursor_execute", count)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", count)


def test_status_pages_fifty_steps_in_constant_queries(
    client: TestClient, db: Session, engine: Engine
) -> None:
    scene = client.post(ROOT, json={"name": "Desk"}).json()["id"]
    agent_on(client, f"{ROOT}/{scene}")
    url = f"{ROOT}/{scene}/agent"
    lease = client.post(url + "/claim", json=dict(region="r", fingerprint="f", scan=None)).json()
    building = client.post(url + "/steps", json=dict(lease=lease["lease"]["id"], action="building"))
    assert building.json()["steps"][-1]["action"] == "building"
    assert building.json()["steps"][-1]["lease"] == lease["lease"]["id"]
    with counted(engine) as few:
        assert client.get(url).is_success
    for i in range(119):
        record_step(db, UUID(scene), "tool", tool="log_step", note=f"note {i}", cost_cents=i % 2)
    db.commit()
    with counted(engine) as many:
        first = client.get(url).json()
    assert len(many) == len(few) <= 4
    assert len(first["steps"]) == 50
    assert first["steps"][-1]["note"] == "note 118" and first["steps"][-1]["at"]
    seqs = [row["seq"] for row in first["steps"]]
    assert seqs == sorted(seqs)
    seen = list(first["steps"])
    cursor = first["stepsBefore"]
    while cursor:
        page = client.get(url, params={"stepsBefore": cursor}).json()
        assert all(row["seq"] < cursor for row in page["steps"])
        seen = page["steps"] + seen
        cursor = page["stepsBefore"]
    assert len(seen) == 120 and seen[0]["action"] == "building"
    assert seen[1] == {
        "seq": seen[1]["seq"],
        "at": seen[1]["at"],
        "action": "tool",
        "tool": "log_step",
        "note": "note 0",
        "costCents": 0,
        "lease": None,
        "reason": None,
        "reserveCents": 0,
        "scheduleSeconds": None,
    }


def test_simulator_nudge_needs_no_text(client: TestClient) -> None:
    scene = client.post(ROOT, json={"name": "Desk"}).json()["id"]
    agent_on(client, f"{ROOT}/{scene}")
    url = f"{ROOT}/{scene}/agent/tasks"
    task = client.post(url, json={"source": "simulator"}).json()["tasks"][-1]
    assert task["source"] == "simulator" and task["text"] == "Simulator run"
    owner = client.post(url, json={"text": "Lamp"}).json()["tasks"][-1]
    assert owner["source"] == "owner"
    assert client.post(url, json={}).status_code == 422
    assert client.post(url, json={"source": "robot"}).status_code == 422


def test_0060_moves_record_steps_into_rows_and_back(
    client: TestClient, db: Session, engine: Engine, alembic_config: Config
) -> None:
    scene = client.post(ROOT, json={"name": "Desk"}).json()["id"]
    agent_on(client, f"{ROOT}/{scene}")
    url = f"{ROOT}/{scene}/agent"
    lease = client.post(url + "/claim", json=dict(region="r", fingerprint="f", scan=None)).json()
    for action in ("building", "checking"):
        client.post(url + "/steps", json=dict(lease=lease["lease"]["id"], action=action))
    db.close()
    command.downgrade(alembic_config, "0058_place_keys_grants_receipts")
    try:
        with engine.begin() as connection:
            stored = connection.execute(
                text("SELECT data->'steps' FROM scene_library WHERE scene_id = :s"),
                {"s": scene},
            ).scalar_one()
        assert [row["action"] for row in stored] == ["building", "checking"]
        assert stored[0]["lease"] == lease["lease"]["id"]
    finally:
        command.upgrade(alembic_config, "head")
    moved = client.get(url).json()["steps"]
    assert [row["action"] for row in moved] == ["building", "checking"]
    assert moved[0]["lease"] == lease["lease"]["id"] and moved[0]["at"] is None
