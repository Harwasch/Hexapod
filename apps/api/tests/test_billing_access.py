"""Plan enforcement on ordinary routes and at the point that admits new work."""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from typing import Literal
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Capture, CaptureFile
from app.models.account import Account, Membership, PlaceShare
from app.models.base import utcnow
from app.models.enums import CaptureKind, UploadStatus
from app.models.scene import Scene, Sensor
from app.schemas.capture import CaptureFileComplete, CaptureFileCreate
from app.services import captures, handoff, place_keys, usage
from app.services import entitlements as rights
from app.services.errors import InvalidInputError
from app.services.ratelimit import RateLimited
from tests.rlson import read_scope_cost
from tests.test_billing_limits import options
from tests.test_organization_rules import place
from tests.test_organizations import V, accept, issue, login, profile, team
from tests.test_organizations import api as api
from tests.test_organizations import sent as sent
from tests.test_query_counts import counting
from tests.test_scan_lockdown import bearer


def enable(api: TestClient) -> Settings:
    s: Settings = api.app.state.settings  # type: ignore[attr-defined]
    s.billing = "test"
    s.billing_plans = options().billing_plans
    return s


def test_gate(api: TestClient, db: Session, engine: Engine, sent: list[str]) -> None:
    s = enable(api)
    a = team(api, login(api, "a"))
    b = login(api, "b")
    c = login(api, "c")
    org = db.get_one(Account, UUID(a["X-Organization"]))
    issue(api, a, "c")
    invite = sent[-1]
    issue(api, a, "b")
    assert accept(api, b, sent[-1]).is_success
    b["X-Organization"] = a["X-Organization"]
    p = place(db, org.id)
    db.add(PlaceShare(account_id=org.id, scene_id=p.id, email="c@example.com", role="editor"))
    db.info["audit"] = {"actor_kind": "system"}
    _, key = place_keys.issue(
        db, owner_id=org.id, scene_id=p.id, label="video", scopes=["sensor:publish"]
    )
    cap = Capture(owner_id=org.id, slug=uuid4().hex, name="scan", kind=CaptureKind.VIDEO)
    db.add(cap)
    rights.save_state(s, org, {"status": "Past due", "grace_end": int(utcnow().timestamp()) - 1})
    db.commit()
    path = V + f"/places/{p.id}"
    for h, expected in [(a, 403), (c, 404)]:
        assert api.patch(path, headers=h, json={"name": "New"}).status_code == expected
    assert api.post(path + "/browser-camera", headers=bearer(key), json={}).status_code == 403
    assert (
        api.post(
            V + f"/scenes/{p.id}/token", headers=bearer(key), json={"role": "sensor"}
        ).status_code
        == 403
    )
    upload = handoff.issue(handoff.key_for(s), cap.id, now=int(time.time()))
    assert (
        api.post(V + f"/captures/{cap.id}/files", headers=bearer(upload), json={}).status_code
        == 403
    )
    assert accept(api, c, invite).status_code == 403
    with counting(engine) as sql:
        assert api.get(V + f"/scenes/{p.id}", headers=a).is_success
    assert len(sql) <= 5 + read_scope_cost(sql)
    assert api.delete(path, headers=a).status_code == 204
    assert api.post(path + "/restore", headers=a).status_code == 403
    assert api.post(V + "/organization/leave", headers=a).status_code == 409
    org.suspended_at = utcnow()
    db.commit()
    assert api.post(V + "/organization/leave", headers=b).status_code == 204
    assert api.patch(V + "/organization", headers=a, json={"name": "New"}).status_code == 403
    s.billing = "off"
    org.suspended_at = None
    db.commit()
    assert api.post(path + "/restore", headers=a).is_success


