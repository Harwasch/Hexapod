"""What the database itself refuses about customer runs, credits and charges (0064)."""

import uuid
from typing import Any

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import AgentCharge, AgentCredit, AgentRun
from app.models.account import FOUNDER_ACCOUNT_ID
from app.models.agent_consent import AgentConsent
from app.models.scene import Scene


@pytest.fixture
def place(db: Session) -> uuid.UUID:
    scene = Scene(name="Desk", owner_id=FOUNDER_ACCOUNT_ID)
    db.add(scene)
    db.flush()
    return scene.id


def run(place: uuid.UUID, **values: Any) -> AgentRun:
    given = {"route": "ours", "cap_microusd": 5_000_000, **values}
    return AgentRun(scene_id=place, owner_id=FOUNDER_ACCOUNT_ID, **given)


def credit(reference: str = "gift-1") -> AgentCredit:
    return AgentCredit(owner_id=FOUNDER_ACCOUNT_ID, source="grant", reference=reference)


def refused(db: Session, *rows: object) -> None:
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add_all(rows)
        db.flush()


def test_a_place_has_one_live_run(db: Session, place: uuid.UUID) -> None:
    first = run(place)
    db.add(first)
    db.flush()
    refused(db, run(place, route="computer"))
    first.status = "paused"
    db.flush()
    db.add(run(place, route="computer"))
    db.flush()


def test_a_credit_pays_for_one_run_of_ours(db: Session, place: uuid.UUID) -> None:
    paid = credit()
    db.add(paid)
    db.flush()
    refused(db, credit())  # the same purchase reported twice
    for route in ("claude", "computer"):
        refused(db, run(place, route=route, credit_id=paid.id))
    first = run(place, credit_id=paid.id, status="paused")
    db.add(first)
    db.flush()
    refused(db, run(place, credit_id=paid.id))
    first.status = "failed"
    db.flush()
    db.add(run(place, credit_id=paid.id))
    db.flush()


def test_charges_outlive_the_place(db: Session, place: uuid.UUID) -> None:
    live = run(place)
    db.add(live)
    db.flush()
    row = AgentCharge(
        run_id=live.id, scene_id=place, kind="model", provider="anthropic", reserved_microusd=9
    )
    db.add(row)
    db.flush()
    refused(db, AgentCharge(kind="model", provider="x", reserved_microusd=-1))
    refused(db, AgentCharge(kind="judge", provider="x", reserved_microusd=1, state="settled"))
    db.execute(delete(Scene).where(Scene.id == place))
    db.expire_all()
    assert db.scalars(select(AgentRun)).all() == []
    kept = db.scalars(select(AgentCharge)).one()
    assert (kept.run_id, kept.scene_id, kept.reserved_microusd) == (None, None, 9)


@pytest.mark.parametrize("value", ["", "true", "ON", "everyone"])
def test_an_unknown_switch_reads_as_off(value: str) -> None:
    assert Settings(agent_customers=value).agent_customers == "off"


def test_a_yes_to_a_route_names_the_wording(db: Session, place: uuid.UUID) -> None:
    def said(enabled: bool = True, **values: Any) -> AgentConsent:
        return AgentConsent(
            scene_id=place, enabled=enabled, actor_kind="customer", source="web", **values
        )

    db.add_all([said(), said(False), said(route="ours", text_version=1)])
    db.flush()
    refused(db, said(route="ours"))
    refused(db, said(text_version=1))
    refused(db, said(False, route="ours", text_version=1))
    refused(db, said(route="codex", text_version=1))
