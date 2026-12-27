from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.base import utcnow
from app.models.scene import BrowserSession, Sensor
from app.services import browser_pairing
from app.services.errors import GoneError
from app.services.keyframes import READ_FIX_MARK
from tests.test_keyframes import video_revision
from tests.test_phone_app_access import ADMIN, PHONE
from tests.test_place_pairing import REDEEM, pair, phone
from tests.test_place_pairing import keys as keys
from tests.test_places import ROOT
from tests.test_places import rooms as rooms

PATH = "/api/v1/places/pairing/browser"


def create(client: TestClient) -> dict[str, Any]:
    response = client.post(
        PATH, headers={"User-Agent": "Mozilla (Macintosh) Chrome/120 Safari/605"}
    )
    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "no-store"
    result: dict[str, Any] = response.json()
    assert set(result) == {"code", "qrSvg", "expiresAt", "pollToken"}
    assert result["qrSvg"].startswith("<svg") and result["pollToken"] not in result["qrSvg"]
    return result


def paired(client: TestClient) -> tuple[dict[str, str], str]:
    owner = phone()
    place = pair(client)
    assert client.post(REDEEM, headers=owner, json={"code": place["code"]}).status_code == 200
    return owner, place["placeId"]


def sign_in(client: TestClient, owner: dict[str, str]) -> dict[str, str]:
    challenge = create(client)
    assert (
        client.post(PATH + "/approve", headers=owner, json={"code": challenge["code"]}).status_code
        == 204
    )
    token = client.post(PATH + "/poll", json={"pollToken": challenge["pollToken"]}).json()["token"]
    return {"Authorization": "Bearer " + token}


def test_exchange_single_use_and_revoke(keys: TestClient, db: Session) -> None:
    owner, place = paired(keys)
    start = utcnow()
    challenge = create(keys)
    row = db.scalars(select(BrowserSession)).one()
    assert start + timedelta(minutes=2) <= row.expires_at <= utcnow() + timedelta(minutes=2)
    code = {"code": challenge["code"]}
    poll = {"pollToken": challenge["pollToken"]}
    assert challenge["pollToken"] != row.poll_hash and row.code_hash != challenge["code"]
    assert keys.post(PATH + "/poll", json=poll).status_code == 202
    details = keys.post(PATH + "/details", headers=owner, json=code)
    assert details.json() == {"label": "Chrome · Mac"}
    assert keys.post(PATH + "/approve", headers=owner, json=code).status_code == 204
    assert keys.post(PATH + "/approve", headers=owner, json=code).status_code == 410
    assert keys.post(PATH + "/poll", json={"pollToken": challenge["code"]}).status_code == 410
    result = keys.post(PATH + "/poll", json=poll)
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    token = result.json()["token"]
    db.refresh(row)
    assert row.token_hash and row.token_hash != token and row.poll_hash is row.code_hash is None
    assert keys.post(PATH + "/poll", json=poll).status_code == 410
    browser = {"Authorization": "Bearer " + token}
    assert keys.get(f"{ROOT}/{place}/snapshot", headers=browser).status_code == 200
    records = keys.get(PATH, headers=owner).json()
    assert records == keys.get(PATH, headers=ADMIN).json()
    assert len(records) == 1 and set(records[0]) == {"id", "label", "issuedAt"}
    assert keys.get(PATH, headers=browser).status_code == 401
    assert keys.delete(PATH + "/" + records[0]["id"], headers=browser).status_code == 401
    assert keys.delete(PATH + "/" + records[0]["id"], headers=owner).status_code == 204
    assert keys.get(ROOT, headers=browser).status_code == 401
    assert keys.get(f"{ROOT}/{place}/snapshot", headers=browser).status_code == 401


@pytest.mark.parametrize("approved", [True, False])
def test_timeout_even_after_approval(keys: TestClient, db: Session, approved: bool) -> None:
    owner, _ = paired(keys)
    value = create(keys)
    if approved:
        assert (
            keys.post(PATH + "/approve", headers=owner, json={"code": value["code"]}).status_code
            == 204
        )
    row = db.scalars(select(BrowserSession)).one()
    row.expires_at = utcnow()
    db.commit()
    assert (
        keys.post(PATH + "/approve", headers=owner, json={"code": value["code"]}).status_code == 410
    )
    assert keys.post(PATH + "/poll", json={"pollToken": value["pollToken"]}).status_code == 410


def test_wrong_phone_and_write_key_do_not_spend_code(keys: TestClient) -> None:
    owner, _ = paired(keys)
    code = {"code": create(keys)["code"]}
    for bad in ({}, ADMIN, PHONE, phone(), {**owner, "Authorization": "Bearer invalid"}):
        assert keys.post(PATH + "/approve", headers=bad, json=code).status_code == 401
    assert keys.post(PATH + "/approve", headers=owner, json=code).status_code == 204


