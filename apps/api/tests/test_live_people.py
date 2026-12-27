from typing import Any

import pytest
from fastapi.testclient import TestClient
from pytest import MonkeyPatch
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models.account import Account
from app.models.scene import Element, Scene


def position(key: str = "seen-track", kind: str = "person") -> dict[str, Any]:
    return {
        "op": "upsert",
        "element": {
            "id": key,
            "source": "live-people",
            "layer": "live",
            "class": kind,
            "pose": [0, 0, 0, 0, 0, 0, 1],
            "bounds": [0] * 6,
            "provenance": "observed",
            "evidenceRefs": ["fixture:100"],
        },
    }


@pytest.mark.parametrize("value", ["1", "true", "ON", "unknown", ""])
def test_unrecognised_scope_is_off(value: str, monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setenv("LIVE_PEOPLE", value)
    assert Settings().live_people == "off"
    assert Settings.model_fields["live_people"].default == "off"


def test_worker_permission_and_writes_follow_the_place_owner(
    client: TestClient, db: Session, monkeypatch: MonkeyPatch
) -> None:
    account = Account(principal_id="test-customer")
    db.add(account)
    db.flush()
    mine = Scene(name="Founder")
    other = Scene(name="Customer", owner_id=account.id)
    db.add_all([mine, other])
    db.commit()
    for scope, expected in (
        ("off", (False, False)),
        ("owner", (True, False)),
        ("on", (True, True)),
    ):
        monkeypatch.setattr(get_settings(), "live_people", scope)
        for place, allowed in zip((mine, other), expected, strict=True):
            path = f"/api/v1/scenes/{place.id}"
            roster = client.get(path + "/sensors")
            assert roster.status_code == 200
            assert roster.headers.get("X-Live-People") == ("on" if allowed else "off")
            result = client.post(path + "/versions/batch", json=[position(scope)])
            assert result.status_code == (200 if allowed else 403)
            rows = list(
                db.scalars(select(Element).where(Element.scene_id == place.id, Element.id == scope))
            )
            assert len(rows) == int(allowed)
            if allowed:
                assert rows[0].data["source"] == "live-people"