def test_seats(api: TestClient, db: Session, sent: list[str], engine: Engine) -> None:
    s = enable(api)
    a = team(api, login(api, "a"))
    org = UUID(a["X-Organization"])
    rights.purchase_order(db, s, org, "team", staff=uuid4())
    db.commit()
    for name in ("b", "c"):
        issue(api, a, name)
    users = [login(api, n) for n in ("b", "c")]
    barrier = Barrier(2)

    def join(i: int) -> int:
        barrier.wait()
        return accept(api, users[i], sent[i]).status_code

    with counting(engine) as sql, ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(join, range(2))) == [200, 429]
    assert sum("FROM accounts" in q and "FOR UPDATE" in q for q in sql) == 2
    assert db.scalar(select(func.count()).where(Membership.account_id == org)) == 2
    s.billing = "off"
    assert 200 in [accept(api, users[i], sent[i]).status_code for i in range(2)]


def storage() -> Mock:
    store = Mock()
    store.create_multipart.return_value = "upload"
    store.presign_part.return_value = "https://example.com"
    return store


@pytest.mark.parametrize("kind", ["storage", "build", "scan", "place"])
def test_race(
    db: Session, engine: Engine, kind: Literal["build", "scan", "storage", "place"]
) -> None:
    s = options()
    s.billing_plans["team"].places = 1
    s.billing_plans["team"].daily_scans = 1
    org = Account()
    db.add(org)
    db.commit()
    rights.purchase_order(db, s, org.id, "team", staff=uuid4())
    ids = [uuid4(), uuid4()]
    db.add_all(
        Capture(id=k, owner_id=org.id, slug=k.hex, name="test", kind=CaptureKind.VIDEO) for k in ids
    )
    db.commit()
    barrier = Barrier(2)

    def spend(k: UUID) -> bool:
        with Session(engine) as conn:
            conn.info["billing"] = s
            conn.connection()
            barrier.wait()
            try:
                if kind == "storage":
                    captures.register_file(
                        conn, storage(), k, CaptureFileCreate(filename="x", bytes=6)
                    )
                elif kind == "place":
                    usage.admit_new_place(conn, s, org.id)
                    conn.add(Scene(owner_id=org.id, name="place"))
                else:
                    usage.spend(conn, s, org.id, kind)
                conn.commit()
                return True
            except RateLimited:
                return False

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(spend, ids)) == [False, True]


def test_bytes(db: Session) -> None:
    s = options()
    org = Account()
    db.add(org)
    db.commit()
    rights.purchase_order(db, s, org.id, "team", staff=uuid4())
    c = Capture(owner_id=org.id, slug=uuid4().hex, name="test", kind=CaptureKind.VIDEO)
    db.add(c)
    db.commit()
    db.info["billing"] = s
    store = storage()
    with pytest.raises(InvalidInputError):
        captures.register_file(db, store, c.id, CaptureFileCreate(filename="x"))
    file = captures.register_file(db, store, c.id, CaptureFileCreate(filename="x", bytes=10)).file
    store.complete_multipart.return_value.size = 11
    store.complete_multipart.return_value.etag = "test"
    with pytest.raises(InvalidInputError):
        captures.complete_file(
            db,
            store,
            c.id,
            file.id,
            CaptureFileComplete.model_validate({"parts": [{"partNumber": 1, "etag": "part"}]}),
        )
    store.delete_object.assert_called_once()
    assert db.get_one(CaptureFile, file.id).status == UploadStatus.ABORTED
    captures.register_file(db, store, c.id, CaptureFileCreate(filename="retry", bytes=10))