def test_installation_scope_and_viewer_grants(keys: TestClient) -> None:
    owner, place = paired(keys)
    other, foreign = paired(keys)
    private = keys.post(ROOT, json={"name": "Private"}, headers=ADMIN).json()["id"]
    browser = sign_in(keys, owner)
    path = f"{ROOT}/{place}"
    assert [row["id"] for row in keys.get(ROOT, headers=browser).json()] == [place]
    assert keys.get(PATH, headers=other).json() == []
    session = keys.get(PATH, headers=owner).json()[0]["id"]
    assert keys.delete(PATH + "/" + session, headers=other).status_code == 404
    assert keys.post(path + "/token", json={"role": "viewer"}, headers=browser).status_code == 200
    for role in ("sensor", "worker"):
        assert keys.post(path + "/token", json={"role": role}, headers=browser).status_code == 401
    for target in (foreign, private):
        for suffix in ("", "/snapshot", "/sensors", "/lod", "/library"):
            assert keys.get(f"{ROOT}/{target}" + suffix, headers=browser).status_code == 404
        assert (
            keys.patch(
                f"{ROOT}/{target}", headers=browser, json={"keepImproving": True}
            ).status_code
            == 404
        )
    assert keys.delete(path, headers=browser).status_code == 401
    assert keys.post(ROOT, headers=browser, json={"name": "No"}).status_code == 401
    assert (
        keys.post("/api/v1/places/pairing", headers=browser, json={"name": "No"}).status_code == 401
    )
    assert keys.post("/api/v1/phone/check", headers=browser).status_code == 401
    # A second phone may scan at the same place. Its scan cannot be built by this browser.
    for device in (other, owner):
        scan = str(uuid4())
        assert (
            keys.post(
                ROOT + "/phone",
                headers=device,
                json={"name": "Room", "scanId": scan, "placeId": place},
            ).status_code
            == 201
        )
        assert keys.post(ROOT + "/phone/" + scan + "/stop", headers=device).status_code == 200
        result = keys.post(
            path + "/build",
            headers={**browser, "X-Hex-Phone-Instance": device["X-Hex-Phone-Instance"]},
            json={"scanId": scan, "quality": "fast", "keepImproving": False},
        )
        assert result.status_code == (200 if device == owner else 404)
    assert keys.delete(PATH + "/" + session, headers=ADMIN).status_code == 204
    assert keys.post(path + "/token", json={"role": "viewer"}, headers=browser).status_code == 401


def test_browser_cannot_operate_modeling(keys: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    owner, place = paired(keys)
    browser = sign_in(keys, owner)
    agent = f"{ROOT}/{place}/agent"
    for path in ("", "/enabled"):
        assert keys.get(agent + path, headers=browser).status_code == 401
    # Even a development server with open anonymous writes must scope an explicit bearer.
    for token in (get_settings().api_write_token, None):
        monkeypatch.setattr(get_settings(), "api_write_token", token)
        for space in (" ", "  "):
            headers = {"Authorization": browser["Authorization"].replace(" ", space)}
            assert (
                keys.put(agent + "/enabled", json={"enabled": False}, headers=headers).status_code
                == 401
            )
            for path in ("tasks", "claim", "steps", "versions", "rollback/1"):
                assert keys.post(f"{agent}/{path}", headers=headers, json={}).status_code == 401


def test_corrected_previews_stay_scoped_after_cache_warmup(keys: TestClient) -> None:
    owner, place = paired(keys)
    other, _ = paired(keys)
    browser = sign_in(keys, owner)
    foreign = sign_in(keys, other)
    path = f"{ROOT}/{place}"
    version = keys.post(path + "/versions", headers=ADMIN, json=video_revision()).json()["version"]
    for suffix in (f"previews/{version}", f"previews/{version}?max=320", f"thumbnail/{version}"):
        url = f"{path}/{suffix}"
        response = keys.get(url, headers=browser)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "private, no-store"
        if suffix.startswith("previews"):
            assert READ_FIX_MARK in response.content
        assert keys.get(url, headers=foreign).status_code == 404


def test_browser_creation_and_poll_limits(keys: TestClient) -> None:
    for _ in range(5):
        create(keys)
    assert keys.post(PATH).status_code == 429
    for _ in range(10):
        assert keys.post(PATH + "/poll", json={"pollToken": "unknown"}).status_code == 410
    assert keys.post(PATH + "/poll", json={"pollToken": "unknown"}).status_code == 429


def test_place_preference_survives_before_choice(keys: TestClient) -> None:
    owner, place = paired(keys)
    browser = sign_in(keys, owner)
    path = ROOT + "/" + place
    assert keys.patch(path, headers=browser, json={"keepImproving": True}).status_code == 200
    assert keys.get(path + "/snapshot", headers=ADMIN).json()["scene"]["keepImproving"]
    assert keys.get(path, headers=ADMIN).json()["quality"] is None
    assert (
        keys.patch(
            path, headers=browser, json={"quality": "max", "keepImproving": False}
        ).status_code
        == 422
    )
    assert (
        keys.patch(
            "/api/v1/places/" + place, headers=ADMIN, json={"keepImproving": False}
        ).status_code
        == 200
    )
    assert not keys.get(path, headers=browser).json()["keepImproving"]


def test_poll_has_only_one_winner(keys: TestClient, engine: Engine) -> None:
    owner, _ = paired(keys)
    value = create(keys)
    assert (
        keys.post(PATH + "/approve", headers=owner, json={"code": value["code"]}).status_code == 204
    )
    race = Barrier(2)

    def collect(_: int) -> bool:
        with Session(engine) as db:
            race.wait()
            try:
                token = browser_pairing.collect(db, value["pollToken"])
            except GoneError:
                return False
            db.commit()
            return token is not None

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(collect, range(2))) == [False, True]


