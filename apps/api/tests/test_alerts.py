"""Alerts in the owner's own words (app/services/alerts.py). No test reaches the model."""

import base64
import uuid
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import anthropic
import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.alerts import checker
from app.config import Settings, get_settings
from app.models.account import Account
from app.models.scene import AlertChecks, AlertSpend, Scene, SceneAlert, SceneEvent, Sensor
from app.schemas import scene as s
from app.services import alert_spend, alerts

T0 = datetime(2026, 12, 28, 12, tzinfo=UTC)
STILL = base64.b64encode(b"\xff\xd8\xff\xe0still").decode()


def stills(n: int = 3, start: float = 0) -> list[dict[str, Any]]:
    return [
        {"at": (T0 + timedelta(seconds=start + i)).isoformat(), "jpegBase64": STILL}
        for i in range(n)
    ]


class Fake:
    """Says the alerts whose text it was given happened in the second still."""

    def __init__(self) -> None:
        self.happens: set[str] = set()
        self.asked: list[list[alerts.Wanted]] = []
        self.meanwhile: Any = None

    def check(
        self, wanted: Sequence[alerts.Wanted], frames: Sequence[s.AlertFrame]
    ) -> alerts.Answer:
        self.asked.append(list(wanted))
        if self.meanwhile:
            self.meanwhile()
        return alerts.Answer([(a, frames[1].at) for a in wanted if a.text in self.happens], 600)


@pytest.fixture
def on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "live_alerts", "owner")
    monkeypatch.setattr(get_settings(), "anthropic_api_key", "test-key")


@pytest.fixture
def ask(client: TestClient) -> Iterator[Fake]:
    fake = Fake()
    client.app.dependency_overrides[checker] = lambda: fake  # type: ignore[attr-defined]
    yield fake
    client.app.dependency_overrides.pop(checker)  # type: ignore[attr-defined]


@pytest.fixture
def room(db: Session) -> tuple[str, str]:
    head = Scene(id=uuid.uuid4(), name="Room")
    camera = Sensor(scene_id=head.id, name="Door", kind="tapo", simulated=False)
    db.add(head)
    db.flush()
    db.add(camera)
    db.commit()
    return f"/api/v1/scenes/{head.id}", str(camera.id)


