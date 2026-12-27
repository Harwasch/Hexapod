"""Customer scans are private: signed out sees nothing, one account never reaches another's.

Every route the app serves is called with another customer's ids, and signed out, so a
route added later is covered without anyone remembering to add it here.
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

import boto3
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from moto import mock_aws
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Capture, CaptureFile, Job, Site
from app.models.account import FOUNDER_ACCOUNT_ID, AccessLog, Account, DeletionReceipt
from app.models.base import utcnow
from app.models.enums import CaptureKind, UploadStatus
from app.models.scene import Scene, SceneScan
from app.services import customer_auth, place_retention
from app.storage import S3Storage
from tests.test_places import HERE, ROOT, observation
from tests.test_places import rooms as rooms

WRITE = "operator-write-token"
AUTH = "https://ep-test.neonauth.us-east-2.aws.neon.tech/neondb/auth"
ORIGIN = "https://ep-test.neonauth.us-east-2.aws.neon.tech"
KEY = Ed25519PrivateKey.generate()


class _Key:
    key = KEY.public_key()


class _Jwks:
    def get_signing_key_from_jwt(self, token: str) -> _Key:
        return _Key()


def token(subject: str, *, email: str | None = None, **claims: Any) -> str:
    now = int(time.time())
    body = {"sub": subject, "iss": ORIGIN, "aud": ORIGIN, "iat": now, "exp": now + 900}
    if email:
        body |= {"email": email, "emailVerified": True}
    return jwt.encode(body | claims, KEY, algorithm="EdDSA")


def bearer(value: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {value}"}


OPERATOR = bearer(WRITE)


@pytest.fixture
def locked(rooms: TestClient, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    settings = get_settings()
    monkeypatch.setattr(settings, "api_write_token", WRITE)
    monkeypatch.setattr(settings, "customer_auth_base_url", AUTH)
    monkeypatch.setattr(customer_auth, "_jwks", lambda url: _Jwks())
    return rooms


@dataclass
class World:
    founder_place: str
    place: str
    scan: str
    capture: uuid.UUID
    site: uuid.UUID
    job: uuid.UUID
    alice: dict[str, str]
    bob: dict[str, str]
    alice_id: uuid.UUID


def begin(client: TestClient, seed: int, location: Mapping[str, float]) -> tuple[str, str]:
    scan = str(uuid.uuid4())
    body = {"name": "Room", "scanId": scan, "location": location, "keyframes": [observation(seed)]}
    made = client.post(ROOT + "/phone", json=body, headers=OPERATOR)
    assert made.status_code == 201, made.text
    return scan, made.json()["sceneId"]


def make_world(client: TestClient, db: Session) -> World:
    _, founder_place = begin(client, 0, HERE)
    scan, place = begin(client, 3, {"latitude": 10, "longitude": 10})
    alice, bob = bearer(token("alice", email="a@example.com")), bearer(token("bob"))
    alice_id = uuid.UUID(client.get("/api/v1/me", headers=alice).json()["accountId"])
    for who in (alice, bob):
        assert client.post("/api/v1/me/age", headers=who, json={"confirmed": True}).is_success
    site = Site(
        name="Alice's yard",
        slug=f"alice-{uuid.uuid4().hex[:6]}",
        owner_id=alice_id,
        boundary="SRID=4326;MULTIPOLYGON(((0 0,0 1,1 1,1 0,0 0)))",
        centroid="SRID=4326;POINT(0.5 0.5)",
    )
    db.add(site)
    db.flush()
    capture = Capture(
        name="Alice's scan",
        slug=f"hex-{uuid.uuid4()}",
        kind=CaptureKind.VIDEO,
        owner_id=alice_id,
        site_id=site.id,
        metadata_={"origin": "phone-key"},
    )
    db.add(capture)
    db.flush()
    db.add(
        CaptureFile(
            capture_id=capture.id,
            filename="capture.hexcap",
            content_type="application/x-hex-capture",
            bytes=3,
            storage_key=f"captures/{capture.id}/source/{uuid.uuid4()}/capture.hexcap",
            status=UploadStatus.COMPLETE,
        )
    )
    job = Job(capture_id=capture.id, recipe="fast", recipe_version="1", params={})
    db.add(job)
    db.execute(update(Scene).where(Scene.id == uuid.UUID(place)).values(owner_id=alice_id))
    db.execute(
        update(SceneScan).where(SceneScan.id == uuid.UUID(scan)).values(capture_id=capture.id)
    )
    db.commit()
    return World(founder_place, place, scan, capture.id, site.id, job.id, alice, bob, alice_id)


@pytest.fixture
def world(locked: TestClient, db: Session) -> World:
    return make_world(locked, db)


def routes(client: TestClient) -> Iterator[tuple[str, str, APIRoute]]:
    for route in client.app.routes:  # type: ignore[attr-defined]
        if isinstance(route, APIRoute):
            for method in sorted((route.methods or set()) - {"HEAD", "OPTIONS"}):
                yield method, route.path, route


_SLOT = re.compile(r"\{([a-z_]+)(?::[a-z]+)?\}")


def fill(path: str, values: dict[str, str]) -> str:
    def one(match: re.Match[str]) -> str:
        name = match.group(1)
        if name in values:
            return values[name]
        if name in {"version", "level", "z", "x", "y", "page", "step", "batch"}:
            return "1"
        if name.endswith("_id") or name in {"identity"}:
            return str(uuid.uuid4())
        return "x"

    return _SLOT.sub(one, path)


def call(client: TestClient, method: str, path: str, headers: dict[str, str]) -> int:
    return client.request(method, path, headers=headers, json={}).status_code


def alices_ids(w: World) -> dict[str, str]:
    return {
        "scene_id": w.place,
        "place_id": w.place,
        "scan_id": w.scan,
        "capture_id": str(w.capture),
        "site_id": str(w.site),
        "job_id": str(w.job),
    }


OWNED_SLOTS = ("scene_id", "place_id", "scan_id", "capture_id", "site_id", "job_id")


def test_signed_out_reaches_only_public_routes(locked: TestClient, world: World) -> None:
    leaks = []
    for method, path, _ in routes(locked):
        if path.startswith("/v1/"):
            continue
        status = call(locked, method, fill(path, alices_ids(world)), {})
        if status != 401 and not path.startswith(
            (
                "/healthz",
                "/api/v1/health",
                "/api/v1/openapi",
                "/api/v1/docs",
                "/api/v1/public/",
                "/api/v1/scan-requests",
                "/api/v1/places/pairing/browser",
            )
        ):
            leaks.append((method, path, status))
    assert leaks == []
    # The two lists the audit found open.
    assert locked.get("/api/v1/captures").status_code == 401
    assert locked.get(ROOT).status_code == 401


def test_another_customer_reaches_none_of_alices_rows(locked: TestClient, world: World) -> None:
    reached = []
    for method, path, _ in routes(locked):
        if not any(f"{{{slot}" in path for slot in OWNED_SLOTS):
            continue
        status = call(locked, method, fill(path, alices_ids(world)), world.bob)
        if status not in (403, 404):
            reached.append((method, path, status))
    assert reached == []
    assert locked.get(ROOT, headers=world.bob).json() == []
    assert locked.get(ROOT + "?deleted=true", headers=world.bob).json() == []


def test_customers_reach_only_listed_routes(locked: TestClient, world: World) -> None:
    from app.api.gate import _CUSTOMER, _matches

    opened = []
    for method, path, _ in routes(locked):
        concrete = fill(path, alices_ids(world))
        if _matches(_CUSTOMER, method, concrete):
            continue
        status = call(locked, method, concrete, world.alice)
        if status != 403:
            opened.append((method, path, status))
    assert opened == []


def test_a_customer_sees_and_uses_their_own_place(locked: TestClient, world: World) -> None:
    listed = locked.get(ROOT, headers=world.alice).json()
    assert [p["id"] for p in listed] == [world.place]
    assert locked.get(f"{ROOT}/{world.place}/snapshot", headers=world.alice).status_code == 200
    assert locked.get(f"{ROOT}/{world.founder_place}", headers=world.alice).status_code == 404
    room = locked.post(f"{ROOT}/{world.place}/token", headers=world.alice, json={"role": "viewer"})
    assert room.status_code == 200
    worker = locked.post(
        f"{ROOT}/{world.place}/token", headers=world.alice, json={"role": "worker"}
    )
    assert worker.status_code == 403
    rename = locked.patch(
        f"{ROOT}/{world.place}", headers=world.alice, json={"keepImproving": False}
    )
    assert rename.status_code == 200


def test_operator_sees_founder_places_only_until_the_owner_says_yes(
    locked: TestClient, world: World, db: Session
) -> None:
    assert [p["id"] for p in locked.get(ROOT, headers=OPERATOR).json()] == [world.founder_place]
    assert locked.get(f"{ROOT}/{world.place}", headers=OPERATOR).status_code == 404
    assert locked.get(f"/api/v1/captures/{world.capture}", headers=OPERATOR).status_code == 404
    grant = locked.post(
        f"/api/v1/places/{world.place}/support",
        headers=world.alice,
        json={"reason": "My scan has a hole", "hours": 2},
    )
    assert grant.status_code == 201
    assert locked.get(f"{ROOT}/{world.place}", headers=OPERATOR).status_code == 200
    assert {p["id"] for p in locked.get(ROOT, headers=OPERATOR).json()} == {
        world.founder_place,
        world.place,
    }
    log = db.scalars(select(AccessLog).where(AccessLog.scene_id == uuid.UUID(world.place))).all()
    assert [(row.credential, row.method) for row in log] == [("operator", "GET")]
    # Looking is allowed; minting keys for their place is not.
    keys = locked.post(
        f"/api/v1/places/{world.place}/keys",
        headers=OPERATOR,
        json={"label": "x", "scopes": ["place:read"]},
    )
    assert keys.status_code == 403
    gid = grant.json()["id"]
    withdrawn = locked.delete(f"/api/v1/places/{world.place}/support/{gid}", headers=world.alice)
    assert withdrawn.status_code == 204
    assert locked.get(f"{ROOT}/{world.place}", headers=OPERATOR).status_code == 404


def test_place_keys_reach_one_place_and_their_scopes(locked: TestClient, world: World) -> None:
    made = locked.post(
        f"/api/v1/places/{world.place}/keys",
        headers=world.alice,
        json={"label": "Simulator", "scopes": ["place:read"], "ttlS": 3600},
    )
    assert made.status_code == 201
    key = bearer(made.json()["key"])
    assert made.json()["key"].startswith("wo_pk_") and len(made.json()["key"]) == 49
    assert locked.get(f"{ROOT}/{world.place}/snapshot", headers=key).status_code == 200
    assert locked.get(f"{ROOT}/{world.founder_place}/snapshot", headers=key).status_code == 403
    assert locked.patch(f"{ROOT}/{world.place}", headers=key, json={"name": "x"}).status_code == 403
    assert locked.get(ROOT, headers=key).status_code == 403
    assert locked.get("/api/v1/captures", headers=key).status_code == 403
    kid = made.json()["id"]
    assert (
        locked.delete(f"/api/v1/places/{world.place}/keys/{kid}", headers=world.alice).status_code
        == 204
    )
    assert locked.get(f"{ROOT}/{world.place}/snapshot", headers=key).status_code == 401
    # Bob can't mint keys for Alice's place.
    other = locked.post(
        f"/api/v1/places/{world.place}/keys",
        headers=world.bob,
        json={"label": "x", "scopes": ["place:read"]},
    )
    assert other.status_code == 404


def test_bad_tokens_are_refused(locked: TestClient, world: World) -> None:
    expired = token("alice", exp=int(time.time()) - 60)
    assert locked.get(ROOT, headers=bearer(expired)).status_code == 401
    wrong_aud = token("alice", aud="https://elsewhere.example")
    assert locked.get(ROOT, headers=bearer(wrong_aud)).status_code == 401
    other_key = jwt.encode(
        {"sub": "alice", "iss": ORIGIN, "aud": ORIGIN, "iat": 0, "exp": 2**31},
        Ed25519PrivateKey.generate(),
        algorithm="EdDSA",
    )
    assert locked.get(ROOT, headers=bearer(other_key)).status_code == 401
    banned = token("carol", banned=True)
    assert locked.get(ROOT, headers=bearer(banned)).status_code == 401


@pytest.fixture
def buckets() -> Iterator[list[S3Storage]]:
    with mock_aws():
        stores = []
        for name in ("lockdown-private", "lockdown-public"):
            boto3.client("s3", region_name="us-east-1").create_bucket(Bucket=name)
            stores.append(
                S3Storage(
                    bucket=name,
                    endpoint_url=None,
                    access_key="key",
                    secret_key="secret",
                    region="us-east-1",
                    public_base_url=f"https://cdn.example.com/{name}",
                )
            )
        yield stores


def test_deleting_a_place_deletes_its_files_with_a_receipt(
    locked: TestClient, world: World, db: Session, buckets: list[S3Storage]
) -> None:
    private, public = buckets
    raw = db.scalar(select(CaptureFile.storage_key).where(CaptureFile.capture_id == world.capture))
    assert raw is not None
    private.put_object(raw, b"raw", content_type="application/octet-stream")
    private.put_object(f"runs/{world.job}/mesh/out.glb", b"glb", content_type="model/gltf-binary")
    public.put_object(
        f"captures/{world.capture}/tiles/tileset.json", b"{}", content_type="application/json"
    )
    private.put_object(f"places/{world.place}/previews/1", b"p", content_type="model/gltf-binary")
    keep = f"captures/{uuid.uuid4()}/source/x/other.hexcap"
    private.put_object(keep, b"someone else's", content_type="application/octet-stream")

    assert locked.delete(f"/api/v1/places/{world.place}", headers=world.alice).status_code == 204
    later = utcnow() + place_retention.RETENTION + place_retention.RETENTION
    counts = place_retention.purge(db, later, write=True, stores=[private, public])
    db.commit()
    assert counts["places"] == 1 and counts["objects"] == 4 and counts["objectsRemaining"] == 0
    assert private.head_object(raw) is None
    assert private.head_object(keep) is not None
    assert db.get(Capture, world.capture) is None and db.get(Job, world.job) is None
    receipt = db.scalar(
        select(DeletionReceipt).where(DeletionReceipt.subject_id == uuid.UUID(world.place))
    )
    assert receipt is not None and receipt.owner_id == world.alice_id
    assert receipt.counts == {"uploads": 1, "objects": 4, "objectsRemaining": 0}
    assert receipt.backups_clear_at > receipt.purged_at


def test_deleting_an_account(
    locked: TestClient, world: World, db: Session, buckets: list[S3Storage]
) -> None:
    assert locked.delete("/api/v1/me", headers=OPERATOR).status_code == 403
    assert locked.delete("/api/v1/me", headers=world.alice).status_code == 202
    assert locked.get(ROOT, headers=world.alice).status_code == 401
    later = utcnow() + place_retention.RETENTION + place_retention.RETENTION
    counts = place_retention.purge(db, later, write=True, stores=buckets)
    db.commit()
    assert counts["accounts"] == 1
    account = db.get(Account, world.alice_id)
    assert account is not None and account.principal_id is None and account.email is None
    assert db.get(Account, FOUNDER_ACCOUNT_ID) is not None


def test_the_live_service_key_reaches_place_routes_only(
    locked: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib

    live = "live-service-key-" + "x" * 32
    monkeypatch.setattr(
        get_settings(), "api_service_keys", "live=" + hashlib.sha256(live.encode()).hexdigest()
    )
    key = bearer(live)
    assert locked.get(f"{ROOT}/{world.place}/snapshot", headers=key).status_code == 200
    assert {p["id"] for p in locked.get(ROOT, headers=key).json()} == {
        world.founder_place,
        world.place,
    }
    assert locked.get("/api/v1/captures", headers=key).status_code == 403
    assert locked.get(f"/api/v1/captures/{world.capture}", headers=key).status_code == 403
    assert locked.delete(f"{ROOT}/{world.place}", headers=key).status_code == 403
    assert locked.get("/api/v1/me", headers=key).status_code == 403


def test_a_new_customer_confirms_their_age_before_anything_else(
    locked: TestClient, db: Session
) -> None:
    carol = bearer(token("carol"))
    first = locked.get("/api/v1/me", headers=carol).json()
    assert first["ageConfirmed"] is False and first["minAge"] == 18
    assert locked.get(ROOT, headers=carol).status_code == 403
    no = locked.post("/api/v1/me/age", headers=carol, json={"confirmed": False})
    assert no.status_code == 403
    assert locked.get(ROOT, headers=carol).status_code == 403
    yes = locked.post("/api/v1/me/age", headers=carol, json={"confirmed": True})
    assert yes.json()["ageConfirmed"] is True
    assert locked.get(ROOT, headers=carol).json() == []
    row = db.scalar(
        select(Account).where(
            Account.age_confirmed_at.is_not(None), Account.id == uuid.UUID(first["accountId"])
        )
    )
    assert row is not None and row.age_minimum == 18


def test_require_place_key_names_the_scopes_a_handler_needs() -> None:
    from starlette.requests import Request as StarletteRequest

    from app.api.gate import Caller, require_place_key
    from app.services.errors import ForbiddenError, UnauthorizedError
    from app.services.place_keys import PlaceGrant

    def request(caller: Caller | None) -> StarletteRequest:
        made = StarletteRequest({"type": "http", "state": {}})
        if caller is not None:
            made.state.caller = caller
        return made

    grant = PlaceGrant(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), ("place:read",))
    keyed = request(Caller("place-key", grant.owner_id, place_key=grant))
    assert require_place_key("place:read")(keyed) is grant
    with pytest.raises(ForbiddenError):
        require_place_key("model:propose")(keyed)
    with pytest.raises(UnauthorizedError):
        require_place_key("place:read")(request(None))


def test_open_sign_up_is_braked_per_network_and_per_day(locked: TestClient) -> None:
    # Three new accounts at once from one network, then the bucket waits.
    for name in ("d1", "d2", "d3"):
        assert locked.get("/api/v1/me", headers=bearer(token(name))).status_code == 200
    blocked = locked.get("/api/v1/me", headers=bearer(token("d4")))
    assert blocked.status_code == 429 and "Retry-After" in blocked.headers
    # An account that already exists is never braked.
    assert locked.get("/api/v1/me", headers=bearer(token("d1"))).status_code == 200


def test_the_service_wide_daily_total_pauses_sign_up(
    locked: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(locked.app.state.settings, "customer_new_accounts_per_day", 0)  # type: ignore[attr-defined]
    assert locked.get("/api/v1/me", headers=bearer(token("e1"))).status_code == 429


def test_a_customer_gets_a_daily_number_of_builds(
    locked: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(locked.app.state.settings, "customer_daily_builds", 2)  # type: ignore[attr-defined]
    url = f"{ROOT}/{world.place}/build"
    for _ in range(2):
        answer = locked.post(url, headers=world.alice, json={})
        assert answer.status_code < 500 and answer.status_code != 429, answer.text
    over = locked.post(url, headers=world.alice, json={})
    assert over.status_code == 429
    # Bob's count is his own, and the operator is not counted.
    assert locked.post(url, headers=OPERATOR, json={}).status_code != 429