def test_camera_and_restore(api: TestClient, db: Session) -> None:
    s = enable(api)
    s.browser_camera = "on"
    h = login(api, "a")
    org = db.get_one(Account, UUID(profile(api, h)["organization"]["id"]))
    s.billing_plans["team"].places = 1
    s.billing_plans["team"].daily_scans = 0
    rights.purchase_order(db, s, org.id, "team", staff=uuid4())
    p = place(db, org.id)
    old = place(db, org.id)
    old.deleted_at = utcnow() - timedelta(seconds=1)
    sen = Sensor(scene_id=p.id, name="camera", kind="browser", simulated=False)
    db.add(sen)
    db.commit()
    assert api.post(V + f"/places/{old.id}/restore", headers=h).status_code == 429
    recording = V + f"/places/{p.id}/browser-camera/{sen.id}/recordings"
    payload = {"startedAt": utcnow().isoformat(), "durationS": 1}
    assert api.post(recording, headers=h, json=payload).status_code == 429
    s.billing = "off"
    s.customer_max_places = s.customer_daily_scans = 0
    assert api.post(V + f"/places/{old.id}/restore", headers=h).is_success
    assert api.post(recording, headers=h, json=payload).is_success


def test_other_uploads(api: TestClient, db: Session) -> None:
    from app.models.scene import SceneScan
    from app.schemas.scene import SegmentCreate, SegmentMember
    from app.services import bundle_segments, capture_bundles
    from app.storage import get_storage
    from tests.test_request_organizations import VIDEO
    from tests.test_request_videos import FORM
    from tests.test_scan_requests import URL

    store = storage()
    api.app.dependency_overrides[get_storage] = lambda: store  # type: ignore[attr-defined]
    s = enable(api)
    h = login(api, "owner")
    org = db.get_one(Account, UUID(profile(api, h)["organization"]["id"]))
    rights.purchase_order(db, s, org.id, "team", staff=uuid4())
    db.commit()
    link = {"token": api.post(URL, headers=h, json=FORM).json()["video"]}
    assert api.post(VIDEO, json=link | {"size": 11}).status_code == 429
    assert api.post(VIDEO, json=link | {"size": 5}).is_success
    assert api.post(VIDEO, json=link | {"size": 6}).is_success
    assert usage.stored_bytes(db, org.id) == 6
    db.info["billing"] = s
    p = place(db, org.id)
    visit = SceneScan(scene_id=p.id)
    c = Capture(owner_id=org.id, slug=uuid4().hex, name="test", kind=CaptureKind.VIDEO)
    db.add_all([visit, c])
    db.commit()
    payload = SegmentCreate(bytes=2048, members=[SegmentMember(path="a", bytes=2)])
    with pytest.raises(RateLimited):
        bundle_segments.register(db, store, visit.id, uuid4(), payload, None, phone=False)
    s.billing_plans["team"].storage_bytes = 2058
    bundle_segments.register(db, store, visit.id, uuid4(), payload, None, phone=False)
    registered = captures.register_file(db, store, c.id, CaptureFileCreate(filename="x", bytes=4))
    file = db.get_one(CaptureFile, registered.file.id)
    assert usage.stored_bytes(db, org.id) == 2058
    with pytest.raises(RateLimited):
        capture_bundles.restart(db, store, c, file, CaptureFileCreate(filename="x", bytes=5))
    capture_bundles.restart(db, store, c, file, CaptureFileCreate(filename="x", bytes=4))
    rights.save_state(s, org, {"status": "Read only"})
    db.commit()
    assert api.post(VIDEO + "/finish", json=link | {"parts": ["a"]}).status_code == 403
    assert api.post(VIDEO, json=link | {"size": 1}).status_code == 403


def test_claim(api: TestClient, db: Session) -> None:
    from app.models.account import GUEST_ACCOUNT_ID
    from app.services import guest_scans

    s = enable(api)
    h = login(api, "owner")
    org = db.get_one(Account, UUID(profile(api, h)["organization"]["id"]))
    rights.purchase_order(db, s, org.id, "team", staff=uuid4())
    p = place(db, GUEST_ACCOUNT_ID)
    c = Capture(
        owner_id=p.owner_id,
        slug=uuid4().hex,
        name="test",
        kind=CaptureKind.VIDEO,
        metadata_={"origin": "browser-camera", "sceneId": str(p.id)},
    )
    db.add(c)
    db.commit()
    captures.register_file(
        db, storage(), c.id, CaptureFileCreate(filename="recording.mp4", bytes=11)
    )
    db.info["billing"] = s
    with pytest.raises(RateLimited):
        guest_scans.claim(db, s, p, org.id)
    db.rollback()
    assert p.owner_id == GUEST_ACCOUNT_ID
    s.billing_plans["team"].storage_bytes = 11
    s.billing_plans["team"].daily_scans = 0
    with pytest.raises(RateLimited):
        guest_scans.claim(db, s, p, org.id)
    db.rollback()
    s.billing = "off"
    s.customer_daily_scans = 0
    guest_scans.claim(db, s, p, org.id)
    assert p.owner_id == org.id


