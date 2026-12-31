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
    p = place(db, org.id)
    db.add(PlaceShare(account_id=org.id, scene_id=p.id, email="c@example.com", role="editor"))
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
    assert len(sql) <= 5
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


def test_seats(api: TestClient, db: Session, sent: list[str]) -> None:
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

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(join, range(2))) == [200, 429]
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
    assert (
        api.post(
            V + f"/places/{p.id}/browser-camera/{sen.id}/recordings",
            headers=h,
            json={"startedAt": utcnow().isoformat(), "durationS": 1},
        ).status_code
        == 429
    )