def test_new_phone_places_follow_the_installation_but_joining_by_id_grants_nothing(
    keys: TestClient,
) -> None:
    owner, place = paired(keys)
    browser = sign_in(keys, owner)
    foreign = pair(keys)["placeId"]

    def start(**kwargs: str) -> str:
        response = keys.post(
            ROOT + "/phone", headers=owner, json={"scanId": str(uuid4()), "name": "Hall", **kwargs}
        )
        assert response.status_code == 201
        result: str = response.json()["sceneId"]
        return result

    new = start()
    assert start(placeId=foreign) == foreign
    assert keys.get(f"{ROOT}/{new}/snapshot", headers=browser).status_code == 200
    assert keys.get(f"{ROOT}/{foreign}/snapshot", headers=browser).status_code == 404
    assert keys.delete(f"{ROOT}/{place}", headers=ADMIN).status_code == 204
    assert keys.get(ROOT, headers=browser).status_code == 401


def test_browser_reads_progress_and_asks_make_it_better_only_for_its_scans(
    keys: TestClient,
) -> None:
    owner, place = paired(keys)
    other, _ = paired(keys)
    browser = sign_in(keys, owner)
    path = f"{ROOT}/{place}"
    codes = {}
    for name, device in (("own", owner), ("other", other)):
        scan = str(uuid4())
        keys.post(
            ROOT + "/phone",
            headers=device,
            json={"name": "Room", "scanId": scan, "placeId": place},
        )
        keys.post(ROOT + "/phone/" + scan + "/stop", headers=device)
        codes[name] = (
            keys.get(f"{path}/scans/{scan}/progress", headers=browser).status_code,
            keys.get(f"{path}/scans/{scan}/improve-options", headers=browser).status_code,
            # Accepted past auth; no archive yet.
            keys.post(
                f"{path}/scans/{scan}/improve", headers=browser, json={"option": "detail"}
            ).status_code,
        )
    assert codes == {"own": (200, 200, 409), "other": (404, 404, 404)}
    assert keys.get(f"{path}/activity", headers=browser).status_code == 200


def test_place_browser_cannot_approve_bridge(keys: TestClient) -> None:
    owner, place = paired(keys)
    browser = sign_in(keys, owner)
    assert keys.get(f"{ROOT}/{place}/snapshot", headers=browser).status_code == 200
    device = keys.post("/api/v1/tapo/device", json={"computer": "PC"}).json()
    ticket = {"requestId": device["requestId"]}
    assert keys.post("/api/v1/tapo/preview", json=ticket, headers=browser).status_code == 401
    decision = dict(ticket, approve=True, wordMatches=True, confirmDifferentNetwork=True)
    url = f"/api/v1/scenes/{place}/tapo/device"
    assert keys.post(url, json=decision, headers=browser).status_code == 401
    assert keys.post(url, json=decision, headers=ADMIN).status_code == 204


def test_scan_signal_is_scoped_to_the_paired_browser(keys: TestClient, db: Session) -> None:
    owner, place = paired(keys)
    browser = sign_in(keys, owner)
    foreign, other_place = paired(keys)
    other = sign_in(keys, foreign)
    scan = str(uuid4())
    body = {"name": "Visit", "scanId": scan, "placeId": place, "provisional": True}
    assert keys.post(ROOT + "/phone", headers=owner, json=body).status_code == 201
    path = ROOT + "/starts"
    assert keys.get(path).status_code == 401
    assert keys.get(path, headers=other).json() == []
    assert keys.get(path, headers=browser).json() == [[place, scan]]

    # A stale scan link must not announce a sensor belonging to another room.
    sensor = db.scalars(select(Sensor).where(Sensor.scene_id == UUID(place))).one()
    sensor.scene_id = UUID(other_place)
    db.commit()
    assert keys.get(path, headers=browser).json() == []
    assert keys.get(path, headers=other).json() == []
