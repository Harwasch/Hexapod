from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from tests.test_scan_lockdown import bearer, token
from tests.test_signin import ME, SITE
from tests.test_signin import api as api


def test_policy_recovery(api: TestClient, db: Session) -> None:
    sid, sub = uuid4().hex, uuid4().hex
    db.execute(
        text(
            "INSERT INTO signin_sessions VALUES (:sid,:sub,now(),now()+interval '1 day','primary')"
        ),
        dict(sid=sid, sub=sub),
    )
    db.commit()
    h = bearer(token(sub, email="one@example.com", iss=SITE, aud=SITE, sid=sid))
    assert api.post(ME + "/age", headers=h, json={"confirmed": True}).is_success
    path = "/api/v1/people/me"
    profile = api.get(path, headers=h).json()
    key = profile["organization"]["id"]
    db.execute(
        text("INSERT INTO signin_policy(account_id,require_two) VALUES (:id,true)"), {"id": key}
    )
    db.commit()
    assert api.get(path, headers=h).json()["missingPolicy"] == "two_step_required"
    assert api.get("/api/v1/scenes", headers=h).status_code == 403
    db.execute(text("UPDATE signin_sessions SET method='passkey' WHERE sid=:sid"), {"sid": sid})
    db.commit()
    assert not api.get(path, headers=h).json()["missingPolicy"]
