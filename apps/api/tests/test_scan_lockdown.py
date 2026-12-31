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
from sqlalchemy import create_engine, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.api import gate
from app.api.deps import _db
from app.config import get_settings
from app.models import Capture, CaptureFile, Job, Site
from app.models.account import FOUNDER_ACCOUNT_ID, AccessLog, Account, DeletionReceipt
from app.models.base import utcnow
from app.models.enums import CaptureKind, UploadStatus
from app.models.scene import Scene, ScenePreview, SceneScan
from app.services import customer_auth, phone_key, place_retention, ratelimit
from app.services.ratelimit import RateLimits
from app.storage import S3Storage, get_storage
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
def locked(rooms: TestClient, engine: Engine, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    # As in production, a session per dependency: the gate's and the handler's are not the
    # same one, so whatever the gate forgets to commit is gone when the handler looks.
    def session() -> Iterator[Session]:
        with Session(engine, expire_on_commit=False) as made:
            yield made

    rooms.app.dependency_overrides[_db] = session  # type: ignore[attr-defined]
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
    """Every operation the app serves, with its full path. FastAPI keeps included routers
    nested, so `app.routes` alone holds one APIRoute: walk them (and the count is pinned
    against the published contract below, so this can't go quietly blind again)."""

    def walk(items: Any) -> Iterator[Any]:
        for item in items:
            if hasattr(item, "effective_candidates"):
                yield from walk(item.effective_candidates())
                yield from walk(item.effective_low_priority_routes())
            else:
                yield item

    seen = set()
    for item in walk(client.app.routes):  # type: ignore[attr-defined]
        methods = getattr(item, "methods", None) or set()
        path = getattr(item, "path", None)
        for method in sorted(methods - {"HEAD", "OPTIONS"}):
            if path and (method, path) not in seen:
                seen.add((method, path))
                yield method, path, item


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


DOCUMENTS = ("/api/v1/openapi.json", "/api/v1/docs", "/docs/oauth2-redirect", "/healthz")
OWNED_SLOTS = ("scene_id", "place_id", "scan_id", "capture_id", "site_id", "job_id")


def test_the_sweeps_below_cover_every_published_operation(locked: TestClient) -> None:
    published = {
        (method.upper(), path)
        for path, operations in locked.app.openapi()["paths"].items()  # type: ignore[attr-defined]
        for method in operations
    }
    walked = {(method, re.sub(r":[a-z]+}", "}", path)) for method, path, _ in routes(locked)}
    assert len(published) > 300
    assert published - walked == set()


def test_signed_out_reaches_only_public_routes(locked: TestClient, world: World) -> None:
    leaks = []
    for method, path, _ in routes(locked):
        if path.startswith("/v1/"):
            continue
        status = call(locked, method, fill(path, alices_ids(world)), {})
        if method == "POST" and path in (
            "/api/v1/reports",
            "/api/v1/tapo/device",
            "/api/v1/guest-scans",
        ):
            # Public submissions. Reading reports or approving a bridge requires sign-in, and a
            # visitor's scan answers with a key to its own empty place (test_guest_scans.py).
            continue
        if status != 401 and not path.startswith(
            (
                "/healthz",
                "/api/v1/health",
                "/api/v1/openapi",
                "/api/v1/docs",
                "/docs/oauth2-redirect",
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


def test_a_kept_model_opens_only_for_those_who_may_still_see_it(
    locked: TestClient, world: World, db: Session
) -> None:
    """A browser that kept a finished model asks before each use: the answer "still good"
    must never reach another customer, a visitor, or an owner whose access was removed."""
    place = uuid.UUID(world.place)
    key = f"places/{place}/previews/9001"
    db.add(ScenePreview(scene_id=place, version=9001, content=b"", object_key=key))
    db.commit()
    url = f"{ROOT}/{place}/previews/9001"
    kept = {"If-None-Match": f'"{key}"'}
    mine = locked.get(url, headers=world.alice | kept)
    assert mine.status_code == 304 and mine.headers["cache-control"].startswith("private")
    assert locked.get(url, headers=world.bob | kept).status_code == 404
    assert locked.get(url, headers=kept).status_code == 401
    db.execute(update(Scene).where(Scene.id == place).values(owner_id=FOUNDER_ACCOUNT_ID))
    db.commit()
    assert locked.get(url, headers=world.alice | kept).status_code == 404


def test_customers_reach_only_listed_routes(locked: TestClient, world: World) -> None:
    from app.api.gate import _CUSTOMER, _matches

    opened = []
    for method, path, _ in routes(locked):
        concrete = fill(path, alices_ids(world))
        published = "/api" + concrete if concrete.startswith("/v1/") else concrete
        if _matches(_CUSTOMER, method, published) or path in DOCUMENTS:
            continue
        status = call(locked, method, concrete, world.alice)
        # 401: the Worlds and land routes also refuse it by themselves.
        if status not in (401, 403):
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


PHONE_KEY = "phone-key-for-lockdown"


@pytest.fixture
def phone(locked: TestClient, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """The key today's iPhone builds carry, configured as production configures it."""
    stored = phone_key.hash_key(PHONE_KEY, salt=b"0123456789abcdef", iterations=1000)
    monkeypatch.setattr(get_settings(), "api_phone_app_key_hash", stored)
    return bearer(PHONE_KEY) | {"X-Hex-Phone-Instance": str(uuid.uuid4())}


def lockdown(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    monkeypatch.setattr(get_settings(), "scan_lockdown", mode)


@pytest.mark.parametrize("made_up", ["junk" * 12, "hex_browser_" + "x" * 43])
@pytest.mark.parametrize("mode", ["full", "compat"])
def test_a_made_up_bearer_reaches_nothing(
    locked: TestClient,
    world: World,
    phone: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    made_up: str,
    mode: str,
) -> None:
    lockdown(monkeypatch, mode)
    monkeypatch.setattr(ratelimit.TokenBucket, "take", lambda *_: None)
    reached = []
    for method, path, _ in routes(locked):
        concrete = fill(path, alices_ids(world))
        if gate._matches(gate.PUBLIC, method, concrete) or not path.startswith(("/api", "/v1")):
            continue
        status = call(locked, method, concrete, bearer(made_up))
        # 404: compat's exact-id reads and the scan routes answer "no such row" for Alice's.
        if status not in (401, 404):
            reached.append((method, path, status))
    assert reached == []
    for listing in ("captures", "sites", "jobs", "assets", "artifacts", "scenes", "plans"):
        assert locked.get(f"/api/v1/{listing}", headers=bearer(made_up)).status_code == 401


def test_the_device_and_browser_routes_are_those_that_verify_a_bearer(locked: TestClient) -> None:
    """An entry here for a route that verifies nothing would trust any bearer on it."""
    device = {
        "writeOrPhoneKey",
        "sceneBuilder",
        "uploadToken",
        "phoneKey",
        "tapoCode",
        "tapoBridge",
    }
    browser = {"sceneViewer", "sceneBuilder"}
    published: dict[str, set[tuple[str, str]]] = {"device": set(), "browser": set()}
    for path, operations in locked.app.openapi()["paths"].items():  # type: ignore[attr-defined]
        for method, operation in operations.items():
            schemes = {name for entry in operation.get("security", []) for name in entry}
            if schemes & device:
                published["device"].add((method.upper(), path))
            if schemes & browser:
                published["browser"].add((method.upper(), path))
    assert set(gate.DEVICE_ROUTES) == published["device"]
    assert set(gate.BROWSER_ROUTES) == published["browser"]


@pytest.mark.parametrize("mode", ["off", "compat", "full"])
def test_no_mode_shows_a_customers_rows_to_a_stranger(
    locked: TestClient, world: World, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    lockdown(monkeypatch, mode)
    seen = []
    for method, path, _ in routes(locked):
        if method != "GET" or not any(f"{{{slot}" in path for slot in OWNED_SLOTS):
            continue
        for headers in ({}, bearer("junk" * 12)):
            status = call(locked, method, fill(path, alices_ids(world)), headers)
            if status not in (401, 403, 404):
                seen.append((path, status))
    assert seen == []
    for listing in ("captures", "sites", "jobs"):
        answer = locked.get(f"/api/v1/{listing}")
        if mode == "off":
            assert answer.status_code == 200
            assert not {str(world.capture), str(world.site), str(world.job)} & {
                row["id"] for row in answer.json()
            }
        else:
            assert answer.status_code == 401


@pytest.fixture
def founders(db: Session) -> tuple[uuid.UUID, uuid.UUID]:
    """(capture, site) of the kind the founder already has in production."""
    site = Site(
        name="Founder's yard",
        slug=f"founder-{uuid.uuid4().hex[:6]}",
        boundary="SRID=4326;MULTIPOLYGON(((10 10,10.001 10,10.001 10.001,10 10)))",
        centroid="SRID=4326;POINT(10 10)",
    )
    db.add(site)
    db.flush()
    capture = Capture(name="Office", slug=f"hex-{uuid.uuid4()}", kind=CaptureKind.VIDEO)
    capture.site_id = site.id
    db.add(capture)
    db.commit()
    return capture.id, site.id


def test_compat_keeps_the_keyless_reads_of_todays_phone_and_closes_the_lists(
    locked: TestClient, founders: tuple[uuid.UUID, uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    capture, site = founders
    by_id = [f"/api/v1/captures/{capture}", f"/api/v1/sites/{site}"]
    lockdown(monkeypatch, "compat")
    assert [locked.get(url).status_code for url in by_id] == [200, 200]
    lockdown(monkeypatch, "full")
    assert [locked.get(url).status_code for url in by_id] == [401, 401]


def test_the_phone_key_reads_the_founders_sites_and_never_a_customers(
    locked: TestClient,
    world: World,
    founders: tuple[uuid.UUID, uuid.UUID],
    phone: dict[str, str],
) -> None:
    capture, site = founders
    listed = locked.get("/api/v1/sites", headers=phone)
    assert listed.status_code == 200
    ids = {row["id"] for row in listed.json()}
    assert str(site) in ids and str(world.site) not in ids
    assert locked.get(f"/api/v1/sites/{site}", headers=phone).status_code == 200
    # Allowed through; there is just no finished model on this capture yet.
    assert locked.get(f"/api/v1/captures/{capture}/splat.ply", headers=phone).status_code == 404
    assert locked.get(f"/api/v1/sites/{world.site}", headers=phone).status_code == 404
    # Not on the phone's list: a valid phone key is still nobody there.
    assert locked.get("/api/v1/assets", headers=phone).status_code == 401


def test_todays_phone_still_scans_and_builds_with_its_own_key(
    locked: TestClient, phone: dict[str, str]
) -> None:
    scan = str(uuid.uuid4())
    body = {"name": "Room", "scanId": scan, "location": HERE, "keyframes": [observation(0)]}
    started = locked.post(f"{ROOT}/phone", json=body, headers=phone)
    assert started.status_code == 201, started.text
    place = started.json()["sceneId"]
    assert locked.post(f"{ROOT}/phone/{scan}/stop", headers=phone).status_code == 200
    history = locked.post("/api/v1/places/phone/history", json={}, headers=phone)
    assert history.status_code == 200, history.text
    url = f"{ROOT}/{place}/build"
    built = locked.post(url, headers=phone, json={"scanId": scan})
    assert built.status_code < 500 and built.status_code not in (401, 403, 404), built.text
    # What the founder scans stays the founder's, so web sign-in sees it.
    assert place in [row["id"] for row in locked.get(ROOT, headers=OPERATOR).json()]


def test_the_founders_own_sign_in_opens_every_existing_place(
    locked: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "founder_emails", "Owner@Example.com, other@example.com")
    me = bearer(token("owner-subject", email="owner@example.com"))
    profile = locked.get("/api/v1/me", headers=me).json()
    assert profile["accountId"] == str(FOUNDER_ACCOUNT_ID) and profile["ageConfirmed"] is True
    listed = [row["id"] for row in locked.get(ROOT, headers=me).json()]
    assert listed == [row["id"] for row in locked.get(ROOT, headers=OPERATOR).json()]
    assert world.founder_place in listed and world.place not in listed
    assert locked.get(f"{ROOT}/{world.founder_place}/snapshot", headers=me).status_code == 200
    room = locked.post(f"{ROOT}/{world.founder_place}/token", headers=me, json={"role": "viewer"})
    assert room.status_code == 200
    assert locked.get(f"{ROOT}/{world.place}/snapshot", headers=me).status_code == 404


def test_the_operator_key_links_a_sign_in_to_the_founders_places(
    locked: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    me = bearer(token("founder-to-be"))
    assert locked.get("/api/v1/me", headers=me).json()["founder"] is False
    wrong = locked.post("/api/v1/me/founder", headers=me, json={"operatorToken": "guess"})
    assert wrong.status_code == 403
    assert locked.get(f"{ROOT}/{world.founder_place}", headers=me).status_code in (403, 404)
    # The operator key alone is no sign-in to link.
    key = {"operatorToken": WRITE}
    assert locked.post("/api/v1/me/founder", headers=OPERATOR, json=key).status_code == 403
    linked = locked.post("/api/v1/me/founder", headers=me, json=key)
    assert linked.status_code == 200, linked.text
    assert linked.json()["founder"] is True and linked.json()["ageConfirmed"] is True
    # From here the sign-in alone is enough, and customers' places stay shut.
    assert locked.get(f"{ROOT}/{world.founder_place}", headers=me).status_code == 200
    assert locked.get(f"{ROOT}/{world.place}", headers=me).status_code == 404
    assert locked.delete("/api/v1/me", headers=me).status_code == 403
    # Nor is it held to a customer's daily number of builds.
    monkeypatch.setattr(locked.app.state.settings, "customer_daily_builds", 0)  # type: ignore[attr-defined]
    build = locked.post(f"{ROOT}/{world.founder_place}/build", headers=me, json={})
    assert build.status_code != 429, build.text
    # Linking again with another sign-in moves it; one with its own places is refused.
    locked.app.state.rate_limits = RateLimits()  # type: ignore[attr-defined]
    other = bearer(token("founder-second"))
    assert locked.post("/api/v1/me/founder", headers=other, json=key).status_code == 200
    assert locked.get("/api/v1/me", headers=me).json()["founder"] is False
    alice = locked.post("/api/v1/me/founder", headers=bearer(token("alice")), json=key)
    assert alice.status_code == 409


def test_the_phone_web_page_follows_its_runs_with_its_key(
    locked: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "api_phone_key_hash", phone_key.hash_key("p", salt=b"s"))
    for path in ("/captures?limit=100", "/jobs?limit=100", "/recipes"):
        answer = locked.get("/api/v1" + path, headers=bearer("p"))
        assert answer.status_code == 200, path
        assert str(world.capture) not in answer.text and str(world.job) not in answer.text
        assert locked.get("/api/v1" + path, headers=bearer("wrong")).status_code == 401
    assert locked.get(f"/api/v1/jobs/{world.job}", headers=bearer("p")).status_code == 404


def test_an_unverified_founder_email_is_a_stranger(
    locked: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "founder_emails", "owner@example.com")
    claims: dict[str, Any] = {"email": "owner@example.com", "emailVerified": False}
    imposter = bearer(token("imposter", **claims))
    profile = locked.get("/api/v1/me", headers=imposter).json()
    assert profile["accountId"] != str(FOUNDER_ACCOUNT_ID)
    assert profile["places"] == 0


@pytest.mark.parametrize("mode", ["compat", "full"])
def test_owner_pairs_and_places_while_pc_stays_signed_out(
    locked: TestClient, world: World, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    import hashlib
    import secrets

    lockdown(monkeypatch, mode)
    settings = get_settings()
    monkeypatch.setattr(settings, "browser_camera", "off")
    monkeypatch.setattr(settings, "livekit_url", "ws://127.0.0.1:1")
    live = secrets.token_urlsafe(32)
    monkeypatch.setattr(
        settings, "api_service_keys", "live=" + hashlib.sha256(live.encode()).hexdigest()
    )
    service = bearer(live)
    owner = world.alice
    path = f"{ROOT}/{world.place}"
    manage = path + "/tapo"
    device = "/api/v1/tapo/"
    camera = f"/api/v1/places/{world.place}/browser-camera"
    sensor = {"device": secrets.token_urlsafe(20)}
    assert locked.post(camera, headers=owner, json=sensor).status_code == 404
    assert locked.post(camera, headers=world.bob, json=sensor).status_code == 404
    assert locked.post(camera, json=sensor).status_code == 401

    worker = {"role": "worker", "worker": "vision"}
    assert (
        locked.post(path + "/token", headers=service, json=worker).json()["identity"]
        == "worker:vision"
    )
    assert locked.post(path + "/token", headers=owner, json=worker).status_code == 403

    # Even active support access to the place confers no bridge management rights.
    grant = locked.post(
        f"/api/v1/places/{world.place}/support",
        headers=owner,
        json={"reason": "Check scan", "hours": 1},
    )
    assert grant.status_code == 201
    assert locked.get(path, headers=OPERATOR).status_code == 200
    name = {"computer": "Simulated"}
    for customer in (owner, world.bob):
        assert locked.post(device + "device", headers=customer, json=name).status_code == 403
    request = locked.post(device + "device", json=name).json()
    ticket = {"requestId": request["requestId"]}
    decision = dict(ticket, approve=True, wordMatches=True)
    poll = bearer(request["poll"])
    assert locked.post(device + "poll", headers=poll).json()["state"] == "pending"
    assert locked.post(device + "preview", json=ticket).status_code == 401
    assert locked.post(device + "preview", headers=poll, json=ticket).status_code == 401
    assert (
        locked.post(device + "preview", headers=owner, json=ticket).json()["word"]
        == request["word"]
    )

    def forbidden(headers: dict[str, str], status: int) -> None:
        for verb in ("GET", "POST", "DELETE"):
            assert locked.request(verb, manage, headers=headers).status_code == status
        assert locked.post(manage + "/device", headers=headers, json=decision).status_code == status

    for headers, status in (
        ({}, 401),
        (world.bob, 404),
        (OPERATOR, 404),
        (service, 403),
        (poll, 401),
    ):
        forbidden(headers, status)
    assert locked.post(manage + "/device", headers=owner, json=decision).status_code == 204
    result = locked.post(device + "poll", headers=poll).json()
    assert result["state"] == "approved"
    assert locked.get(manage, headers=owner).json() == {"paired": True}
    bridge = bearer(result["token"])
    forbidden(bridge, 401)
    for method, action in (
        ("POST", "poll"),
        ("POST", "exchange"),
        ("GET", "status"),
        ("POST", "lease"),
        ("POST", "publish"),
    ):
        assert locked.request(method, device + action).status_code == 401
        for headers in (owner, world.bob, service):
            assert locked.request(method, device + action, headers=headers).status_code == 403
    assert locked.get(device + "status", headers=bridge).json() == {"paired": True}
    assert locked.post(device + "lease", headers=bridge).status_code == 204
    grants = locked.post(device + "publish", headers=bridge).json()
    assert len(grants) == 3 and {g["sceneId"] for g in grants} == {world.place}
    sid = grants[0]["identity"].split(":")[1]
    edit = path + "/sensors/" + sid + "/calibration"
    pose = {
        "method": "manual",
        "pose": [0, 0, 0, 0, 0, 0, 1],
        "intrinsics": [300, 300, 160, 90],
        "quality": 1,
    }
    for headers, status in (
        ({}, 401),
        (world.bob, 404),
        (OPERATOR, 404),
        (service, 403),
        (bridge, 401),
    ):
        assert locked.put(edit, headers=headers, json=pose).status_code == status
    assert locked.put(edit, headers=service, json=dict(pose, method="sift")).status_code == 200
    assert locked.put(edit + "?expectedVersion=1", headers=owner, json=pose).status_code == 200
    assert (
        locked.put(
            edit + "?expectedVersion=1", headers=service, json=dict(pose, method="sift")
        ).status_code
        == 409
    )
    # Only the owner hands a camera back to the automatic search.
    retry = dict(pose, method="T2/retry", registration="lost", quality=0)
    ignored = locked.put(edit + "?expectedVersion=2", headers=service, json=retry)
    assert ignored.json()["method"] == "manual" and ignored.json()["version"] == 2
    assert locked.put(edit + "?expectedVersion=2", headers=world.bob, json=retry).status_code == 404
    released = locked.put(edit + "?expectedVersion=2", headers=owner, json=retry).json()
    assert released["method"] == "T2/retry" and released["version"] == 3
    assert locked.delete(manage, headers=owner).status_code == 204
    forbidden(bridge, 401)
    for method, action in (("GET", "status"), ("POST", "lease"), ("POST", "publish")):
        revoked = locked.request(method, device + action, headers=bridge)
        assert revoked.status_code == 401 and revoked.json()["code"] == "tapo_bridge_revoked"
    assert locked.put(edit, headers=bridge, json=pose).status_code == 401
    assert locked.post(device + "exchange", headers=bridge).status_code == 401
    assert locked.post(device + "poll", headers=bridge).json()["state"] == "expired"

    # The installed bridge only has a paste code. No account token reaches the PC.
    code = bearer(locked.post(manage, headers=owner).json()["code"])
    legacy = bearer(locked.post(device + "exchange", headers=code).json()["token"])
    assert locked.post(device + "lease", headers=legacy).status_code == 204
    assert locked.post(device + "publish", headers=legacy).json()[0]["sceneId"] == world.place
    assert locked.delete(manage, headers=owner).status_code == 204
    monkeypatch.setattr(settings, "browser_camera", "on")
    assert locked.post(camera, headers=owner, json=sensor).status_code == 201


def camera_path(place: str, tail: str = "") -> str:
    return f"/api/v1/places/{place}/browser-camera{tail}"


def test_owner_mode_opens_browser_cameras_on_the_founders_places_only(
    locked: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    device = {"device": "a" * 32}
    monkeypatch.setattr(settings, "browser_camera", "off")
    assert locked.get(camera_path(world.founder_place), headers=OPERATOR).status_code == 404
    monkeypatch.setattr(settings, "browser_camera", "owner")
    offer = locked.get(camera_path(world.founder_place), headers=OPERATOR)
    assert offer.status_code == 200 and offer.json() == {"test": True, "guest": False}
    joined = locked.post(camera_path(world.founder_place), headers=OPERATOR, json=device)
    assert joined.status_code == 201 and joined.json()["test"] is True

    # A customer sees nothing on their own place, nor do we there with their leave.
    for tail in ("", "/link"):
        refused = locked.post(camera_path(world.place, tail), headers=world.alice, json=device)
        assert refused.status_code == 404
    assert locked.get(camera_path(world.place), headers=world.alice).status_code == 404
    leave = {"reason": "help", "hours": 1}
    support = f"/api/v1/places/{world.place}/support"
    assert locked.post(support, headers=world.alice, json=leave).status_code == 201
    assert locked.post(camera_path(world.place), headers=OPERATOR, json=device).status_code == 404
    # Nor does a key they mint for themselves open it.
    minted = locked.post(
        f"/api/v1/places/{world.place}/keys",
        headers=world.alice,
        json={"label": "x", "scopes": ["sensor:publish"]},
    )
    own_key = bearer(minted.json()["key"])
    assert locked.post(camera_path(world.place), headers=own_key, json=device).status_code == 404

    monkeypatch.setattr(settings, "browser_camera", "on")
    offer = locked.get(camera_path(world.place), headers=world.alice)
    assert offer.status_code == 200 and offer.json() == {"test": False, "guest": False}


def test_a_camera_link_lets_one_phone_scan_one_place_and_nothing_else(
    locked: TestClient,
    db: Session,
    world: World,
    buckets: list[S3Storage],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "browser_camera", "owner")
    locked.app.dependency_overrides[get_storage] = lambda: buckets[0]  # type: ignore[attr-defined]
    place = world.founder_place
    link = locked.post(camera_path(place, "/link"), headers=OPERATOR)
    assert link.status_code == 201, link.text
    assert link.headers["cache-control"] == "no-store" and "<svg" in link.json()["qrSvg"]
    page, _, fragment = link.json()["url"].partition("#")
    assert page.endswith("/camera.html")
    named, _, key = fragment.partition("/")
    # The iPhone app cannot join an operator's place: no code, and an address it leaves alone.
    assert named == place and link.json()["code"] is None
    phone = bearer(key)
    device = {"device": "b" * 32}
    # Not signed in anywhere: the key alone joins, and records.
    joined = locked.post(camera_path(place), headers=phone, json=device)
    assert joined.status_code == 201, joined.text
    recordings = camera_path(place, f"/{joined.json()['sensorId']}/recordings")
    recording = {"startedAt": "2026-12-27T08:00:00Z", "durationS": 12}
    made = locked.post(recordings, headers=phone, json=recording)
    assert made.status_code == 201, made.text
    capture = db.get_one(Capture, uuid.UUID(made.json()["captureId"]))
    assert capture.owner_id == FOUNDER_ACCOUNT_ID
    assert capture.metadata_["sceneId"] == place
    assert capture.metadata_["origin"] == "browser-camera"
    # The upload token is for that capture alone.
    token_ = bearer(made.json()["token"])
    file = {"filename": "recording.webm", "contentType": "video/webm", "bytes": 10}
    other = f"/api/v1/captures/{world.capture}/files"
    assert locked.post(other, headers=token_, json=file).status_code in (401, 404)
    mine = locked.post(f"/api/v1/captures/{capture.id}/files", headers=token_, json=file)
    assert mine.status_code == 201, mine.text
    # And the key opens nothing more: no reading, no other place, no further link.
    assert locked.get(f"{ROOT}/{place}/snapshot", headers=phone).status_code == 403
    assert locked.post(camera_path(place, "/link"), headers=phone).status_code == 403
    assert locked.post(camera_path(world.place), headers=phone, json=device).status_code in (
        403,
        404,
    )
    # A sensor of another place cannot be named.
    wrong = camera_path(place, f"/{uuid.uuid4()}/recordings")
    assert locked.post(wrong, headers=phone, json=recording).status_code == 404


def test_vision_joins_with_a_service_key_when_phone_attempts_are_exhausted(
    locked: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib
    import secrets

    settings = get_settings()
    live = secrets.token_urlsafe(32)
    monkeypatch.setattr(settings, "livekit_url", "ws://127.0.0.1:1")
    monkeypatch.setattr(
        settings, "api_service_keys", "live=" + hashlib.sha256(live.encode()).hexdigest()
    )
    monkeypatch.setattr(
        settings,
        "api_phone_app_key_hash",
        phone_key.hash_key(PHONE_KEY, salt=secrets.token_bytes(16), iterations=1000),
    )
    wrong = bearer(secrets.token_urlsafe(32))
    path = f"{ROOT}/{world.place}/token"
    worker = {"role": "worker", "worker": "vision"}
    for _ in range(ratelimit.PHONE_KEY.burst):
        assert locked.post("/api/v1/phone/check", headers=wrong).status_code == 401
    assert locked.post(path, headers=wrong, json=worker).status_code == 429
    assert locked.post(path, headers=bearer(live), json=worker).status_code == 200
    assert locked.delete(f"{ROOT}/{world.place}", headers=bearer(live)).status_code == 403
    assert locked.post("/api/v1/phone/check", headers=wrong).status_code == 429


def test_a_request_holds_one_database_connection(
    locked: TestClient, world: World, engine: Engine
) -> None:
    """The gate gives its connection back before the handler takes one. Holding both, as many
    requests as the pool has connections each waited for another's second one: a phone's scan
    and its upload stopped each other, and every request after them, until they timed out."""
    single = create_engine(engine.url, pool_size=1, max_overflow=0, pool_timeout=2)

    def session() -> Iterator[Session]:
        with Session(single, expire_on_commit=False) as made:
            yield made

    locked.app.dependency_overrides[_db] = session  # type: ignore[attr-defined]
    try:
        for path, headers in (
            (f"{ROOT}/{world.place}/snapshot", world.alice),
            (f"{ROOT}/{world.founder_place}/snapshot", OPERATOR),
            (f"/api/v1/captures/{world.capture}", world.alice),
        ):
            assert locked.get(path, headers=headers).status_code == 200, path
    finally:
        single.dispose()


def test_placement_attempts_are_private_bounded_and_separate_from_calibration(
    locked: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib
    import secrets

    live = secrets.token_urlsafe(32)
    monkeypatch.setattr(
        get_settings(), "api_service_keys", "live=" + hashlib.sha256(live.encode()).hexdigest()
    )
    path = f"{ROOT}/{world.place}"
    roster = locked.get(path + "/sensors", headers=world.alice).json()
    sensor = path + "/sensors/" + roster[0]["id"]
    url = sensor + "/placement-attempts"
    owner = world.alice
    viewer = bearer(
        locked.post(
            f"/api/v1/places/{world.place}/keys",
            headers=owner,
            json={"label": "Observer", "scopes": ["place:read", "place:view"], "ttlS": 3600},
        ).json()["key"]
    )
    assert locked.get(path + "/snapshot", headers=viewer).is_success
    assert locked.get(url, headers=owner).json() == []
    body: dict[str, Any] = {
        "decision": "geometry",
        "steps": [{"gate": "ratio", "values": {"ratio": 0.3}}],
    }
    for i in range(6):
        body["frames"] = i + 1
        assert locked.post(url, headers=bearer(live), json=body).is_success
    response = locked.get(url, headers=owner)
    assert "no-store" in response.headers["cache-control"]
    assert [r["frames"] for r in response.json()] == [3, 4, 5, 6]
    assert response.json()[-1] == body
    for headers in ({}, world.bob, viewer, bearer(live), OPERATOR):
        assert locked.get(url, headers=headers).status_code in (401, 403, 404)
    for headers in (owner, viewer, world.bob, {}):
        assert locked.post(url, headers=headers, json=body).status_code in (401, 403, 404)
    for suffix in ("", "/calibration"):
        assert "steps" not in locked.get(sensor + suffix, headers=owner).text
    assert locked.get(path + "/sensors", headers=owner).json() == roster
    for bad in (
        {"decision": "unknown text"},
        {"steps": [{"gate": "ratio", "values": {"ratio": "text"}}]},
        {"steps": [{"gate": "ratio", "values": {"unknown": 1}}]},
        {"steps": [{"gate": "ratio", "values": {}}] * 129},
    ):
        assert locked.post(url, headers=bearer(live), json=body | bad).status_code == 422
    own = f"{ROOT}/{world.founder_place}/sensors"
    sid = locked.get(own, headers=OPERATOR).json()[0]["id"]
    assert locked.get(f"{own}/{sid}/placement-attempts", headers=OPERATOR).is_success
