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


def test_expire_only_marked_observations_and_their_revisions(
    client: TestClient, db: Session, monkeypatch: MonkeyPatch
) -> None:
    from datetime import timedelta

    from app.api.v1.scenes import append
    from app.models.account import FOUNDER_ACCOUNT_ID
    from app.models.base import utcnow
    from app.models.scene import Revision, SceneEvent
    from app.schemas.scene import RevisionCreate
    from app.services import retention_schedule

    monkeypatch.setattr(get_settings(), "live_people", "owner")
    scene = Scene(name="Mixed history")
    db.add(scene)
    db.commit()
    path = f"/api/v1/scenes/{scene.id}"
    now = utcnow()
    old = (now - timedelta(hours=25)).isoformat()
    fresh = (now - timedelta(hours=1)).isoformat()

    def event(key: str, kind: str, when: str, marked: bool = True) -> dict[str, Any]:
        return {
            "op": "event",
            "event": {
                "time": when,
                "kind": kind,
                "elementRefs": [key],
                "payload": {"source": "live-people"} if marked else {},
            },
        }

    def batch(*ops: dict[str, Any]) -> None:
        assert client.post(path + "/versions/batch", json=ops).status_code == 200

    def retained() -> list[int]:
        return [r["version"] for r in client.get(path + "/versions").json()]

    def snapshot(when: str) -> dict[str, Any]:
        response = client.get(path + "/snapshot", params={"at": when})
        assert response.status_code == 200
        result: dict[str, Any] = response.json()
        return result

    # Same prefix and class as a feature track, but no explicit source.
    legacy = position("seen-other")
    del legacy["element"]["source"]
    phone = position("kf:phone:1", "keyframe")
    phone["element"].update(layer="photo", source="live")
    batch(
        dict(legacy, effectiveAt=old),
        dict(phone, effectiveAt=old),
        event("seen-other", "entered", old, False),
    )
    agent = position("agent:model:item", "chair")
    agent["element"].update(layer="agent", source=None)
    append(
        db,
        scene,
        RevisionCreate.model_validate(dict(agent, effectiveAt=old)),
        now,
        model_publication=True,
    )
    db.commit()
    batch(
        dict(position("old"), effectiveAt=old),
        event("old", "entered", old),
        {"op": "remove", "id": "old", "effectiveAt": old},
        event("old", "lost", old),
    )
    batch(
        dict(position("pet", "pet"), effectiveAt=old),
        event("pet", "entered", old),
        dict(position("pet", "pet"), effectiveAt=fresh),
        dict(position("last"), effectiveAt=old),
        {"op": "remove", "id": "last", "effectiveAt": fresh},
        event("last", "lost", fresh),
        event("seen-other", "changed", old),
    )
    assert len(retained()) == 15
    assert len(snapshot(old)["elements"]) == 5
    monkeypatch.setattr(get_settings(), "live_people", "off")
    dry = retention_schedule.sweep(db, [], write=False)
    assert dry and dry["peopleRows"] == 6
    assert len(retained()) == 15
    retention_schedule.sweep(db, [], write=True, keep_owner=FOUNDER_ACCOUNT_ID)
    db.expire_all()
    assert retained() == [1, 2, 3, 4, 11, 13, 14, 15]
    assert {e["id"] for e in snapshot(old)["elements"]} == {
        "seen-other",
        "kf:phone:1",
        "agent:model:item",
    }
    current = snapshot(fresh)
    assert {e["id"] for e in current["elements"]} == {
        "seen-other",
        "kf:phone:1",
        "agent:model:item",
        "pet",
    }
    assert [e["kind"] for e in current["events"]] == ["entered", "changed", "lost"]
    assert current["events"][-1]["elementRefs"] == []
    assert current["scene"]["version"] == 15
    assert set(db.scalars(select(Element.version))) == {1, 2, 4, 11}
    assert set(db.scalars(select(SceneEvent.version))) == {3, 14, 15}
    assert set(db.scalars(select(Revision.version))) == set(retained())
    assert Settings.model_fields["live_people_retention_hours"].default == 24
    monkeypatch.setenv("LIVE_PEOPLE_RETENTION_HOURS", "48")
    assert Settings().live_people_retention_hours == 48
    retention_schedule.sweep(db, [], write=True, people_hours=0.5)
    assert retained() == [1, 2, 3, 4, 15]
    batch(dict(legacy, effectiveAt=now.isoformat()))
    assert retained()[-1] == 16