def test_query_count(api: TestClient, db: Session, engine: Engine) -> None:
    from tests.test_organization_rules import test_request_costs

    enable(api)
    test_request_costs(api, db, engine)


def test_locked_checks(db: Session, engine: Engine) -> None:
    from app.models.account import Person
    from app.services.errors import ForbiddenError

    s = options()
    db.info["billing"] = s
    who = Person(principal_id=uuid4().hex)
    org = Account(principal_id=who.principal_id)
    db.add_all([org, who])
    db.commit()
    rights.purchase_order(db, s, org.id, "team", staff=uuid4())
    db.commit()
    assert usage.personal_plan(db, who.id, s) == "team"
    for check in ("build", "scan", "storage", "place"):
        with counting(engine) as queries:
            if check == "storage":
                usage.admit_storage(db, org.id, 10)
            elif check == "place":
                usage.admit_new_place(db, s, org.id)
            elif check == "build":
                usage.spend(db, s, org.id, "build")
            else:
                usage.spend(db, s, org.id, "scan")
        assert any("accounts" in q and "FOR UPDATE" in q for q in queries)
    rights.save_state(s, org, {"status": "Read only"})
    db.commit()
    with pytest.raises(ForbiddenError):
        usage.spend(db, s, org.id, "scan")
    rights.save_state(s, org, {})
    org.deleted_at = utcnow()
    db.commit()
    with pytest.raises(ForbiddenError):
        usage.admit_storage(db, org.id, 1)


def test_off_with_legacy_seat_limit(api: TestClient, sent: list[str]) -> None:
    s = api.app.state.settings  # type: ignore[attr-defined]
    s.organization_plans = {"default": {"seats": 1}}
    a = team(api, login(api, "a"))
    issue(api, a, "b")
    assert accept(api, login(api, "b"), sent[-1]).is_success


def test_delete_and_leave(api: TestClient, db: Session) -> None:
    from tests.test_organization_rules import signed

    s = enable(api)
    h = signed("a", auth_time=int(time.time()), emailVerified=True)
    assert api.post(V + "/me/age", headers=h, json={"confirmed": True}).is_success
    home = UUID(profile(api, h)["organization"]["id"])
    a = team(api, h)
    org = db.get_one(Account, UUID(a["X-Organization"]))
    org.suspended_at = utcnow()
    db.commit()
    assert api.delete(V + "/organization", headers=a).status_code == 202
    other = login(api, "personal")
    account = db.get_one(Account, UUID(profile(api, other)["organization"]["id"]))
    assert account.id != home
    rights.save_state(s, account, {"status": "Cancelled"})
    account.suspended_at = utcnow()
    db.commit()
    assert api.delete(V + "/me", headers=other).status_code == 202


def test_inactive_upload_context(db: Session, engine: Engine) -> None:
    s = options()
    s.billing = "off"
    db.info["billing"] = s
    with counting(engine) as sql:
        usage.admit_storage(db, uuid4(), None)
    assert not sql


def test_ordinary_route_matrix(
    api: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Repeat core's 497-route walk with billing enabled at the gate."""
    from tests.test_organizations import test_every_operation_by_role_and_place

    enable(api)
    test_every_operation_by_role_and_place(api, db, monkeypatch)