@pytest.mark.parametrize("value", ["1", "true", "ON", ""])
def test_unrecognised_scope_is_off(value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIVE_ALERTS", value)
    assert Settings().live_alerts == "off"
    assert Settings.model_fields["live_alerts"].default == "off"


def test_an_alert_is_added_reworded_and_removed(
    client: TestClient, room: tuple[str, str], on: None
) -> None:
    place, _ = room
    made = client.post(place + "/alerts", json={"text": "  The door opened "})
    assert made.status_code == 201
    alert = made.json()
    assert (alert["text"], alert["notify"]) == ("The door opened", True)
    path = f"{place}/alerts/{alert['id']}"
    assert client.patch(path, json={"notify": False}).json()["notify"] is False
    assert client.patch(path, json={"text": "The gate opened"}).json()["notify"] is False
    listed = client.get(place + "/alerts").json()
    assert listed["available"] is True
    assert [a["text"] for a in listed["alerts"]] == ["The gate opened"]
    assert client.delete(path).status_code == 204
    assert client.delete(path).status_code == 404
    assert client.post(place + "/alerts", json={"text": " "}).status_code == 422


def test_an_alert_of_another_place_is_not_found(
    client: TestClient, db: Session, room: tuple[str, str], on: None
) -> None:
    place, _ = room
    alert = client.post(place + "/alerts", json={"text": "The door opened"}).json()
    other = Scene(name="Other")
    db.add(other)
    db.commit()
    path = f"/api/v1/scenes/{other.id}/alerts/{alert['id']}"
    assert client.patch(path, json={"text": "Mine"}).status_code == 404
    assert client.delete(path).status_code == 404


def test_cameras_send_stills_only_where_it_is_on_and_wanted(
    client: TestClient,
    db: Session,
    room: tuple[str, str],
    ask: Fake,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    place, camera = room
    settings = get_settings()
    monkeypatch.setattr(settings, "anthropic_api_key", "test-key")
    body = {"sensorId": camera, "frames": stills()}

    def header() -> str:
        return client.get(place + "/sensors").headers["X-Live-Alerts"]

    db.add(SceneAlert(scene_id=uuid.UUID(place[-36:]), text="The door opened"))
    account = Account(principal_id="alerts-customer")
    db.add(account)
    db.flush()
    theirs = Scene(name="Customer", owner_id=account.id)
    db.add(theirs)
    db.commit()
    assert header() == "off"
    assert client.post(place + "/alerts/check", json=body).status_code == 403
    assert client.post(place + "/alerts", json={"text": "More"}).status_code == 403
    monkeypatch.setattr(settings, "live_alerts", "owner")
    assert header() == "on"
    assert client.get(f"/api/v1/scenes/{theirs.id}/alerts").json()["available"] is False
    monkeypatch.setattr(settings, "anthropic_api_key", None)
    assert header() == "off"
    assert ask.asked == []


def test_another_accounts_camera_is_never_checked_while_it_is_for_the_owner(
    client: TestClient, db: Session, on: None, ask: Fake
) -> None:
    account = Account(principal_id="alerts-customer")
    db.add(account)
    db.flush()
    theirs = Scene(name="Customer", owner_id=account.id)
    db.add(theirs)
    db.flush()
    camera = Sensor(scene_id=theirs.id, name="Door", kind="tapo", simulated=False)
    # Even with an alert left from a time when it was on for everyone.
    db.add_all([camera, SceneAlert(scene_id=theirs.id, text="The door opened")])
    db.commit()
    place = f"/api/v1/scenes/{theirs.id}"
    assert client.get(place + "/sensors").headers["X-Live-Alerts"] == "off"
    body = {"sensorId": str(camera.id), "frames": stills()}
    assert client.post(place + "/alerts/check", json=body).status_code == 403
    assert client.post(place + "/alerts", json={"text": "More"}).status_code == 403
    assert ask.asked == []
    assert db.scalars(select(AlertChecks.checks)).all() == []


def test_a_hit_is_one_event_that_names_its_alert_and_camera(
    client: TestClient, db: Session, room: tuple[str, str], on: None, ask: Fake
) -> None:
    place, camera = room
    door = client.post(place + "/alerts", json={"text": "The door opened"}).json()
    client.post(place + "/alerts", json={"text": "The dog barked"})
    ask.happens = {"The door opened"}
    [hit] = client.post(
        place + "/alerts/check", json={"sensorId": camera, "frames": stills()}
    ).json()
    event = hit["event"]
    assert event["kind"] == "alert" and event["sensorId"] == camera
    assert event["payload"]["alertId"] == door["id"]
    assert event["payload"]["label"] == "The door opened"
    assert datetime.fromisoformat(event["time"]) == T0 + timedelta(seconds=1)
    stored = client.get(place + "/events").json()
    assert [e["id"] for e in stored] == [hit["revision"]["eventId"]]
    # No still is kept anywhere in the event.
    assert STILL not in str(stored)

    # A second camera a moment later saw the same opening; a later one is another.
    again = {"sensorId": camera, "frames": stills(start=2)}
    assert client.post(place + "/alerts/check", json=again).json() == []
    assert ask.asked[-1][0].ago == pytest.approx(1)
    later = {"sensorId": camera, "frames": stills(start=60)}
    assert len(client.post(place + "/alerts/check", json=later).json()) == 1


def test_an_alert_removed_or_reworded_while_the_model_thinks_leaves_no_mark(
    client: TestClient, db: Session, room: tuple[str, str], on: None, ask: Fake
) -> None:
    place, camera = room
    body = {"sensorId": camera, "frames": stills()}
    alert = client.post(place + "/alerts", json={"text": "The door opened"}).json()
    ask.happens = {"The door opened"}
    path = f"{place}/alerts/{alert['id']}"
    ask.meanwhile = lambda: client.patch(path, json={"text": "The gate opened"})
    assert client.post(place + "/alerts/check", json=body).json() == []
    ask.happens = {"The gate opened"}
    ask.meanwhile = lambda: client.delete(path)
    assert client.post(place + "/alerts/check", json=body).json() == []
    assert db.scalars(select(SceneEvent)).all() == []


def test_the_daily_cap_stops_checks_and_the_cameras(
    client: TestClient,
    db: Session,
    room: tuple[str, str],
    on: None,
    ask: Fake,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    place, camera = room
    monkeypatch.setattr(get_settings(), "alerts_daily_checks", 2)
    client.post(place + "/alerts", json={"text": "The door opened"})
    body = {"sensorId": camera, "frames": stills()}
    codes = [client.post(place + "/alerts/check", json=body).status_code for _ in range(4)]
    assert codes == [200, 200, 429, 429]
    assert len(ask.asked) == 2
    assert db.scalars(select(AlertChecks.checks)).all() == [2]
    assert client.get(place + "/sensors").headers["X-Live-Alerts"] == "off"


def test_one_spending_limit_for_all_places_together(
    client: TestClient,
    db: Session,
    room: tuple[str, str],
    on: None,
    ask: Fake,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    place, camera = room
    other = Scene(name="Garage")
    db.add(other)
    db.flush()
    garage = Sensor(scene_id=other.id, name="Garage", kind="tapo", simulated=False)
    db.add(garage)
    db.commit()
    second = f"/api/v1/scenes/{other.id}"
    for path in (place, second):
        client.post(path + "/alerts", json={"text": "The door opened"})
    # Room for one check to set aside its most while the first one's real cost stands.
    monkeypatch.setattr(alert_spend, "cap", lambda _: alert_spend.RESERVE + 600)
    assert client.get(second + "/alerts").json()["pausedUntil"] is None
    body = {"sensorId": camera, "frames": stills()}
    assert client.post(place + "/alerts/check", json=body).status_code == 200
    assert db.scalars(select(AlertSpend.micros)).all() == [600]
    body["sensorId"] = str(garage.id)
    assert client.post(second + "/alerts/check", json=body).status_code == 200
    # The two cost 1,200: a third could pass the limit, in either place.
    assert client.post(second + "/alerts/check", json=body).status_code == 429
    assert len(ask.asked) == 2
    for path in (place, second):
        assert client.get(path + "/sensors").headers["X-Live-Alerts"] == "off"
        until = datetime.fromisoformat(client.get(path + "/alerts").json()["pausedUntil"])
        assert until == alert_spend.renews(datetime.now(UTC))
    # A refused check is not one of the place's day either.
    assert sorted(db.scalars(select(AlertChecks.checks))) == [1, 1]


def test_a_failed_check_counts_as_the_most_it_could_have_cost(
    client: TestClient, db: Session, room: tuple[str, str], on: None, ask: Fake
) -> None:
    place, camera = room
    client.post(place + "/alerts", json={"text": "The door opened"})

    def fail() -> None:
        raise alerts.CheckError

    ask.meanwhile = fail
    body = {"sensorId": camera, "frames": stills()}
    assert client.post(place + "/alerts/check", json=body).status_code == 503
    assert db.scalars(select(AlertSpend.micros)).all() == [alert_spend.RESERVE]


def test_a_model_without_a_price_is_never_free() -> None:
    assert alert_spend.cost("claude-next", 1000, 0) == 10_000


def test_only_the_check_can_mark_an_alert(client: TestClient, room: tuple[str, str]) -> None:
    place, _ = room
    event = {"kind": "alert", "elementRefs": [], "payload": {}, "time": T0.isoformat()}
    made = client.post(place + "/versions/batch", json=[{"op": "event", "event": event}])
    assert made.status_code == 422


FRAMES = [s.AlertFrame.model_validate(f) for f in stills()]
WANTED = [alerts.Wanted(uuid.uuid4(), "The door opened", 12.4), alerts.Wanted(uuid.uuid4(), "Mail")]


def asked(**answer: Any) -> tuple[alerts.Checker, Mock]:
    client = Mock()
    client.messages.parse.return_value = SimpleNamespace(
        **{
            "stop_reason": "end_turn",
            "parsed_output": alerts.ModelHits(hits=[]),
            "usage": SimpleNamespace(input_tokens=5000, output_tokens=200),
            **answer,
        }
    )
    return alerts.Checker(get_settings(), client), client.messages.parse


def test_the_question_has_the_stills_in_order_and_every_alert() -> None:
    check, parse = asked()
    # 5,000 tokens in at $0.10 and 200 out at $0.50 per million: $0.0006.
    assert check.check(WANTED, FRAMES) == alerts.Answer([], 600)
    call = parse.call_args.kwargs
    assert call["model"] == "claude-haiku-5-5"
    parts = call["messages"][0]["content"]
    assert [p["type"] for p in parts] == ["text", "image"] * 3 + ["text"]
    assert [p["text"] for p in parts[:6:2]] == [
        "Still 1, 0.0 s",
        "Still 2, 1.0 s",
        "Still 3, 2.0 s",
    ]
    assert parts[1]["source"]["data"] == STILL
    assert parts[-1]["text"] == (
        "Alerts:\n1. The door opened (already marked 12 s before still 1)\n2. Mail"
    )


def test_made_up_numbers_and_repeats_are_not_hits() -> None:
    pairs = [(2, 3), (2, 1), (0, 1), (3, 1), (1, 9)]
    hits = alerts.ModelHits(hits=[alerts.ModelHit(alert=a, still=f) for a, f in pairs])
    check, _ = asked(parsed_output=hits)
    assert check.check(WANTED, FRAMES).hits == [(WANTED[1], FRAMES[2].at)]


@pytest.mark.parametrize("reason", ["refusal", "max_tokens"])
def test_no_whole_answer_is_no_answer(reason: str) -> None:
    check, _ = asked(stop_reason=reason, parsed_output=None)
    with pytest.raises(alerts.CheckError):
        check.check(WANTED, FRAMES)


def test_a_model_that_cannot_be_reached_answers_503(
    client: TestClient, room: tuple[str, str], on: None
) -> None:
    place, camera = room
    check, parse = asked()
    parse.side_effect = anthropic.APIConnectionError(request=httpx2.Request("POST", "http://x"))
    client.app.dependency_overrides[checker] = lambda: check  # type: ignore[attr-defined]
    client.post(place + "/alerts", json={"text": "The door opened"})
    body = {"sensorId": camera, "frames": stills()}
    try:
        assert client.post(place + "/alerts/check", json=body).status_code == 503
        body["frames"] = [{**f, "jpegBase64": "bm90IGpwZWc="} for f in stills()]
        assert client.post(place + "/alerts/check", json=body).status_code == 422
    finally:
        client.app.dependency_overrides.pop(checker)  # type: ignore[attr-defined]
