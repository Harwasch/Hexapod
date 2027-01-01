import json
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import _db
from app.api.v1 import drone, drone_board
from app.config import get_settings
from app.models.base import utcnow
from tests.test_drone import create, frame
from tests.test_drone import live as live
from tests.test_places import ROOT
from tests.test_scan_lockdown import World
from tests.test_scan_lockdown import locked as locked
from tests.test_scan_lockdown import rooms as rooms
from tests.test_scan_lockdown import world as world

FOUND = dict(
    id="barn",
    name="Barn",
    source="found",
    error=0.15,
    floor=1,
    ceiling=3,
    outline=[[1, 0], [2, 0], [2, 1], [1, 1]],
)
YES = dict(leg=0, questionId="question-1", shown=FOUND, choice="scan")


@pytest.fixture
def unpublished(
    client: TestClient, live: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> tuple[str, dict[str, Any]]:
    path, sid = live
    now = utcnow()
    monkeypatch.setattr(drone, "utcnow", lambda: now)
    monkeypatch.setattr(drone_board, "utcnow", lambda: now)
    made = client.post(path + "/versions", json=frame(sid, capturedMs=int(now.timestamp() * 1000)))
    assert made.is_success, made.text
    location = path.removesuffix("/drone")
    scan = client.get(location + "/snapshot").json()["scans"][0]["id"]
    url = f"{location}/mission/{scan}"
    assert client.get(url).json()["areas"] is None
    area = FOUND | dict(
        id="plot", source="parcel", floor=0, ceiling=8, outline=[[-4, -4], [4, -4], [4, 4], [-4, 4]]
    )
    info = dict(
        leg=0,
        sequence=1,
        scan=[area | dict(id="shed", source="spin", outline=[[-1, 0], [0, 1], [-1, 1]])],
        mayFly=[area],
        avoid=[],
        done=[],
        found=[FOUND],
        question=dict(
            id="question-1",
            target="barn",
            batteryPercent=4,
            expiresAt=(now + timedelta(seconds=30)).isoformat(),
        ),
    )
    return url, info


@pytest.fixture
def board(
    client: TestClient, unpublished: tuple[str, dict[str, Any]]
) -> tuple[str, dict[str, Any]]:
    url, info = unpublished
    result = client.put(url, json=info)
    assert result.is_success, result.text
    return url, info


@pytest.mark.parametrize("edge,asked", [(1.5, True), (1, True), (0.99, False)])
def test_only_ask_about_connected_ground(
    client: TestClient, unpublished: tuple[str, dict[str, Any]], edge: float, asked: bool
) -> None:
    url, info = unpublished
    allowed = info["mayFly"][0] | dict(
        source="spin", outline=[[-3, -3], [edge, -3], [edge, 3], [-3, 3]]
    )
    result = client.put(url, json=info | dict(mayFly=[allowed]))
    assert result.is_success, result.text
    areas = client.get(url).json()["areas"]
    assert bool(areas["question"]) == asked
    assert areas["mayFly"] == [allowed]
    assert areas["found"] == [FOUND]


def test_invalid_question_does_not_lose_map(
    client: TestClient, unpublished: tuple[str, dict[str, Any]]
) -> None:
    url, info = unpublished
    outside = info["scan"][0] | dict(source="parcel")
    edits: list[dict[str, Any]] = [
        dict(avoid=[FOUND | dict(id="wire")]),
        dict(found=[]),
        dict(found=[FOUND | dict(ceiling=8)]),
        dict(heightLimit=2.99),
        dict(found=[FOUND | dict(ceiling=None, floor=None)]),
        dict(found=[FOUND | dict(outline=[[1, 0], [4, 0], [3, 1]])]),
        dict(scan=[outside], mayFly=[info["mayFly"][0] | dict(source="spin")]),
        dict(question={"id": "broken"}),
    ]
    for change in edits:
        value = drone_board.DroneMap.model_validate(info | change)
        assert value.question is None
    expired = info["question"] | dict(expiresAt="2020-01-01T00:00:00Z")
    result = client.put(url, json=info | dict(question=expired))
    assert result.is_success and result.json()["areas"]["question"] is None
    assert client.get(url).json()["areas"]["scan"] == info["scan"]


def browser(client: TestClient, url: str) -> dict[str, Any]:
    result = client.get(url)
    assert "question-1" not in result.text
    return YES | dict(questionId=result.json()["areas"]["question"]["id"])


@pytest.mark.parametrize("phone", [False, True])
def test_atomic_first_answer(
    phone: bool,
    board: tuple[str, dict[str, Any]],
    client: TestClient,
    sessions: sessionmaker[Session],
) -> None:
    url, info = board
    web = browser(client, url)
    barrier = Barrier(2)

    def separate() -> Iterator[Session]:
        with sessions() as db:
            yield db

    cast(FastAPI, client.app).dependency_overrides[_db] = separate

    def press(choice: str) -> dict[str, Any]:
        barrier.wait(timeout=10)
        value = YES if phone and choice == "notNow" else web
        response = client.post(url + "/answer", json=value | dict(choice=choice))
        assert response.is_success, response.text
        return cast(dict[str, Any], response.json())

    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(press, ["scan", "notNow"])
    if phone:
        assert b["won"] and b["phoneDecided"]
        assert not a["won"] or not a["phoneDecided"]
    else:
        assert a["won"] != b["won"]
        assert a["answer"] == b["answer"]
    expected = "notNow" if phone or b["won"] else "scan"
    repeat = client.post(url + "/answer", json=web).json()
    assert repeat == dict(won=False, answer=web | dict(choice=expected), phoneDecided=phone)
    assert client.put(url, json=info).json()["answer"] == YES | dict(choice=expected)
    result = client.get(url)
    assert result.headers["cache-control"] == "no-store"
    assert "question-1" not in result.text
    assert result.json()["answer"] == repeat["answer"]
    assert result.json()["pictureVersion"] == 1
    assert len(result.json()["areas"]["scan"]) == 1
    assert "question-1" not in client.get(url.split("/mission/")[0] + "/snapshot").text


@pytest.mark.parametrize("web_first", [False, True])
def test_only_the_phone_decides(
    client: TestClient, board: tuple[str, dict[str, Any]], web_first: bool
) -> None:
    url, info = board
    web = browser(client, url) | dict(choice="dontAsk")
    endpoint = url + "/answer"
    for headers in [{"Origin": "https://place.local"}, {"Sec-Fetch-Site": "same-origin"}]:
        assert client.post(endpoint, json=YES, headers=headers).status_code == 409
        assert client.put(url, json=info, headers=headers).status_code == 409
    assert client.post(endpoint, json=web | dict(phoneDecided=True)).status_code == 422
    if web_first:
        sent = client.post(endpoint, json=web)
        assert "question-1" not in sent.text
        assert sent.json() == dict(answer=web, won=True, phoneDecided=False)
        assert not client.get(url).json()["muted"]
        assert client.put(url, json=info).json()["answer"] == YES | dict(choice="dontAsk")
    assert client.post(endpoint, json=YES).json() == dict(answer=YES, won=True, phoneDecided=True)
    for value in (web, YES | dict(choice="notNow")):
        receipt = client.post(endpoint, json=value).json()
        assert not receipt["won"] and receipt["phoneDecided"]
        assert receipt["answer"] == value | dict(choice="scan")
    assert client.put(url, json=info).json()["answer"] == YES
    result = client.get(url)
    assert "question-1" not in result.text
    assert result.json()["phoneDecided"] and not result.json()["muted"]
    assert result.json()["areas"]["mayFly"] == info["mayFly"]


def test_expired_while_disconnected(
    client: TestClient, board: tuple[str, dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    url, info = board
    web = browser(client, url)
    now = datetime.fromisoformat(info["question"]["expiresAt"]) + timedelta(seconds=1)
    monkeypatch.setattr(drone_board, "utcnow", lambda: now)
    assert client.post(url + "/answer", json=web).status_code == 409
    assert client.post(url + "/answer", json=YES).json()["phoneDecided"]
    assert client.get(url).json()["answer"] == web


def test_exact_outline_only(client: TestClient, board: tuple[str, dict[str, Any]]) -> None:
    url, info = board
    edits: list[dict[str, Any]] = [
        dict(id="wrong"),
        dict(error=0.12),
        dict(name="Different"),
        dict(source="plan"),
        dict(outline=[[1, 0], [2, 0], [1, 1]]),
        dict(floor=0, ceiling=5),
    ]
    for change in edits:
        assert (
            client.post(url + "/answer", json=YES | dict(shown=FOUND | change)).status_code == 409
        )
    edits = [dict(leg=1), dict(questionId="old")]
    for change in edits:
        assert client.post(url + "/answer", json=YES | change).status_code == 409
    assert client.post(url + "/answer", json=YES | dict(confirmedAt=99)).status_code == 422
    raw = json.dumps(YES | dict(shown=FOUND | dict(error=float("nan"))))
    assert (
        client.post(
            url + "/answer", content=raw, headers={"content-type": "application/json"}
        ).status_code
        == 422
    )
    assert client.put(url, content=b" " * 1_000_001).status_code == 413
    assert client.put(url, json=info | dict(sequence=0)).status_code == 409
    edits = [dict(done=["barn"]), dict(found=[FOUND, FOUND])]
    for change in edits:
        assert client.put(url, json=info | change).status_code == 422
    assert client.get(url).json()["answer"] is None
    assert client.post(url + "/answer", json=YES).json()["won"]
    assert len(client.get(url).json()["areas"]["scan"]) == 1


def test_time_and_battery(
    client: TestClient,
    board: tuple[str, dict[str, Any]],
    live: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url, info = board
    web = browser(client, url)
    assert client.post(url + "/answer", json=web).json()["won"]
    path, sid = live
    now = datetime.fromisoformat(info["question"]["expiresAt"]) - timedelta(seconds=30)
    monkeypatch.setattr(drone_board, "utcnow", lambda: now)
    monkeypatch.setattr(drone, "utcnow", lambda: now)
    now += timedelta(seconds=1)
    assert client.post(
        path + "/versions",
        json=frame(sid, sequence=2, deviceMs=6000, capturedMs=int(now.timestamp() * 1000)),
    ).is_success
    changed = client.put(url, json=info | dict(sequence=2, found=[FOUND | dict(error=0.001)]))
    assert changed.is_success and changed.json()["areas"]["question"] is None
    assert client.get(url).json()["areas"]["found"][0]["error"] == 0.001
    now += timedelta(seconds=3)
    assert client.post(url + "/answer", json=web).status_code == 409
    wrong = YES | dict(shown=FOUND | dict(error=0.001))
    assert client.post(url + "/answer", json=wrong).status_code == 409
    assert client.post(url + "/answer", json=YES | dict(choice="notNow")).json()["phoneDecided"]
    assert client.get(url).json()["answer"] == web | dict(choice="notNow")
    now += timedelta(seconds=26)

    def post(n: int, leg: int) -> None:
        row = frame(
            sid, sequence=n, deviceMs=n * 5000, leg=leg, capturedMs=int(now.timestamp() * 1000)
        )
        assert client.post(path + "/versions", json=row).is_success

    post(3, 0)
    assert client.post(url + "/answer", json=web).status_code == 409
    new = info["question"] | dict(id="second", expiresAt=(now + timedelta(seconds=30)).isoformat())
    assert (
        client.put(url, json=info | dict(sequence=3, question=new)).json()["areas"]["question"]
        is None
    )
    now += timedelta(seconds=31)
    post(4, 0)
    new.update(expiresAt=(now + timedelta(seconds=30)).isoformat())
    assert client.put(url, json=info | dict(sequence=4, question=new)).is_success
    muted = YES | dict(questionId="second", choice="dontAsk")
    assert client.post(url + "/answer", json=muted).json()["won"]
    assert client.get(url).json()["muted"]
    now += timedelta(seconds=62)
    post(5, 0)
    new.update(id="third", expiresAt=(now + timedelta(seconds=30)).isoformat())
    assert (
        client.put(url, json=info | dict(sequence=5, question=new)).json()["areas"]["question"]
        is None
    )
    now += timedelta(seconds=2)
    post(6, 1)
    assert client.post(url + "/answer", json=muted).status_code == 409
    result = client.put(url, json=info | dict(sequence=6, leg=1, question=new))
    assert result.is_success and not result.json()["muted"]


def test_not_a_guest_path(
    locked: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "drone_scans", "on")
    start = create() | dict(simulated=False, spinScanId=world.scan)
    assert locked.post(f"{ROOT}/{world.place}/drone", json=start, headers=world.alice).is_success
    url = f"{ROOT}/{world.place}/mission/{start['scanId']}"
    assert locked.get(url, headers=world.alice).is_success
    assert locked.get(url, headers=world.bob).status_code == 404
    assert locked.post(url + "/answer", headers=world.bob, json=YES).status_code == 404
    assert locked.get(url).status_code == 401
    monkeypatch.setattr(get_settings(), "drone_scans", "off")
    assert locked.post(url + "/answer", headers=world.alice, json={}).status_code == 404


def test_opening_photo_and_phone_report(
    client: TestClient, unpublished: tuple[str, dict[str, Any]]
) -> None:
    url, info = unpublished
    q = info["question"] | dict(opening="door", pictureMs=5000)
    published = client.put(url, json=info | dict(question=q))
    assert published.is_success, published.text
    web = browser(client, url)
    endpoint = url + "/answer"
    assert client.post(endpoint, json=web).status_code == 409
    assert client.post(endpoint, json=web | dict(pictureMs=5001)).status_code == 409
    web.update(pictureMs=5000)
    yes = YES | dict(pictureMs=5000)
    report = yes | dict(passage="cantFit")
    assert client.post(endpoint, json=report).status_code == 409
    assert client.post(endpoint, json=web).json()["won"]
    assert client.get(url).json()["openings"] == []
    assert client.post(endpoint, json=YES).status_code == 409
    assert client.post(endpoint, json=yes).json()["phoneDecided"]
    assert client.get(url).json()["openings"][0]["state"] == "waiting"
    assert client.post(endpoint, json=web | dict(passage="entered")).status_code == 409
    assert (
        client.post(endpoint, json=report, headers={"origin": "https://example.org"}).status_code
        == 409
    )
    assert client.post(endpoint, json=report | dict(pictureMs=6000)).status_code == 409
    assert client.post(endpoint, json=report).json()["won"]
    assert not client.post(endpoint, json=report).json()["won"]
    assert client.post(endpoint, json=report | dict(passage="entered")).status_code == 409
    result = client.get(url)
    assert "question-1" not in result.text
    assert result.json()["openings"] == [
        dict(target="barn", name="Barn", opening="door", state="cantFit")
    ]
    assert result.json()["areas"]["mayFly"] == info["mayFly"]


@pytest.mark.parametrize("ms", [None, 4999, 5001])
def test_never_substitute_another_picture(
    client: TestClient, unpublished: tuple[str, dict[str, Any]], ms: int | None
) -> None:
    url, info = unpublished
    q = info["question"] | dict(opening="gate", pictureMs=ms)
    reply = client.put(url, json=info | dict(question=q))
    assert reply.is_success and reply.json()["areas"]["question"] is None


def test_no_door_yes_after_landing_or_expiry(
    client: TestClient,
    unpublished: tuple[str, dict[str, Any]],
    live: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url, info = unpublished
    path, sid = live
    q = info["question"] | dict(opening="land", pictureMs=5000)
    assert client.put(url, json=info | dict(question=q)).is_success
    web = browser(client, url) | dict(pictureMs=5000)
    now = datetime.fromisoformat(q["expiresAt"]) - timedelta(seconds=29)
    monkeypatch.setattr(drone_board, "utcnow", lambda: now)
    monkeypatch.setattr(drone, "utcnow", lambda: now)
    assert client.post(
        path + "/versions",
        json=frame(
            sid, sequence=2, deviceMs=6000, flight="landing", capturedMs=int(now.timestamp() * 1000)
        ),
    ).is_success
    for tap in [web, YES | dict(pictureMs=5000)]:
        assert client.post(url + "/answer", json=tap).status_code == 409
    assert not client.get(url).json()["openings"]


def test_opening_deadline_and_no_nagging(
    client: TestClient,
    unpublished: tuple[str, dict[str, Any]],
    live: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url, info = unpublished
    path, sid = live
    q = info["question"] | dict(opening="door", pictureMs=5000)
    assert client.put(url, json=info | dict(question=q)).is_success
    now = datetime.fromisoformat(q["expiresAt"])
    monkeypatch.setattr(drone_board, "utcnow", lambda: now)
    monkeypatch.setattr(drone, "utcnow", lambda: now)

    def post(seq: int) -> None:
        assert client.post(
            path + "/versions",
            json=frame(
                sid, sequence=seq, deviceMs=seq * 5000, capturedMs=int(now.timestamp() * 1000)
            ),
        ).is_success

    post(2)
    assert client.post(url + "/answer", json=YES | dict(pictureMs=5000)).status_code == 409
    assert client.put(url, json=info | dict(sequence=2, question=None)).is_success
    now += timedelta(seconds=31)
    post(3)
    retry = q | dict(
        id="another", pictureMs=15000, expiresAt=(now + timedelta(seconds=26)).isoformat()
    )
    reply = client.put(url, json=info | dict(sequence=3, question=retry))
    assert reply.is_success and reply.json()["areas"]["question"] is None
    assert not client.get(url).json()["openings"]


def test_reporting_a_does_not_answer_b(
    client: TestClient,
    unpublished: tuple[str, dict[str, Any]],
    live: tuple[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url, info = unpublished
    path, sid = live
    first = info["question"] | dict(opening="door", pictureMs=5000)
    assert client.put(url, json=info | dict(question=first)).is_success
    yes = YES | dict(pictureMs=5000)
    assert client.post(url + "/answer", json=yes).json()["phoneDecided"]
    now = datetime.fromisoformat(first["expiresAt"]) + timedelta(seconds=31)
    monkeypatch.setattr(drone_board, "utcnow", lambda: now)
    monkeypatch.setattr(drone, "utcnow", lambda: now)
    assert client.post(
        path + "/versions",
        json=frame(sid, sequence=2, deviceMs=66000, capturedMs=int(now.timestamp() * 1000)),
    ).is_success
    other = FOUND | dict(id="B", name="Hall", outline=[[-1, 0], [0, 0], [0, 1], [-1, 1]])
    second = first | dict(
        id="question-2",
        target="B",
        pictureMs=66000,
        expiresAt=(now + timedelta(seconds=30)).isoformat(),
    )
    assert client.put(url, json=info | dict(sequence=2, found=[other], question=second)).is_success
    assert client.post(url + "/answer", json=yes).status_code == 409
    assert client.post(url + "/answer", json=yes | dict(passage="entered")).json()["won"]
    current = client.get(url).json()
    assert current["areas"]["question"]["target"] == "B"
    assert current["answer"] is None
    assert current["openings"][0]["state"] == "entered"
