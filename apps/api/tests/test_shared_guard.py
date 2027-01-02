"""Organization deletion is serialized with membership admission."""

from datetime import timedelta
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.models.base import utcnow
from app.models.scene import Scene, SceneScan
from app.services import place_retention
from tests.test_organization_rules import place
from tests.test_organizations import V, login, profile, team
from tests.test_organizations import api as api
from tests.test_organizations import sent as sent
from tests.test_team_exit import join


@pytest.mark.parametrize("kind", ["home", "team"])
@pytest.mark.parametrize("remove", [False, True])
def test_guard(api: TestClient, db: Session, sent: list[str], kind: str, remove: bool) -> None:
    h = login(api, "a")
    if kind == "team":
        h = team(api, h)
    other = join(api, sent, h, "b", "viewer")
    key = UUID(other["X-Organization"])
    sql = (
        "DELETE FROM accounts WHERE id=:k"
        if remove
        else "UPDATE accounts SET deleted_at=now() WHERE id=:k"
    )
    with pytest.raises(DBAPIError) as error:
        db.execute(text(sql), {"k": key})
    assert getattr(error.value.orig, "sqlstate", None) == "23514"
    assert (
        getattr(getattr(error.value.orig, "diag", None), "constraint_name", None)
        == "shared_organization"
    )
    db.rollback()


def test_owner_purge(api: TestClient, db: Session, sent: list[str]) -> None:
    h = team(api, login(api, "a"))
    join(api, sent, h, "b", "viewer")
    p = place(db, h["X-Organization"])
    key = p.id
    prior = utcnow() - timedelta(days=8)
    visit = SceneScan(scene_id=key, started_at=prior, stopped_at=prior, deleted_at=prior)
    db.add(visit)
    db.commit()
    assert api.delete(V + "/organization", headers=h).status_code == 202
    db.expire_all()
    future = utcnow() + timedelta(days=10)
    assert p.deleted_at and p.deleted_at > future
    assert visit.deleted_at and visit.deleted_at > future
    assert api.post(V + "/organization/cancel-deletion", headers=h).is_success
    db.expire_all()
    assert p.deleted_at is None and visit.deleted_at == prior
    assert api.delete(V + "/organization", headers=h).status_code == 202
    db.expire_all()
    visit_id = visit.id
    with pytest.raises(DBAPIError):
        db.execute(text("DELETE FROM scenes WHERE id=:k"), {"k": key})
    db.rollback()
    counts = place_retention.purge(db, future, write=True)
    assert counts["places"] == 1 and counts["accounts"] == 1
    db.commit()
    db.expire_all()
    assert not db.get(SceneScan, visit_id) and not db.get(Scene, key)


@pytest.mark.parametrize("first", ["join", "delete"])
def test_admission(api: TestClient, db: Session, first: str) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from time import monotonic, sleep

    a = profile(api, login(api, "a"))
    b = profile(api, login(api, "b"))
    keys = {"k": a["homeOrganizationId"], "p": b["id"]}
    sql = {
        "join": "INSERT INTO memberships(account_id,person_id,role,joined_at) VALUES (:k,:p,'viewer',now())",
        "delete": "UPDATE accounts SET deleted_at=now() WHERE id=:k",
    }
    second = "delete" if first == "join" else "join"
    started = Event()
    engine = db.get_bind()

    def race() -> str:
        with Session(engine) as other:
            other.execute(text("SET LOCAL lock_timeout='8s'"))
            started.set()
            try:
                other.execute(text(sql[second]), keys)
                other.commit()
            except DBAPIError as error:
                return str(getattr(error.orig, "sqlstate", None))
            return "committed"

    db.execute(text(sql[first]), keys)
    with ThreadPoolExecutor(1) as worker:
        result = worker.submit(race)
        assert started.wait(5)
        deadline = monotonic() + 5
        while not db.scalar(
            text("""SELECT EXISTS (SELECT FROM pg_stat_activity
             WHERE pg_backend_pid()=ANY(pg_blocking_pids(pid)))""")
        ):
            if result.done() or monotonic() >= deadline:
                db.rollback()
                pytest.fail("Admission and deletion must serialize")
            sleep(0.01)
        db.commit()
        assert result.result(10) == "23514"


def test_guard_problem(
    api: TestClient, db: Session, sent: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import account_deletion

    h = team(api, login(api, "a"))
    join(api, sent, h, "b", "viewer")

    def schedule(session: Session, key: UUID, *, explicit_team: bool) -> None:
        session.execute(text("UPDATE accounts SET deleted_at=now() WHERE id=:k"), {"k": key})
        raise AssertionError

    monkeypatch.setattr(account_deletion, "request", schedule)
    response = api.delete(V + "/organization", headers=h)
    assert response.status_code == 409
    assert response.json()["code"] == "shared_organization"


def test_member_lifetime(api: TestClient, db: Session, sent: list[str]) -> None:
    h = login(api, "a")
    member = join(api, sent, h, "b", "viewer")
    person = profile(api, member)["id"]
    key = member["X-Organization"]
    place_id = place(db, key).id
    db.execute(text("UPDATE scenes SET deleted_at=now() WHERE id=:id"), {"id": place_id})
    db.execute(text("DELETE FROM scenes WHERE id=:id"), {"id": place_id})
    db.execute(text("UPDATE people SET deleted_at=now() WHERE id=:id"), {"id": person})
    db.execute(text("UPDATE accounts SET deleted_at=now() WHERE id=:id"), {"id": key})
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE people SET deleted_at=NULL WHERE id=:id"), {"id": person})
    db.rollback()
