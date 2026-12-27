"""Reports (`/api/v1/reports`): the open /report form, and the list the admin console reads."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.report import Report
from app.services.ratelimit import REPORTS
from tests.test_scan_requests import WRITE, Clock, make_client

URL = "/api/v1/reports"
AUTH = {"Authorization": f"Bearer {WRITE}"}


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def client(db: Session, clock: Clock) -> Iterator[TestClient]:
    with make_client(db, clock) as made:
        yield made


def stored(db: Session) -> list[Report]:
    return list(db.scalars(select(Report)))


def test_anyone_reports_and_only_the_write_token_reads(client: TestClient) -> None:
    first = client.post(URL, json={"place": " Old barn ", "reason": "My house\nis in it"})
    assert first.status_code == 202 and first.json() == {"status": "received"}
    sent = {"place": "", "reason": "Broken", "email": " ada@example.com "}
    assert client.post(URL, json=sent).status_code == 202

    assert client.get(URL).status_code == 401
    listed = client.get(URL, headers=AUTH)
    assert listed.headers["cache-control"] == "private, no-store"
    # Both rows share the test transaction's clock, so their order is tested below.
    assert {(r["place"], r["reason"], r["email"]) for r in listed.json()} == {
        ("", "Broken", "ada@example.com"),
        ("Old barn", "My house\nis in it", None),
    }


def test_the_newest_report_is_listed_first(client: TestClient, db: Session) -> None:
    for day in (2, 3, 1):
        db.add(Report(reason=str(day), created_at=datetime(2026, 12, day, tzinfo=UTC)))
    db.commit()
    listed = client.get(URL, headers=AUTH, params={"limit": 2}).json()
    assert [r["reason"] for r in listed] == ["3", "2"]


def test_the_list_is_closed_with_no_token_configured(db: Session, clock: Clock) -> None:
    with make_client(db, clock, api_write_token=None, fly_app_name=None) as open_client:
        assert open_client.get(URL).status_code == 403


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"reason": "  "},
        {"reason": "x" * 2_001},
        {"reason": "a\x00b"},
        {"reason": "x", "place": "p" * 201},
        {"reason": "x", "email": "not an email"},
    ],
)
def test_a_malformed_report_is_refused(
    client: TestClient, db: Session, bad: dict[str, str]
) -> None:
    assert client.post(URL, json=bad).status_code == 422
    assert stored(db) == []


def test_a_bot_is_answered_like_anyone_and_dropped(client: TestClient, db: Session) -> None:
    answer = client.post(URL, json={"reason": "buy", "website": "http://spam.example"})
    assert (answer.status_code, answer.json()) == (202, {"status": "received"})
    assert stored(db) == []


def test_a_flood_is_limited_per_client(client: TestClient, clock: Clock) -> None:
    def send(ip: str) -> int:
        return client.post(URL, json={"reason": "x"}, headers={"Fly-Client-IP": ip}).status_code

    assert [send("192.0.2.1") for _ in range(REPORTS.burst + 1)] == [202] * REPORTS.burst + [429]
    assert send("192.0.2.2") == 202
    clock.now += 60 / REPORTS.per_minute
    assert send("192.0.2.1") == 202


def test_the_day_is_capped_across_clients(db: Session, clock: Clock) -> None:
    with make_client(db, clock, reports_daily_cap=1) as capped:
        assert capped.post(URL, json={"reason": "one"}).status_code == 202
        full = capped.post(URL, json={"reason": "two"})
        assert full.status_code == 503 and full.headers["retry-after"]
    assert len(stored(db)) == 1


def test_a_large_body_is_refused_and_the_longest_reason_fits(client: TestClient) -> None:
    assert client.post(URL, json={"reason": "x" * 40_000}).status_code == 413
    assert client.post(URL, json={"reason": "\U0001f600" * 2_000}).status_code == 202
