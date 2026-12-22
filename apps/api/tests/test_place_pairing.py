import logging
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.scene import PlacePairing
from app.services import place_pairing
from app.services.errors import InvalidInputError
from tests.test_phone_app_access import ADMIN, PHONE, settings
from tests.test_places import HERE, ROOT, observation
from tests.test_places import rooms as rooms

PLACES = "/api/v1/places"
REDEEM = PLACES + "/pairing/redeem"


@pytest.fixture
def keys(rooms: TestClient, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    config = settings()
    for field in ("api_write_token", "api_phone_key_hash"):
        monkeypatch.setattr(get_settings(), field, getattr(config, field))
    return rooms


def phone(instance: str | None = None) -> dict[str, str]:
    return {**PHONE, "X-Hex-Phone-Instance": instance or str(uuid4())}


def pair(client: TestClient, name: str = "Kitchen") -> dict[str, Any]:
    reply = client.post(PLACES + "/pairing", json={"name": name}, headers=ADMIN)
    assert reply.status_code == 201, reply.text
    assert reply.headers["cache-control"] == "no-store"
    body: dict[str, Any] = reply.json()
    return body


def test_laptop_pairs_a_new_place_and_the_phone_streams_into_it(
    keys: TestClient, db: Session, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    body = pair(keys)
    code = body["code"]
    assert len(code) == 9 and code[4] == "-"
    assert body["link"] == "hex://pair?code=" + code.replace("-", "")
    assert body["qrSvg"].startswith("<svg") and code not in body["qrSvg"]
    place = body["placeId"]
    # Only a hash is stored.
    (row,) = db.scalars(select(PlacePairing)).all()
    assert code.replace("-", "") not in row.code_hash and len(row.code_hash) == 64
    # The empty place is listed for the laptop.
    listed = keys.get(ROOT, headers=ADMIN).json()
    assert [r["name"] for r in listed if r["id"] == place] == ["Kitchen"]
    # The phone redeems once, in any letter case, and learns the place.
    me = phone()
    redeemed = keys.post(REDEEM, json={"code": code.lower()}, headers=me)
    assert redeemed.status_code == 200, redeemed.text
    assert redeemed.json() == {"placeId": place, "name": "Kitchen"}
    assert keys.post(REDEEM, json={"code": code}, headers=me).status_code == 404
    # The first visit to the paired place sets its frame instead of staying unregistered.
    scan = str(uuid4())
    grant = keys.post(
        PLACES + "/phone",
        headers=me,
        json={"name": "Kitchen", "scanId": scan, "placeId": place, "keyframes": [observation()]},
    ).json()
    assert grant["sceneId"] == place and grant["result"] == "new"
    # A later visit registers against it as any revisit does.
    later = keys.post(
        PLACES + "/phone",
        headers=me,
        json={
            "name": "Kitchen",
            "scanId": str(uuid4()),
            "placeId": place,
            "keyframes": [observation(offset=1)],
        },
    ).json()
    assert later["result"] == "confirmed" and later["pose"][0] == pytest.approx(-1)
    snapshot = keys.get(f"{ROOT}/{place}/snapshot", headers=ADMIN).json()
    assert len(snapshot["scans"]) == 2
    # The code reaches no log line.
    assert code not in caplog.text and code.replace("-", "") not in caplog.text


def test_codes_are_single_use_short_lived_and_replaced(keys: TestClient, db: Session) -> None:
    first = pair(keys)["code"]
    place = keys.get(ROOT, headers=ADMIN).json()[0]["id"]
    second = keys.post(f"{PLACES}/{place}/pairing", headers=ADMIN)
    assert second.status_code == 201
    # A new code retires the unused one.
    assert keys.post(REDEEM, json={"code": first}, headers=phone()).status_code == 404
    code = second.json()["code"]
    row = db.scalars(select(PlacePairing)).one()
    row.expires_at = row.created_at - timedelta(seconds=1)
    db.commit()
    expired = keys.post(REDEEM, json={"code": code}, headers=phone())
    assert expired.status_code == 404 and code not in expired.text


def test_redeeming_needs_a_phone_key_and_installation(keys: TestClient) -> None:
    code = pair(keys)["code"]
    assert keys.post(REDEEM, json={"code": code}).status_code == 401
    missing = keys.post(REDEEM, json={"code": code}, headers=PHONE)
    assert missing.status_code == 422
    bad = keys.post(REDEEM, json={"code": "nope"}, headers=phone())
    assert bad.status_code == 422 and "nope" not in bad.text
    # The phone key cannot make pairing codes.
    assert keys.post(PLACES + "/pairing", json={"name": "X"}, headers=PHONE).status_code == 401
    # The failed tries did not spend the code.
    assert keys.post(REDEEM, json={"code": code}, headers=phone()).status_code == 200


def test_redemption_is_rate_limited(keys: TestClient) -> None:
    replies = [
        keys.post(REDEEM, json={"code": "AAAA-AAAA"}, headers=phone()).status_code for _ in range(7)
    ]
    assert replies[:5] == [404] * 5 and 429 in replies[5:]


def test_operator_places_cannot_be_paired(keys: TestClient) -> None:
    place = keys.post(ROOT, json={"name": "Lab"}, headers=ADMIN).json()["id"]
    reply = keys.post(f"{PLACES}/{place}/pairing", headers=ADMIN)
    assert reply.status_code == 409 and reply.json()["code"] == "place_not_phone"
    assert keys.post(f"{PLACES}/{uuid4()}/pairing", headers=ADMIN).status_code == 404


def test_a_deleted_place_stops_redeeming(keys: TestClient) -> None:
    body = pair(keys)
    assert keys.delete(f"{ROOT}/{body['placeId']}", headers=ADMIN).status_code == 204
    assert keys.post(REDEEM, json={"code": body["code"]}, headers=phone()).status_code == 404


def test_an_unmatched_first_visit_stopped_in_a_paired_place_sets_the_frame(
    keys: TestClient,
) -> None:
    place = pair(keys)["placeId"]
    me = phone()
    scan = str(uuid4())
    body = {"name": "K", "scanId": scan, "placeId": place, "provisional": True, "location": HERE}
    assert keys.post(PLACES + "/phone", headers=me, json=body).json()["result"] == "pending"
    assert keys.post(f"{PLACES}/phone/{scan}/stop", headers=me).status_code == 200
    (record,) = keys.get(f"{ROOT}/{place}/snapshot", headers=ADMIN).json()["scans"]
    assert record["result"] == "new" and record["method"] == "origin"


def test_normalize_reads_look_alikes_and_never_echoes() -> None:
    assert place_pairing.normalize("abcd-efgo") == "ABCDEFG0"
    assert place_pairing.normalize(" 1l1i 2345") == "11112345"
    with pytest.raises(InvalidInputError) as caught:
        place_pairing.normalize("secret!!")
    assert "secret" not in str(caught.value)
    assert all(c in place_pairing.ALPHABET for c in place_pairing.new_code())
