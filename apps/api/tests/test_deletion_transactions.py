"""Concurrent membership changes and account closure in separate transactions."""

from concurrent.futures import Future, ThreadPoolExecutor
from threading import Barrier
from time import monotonic, sleep
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event, select, text
from sqlalchemy.orm import Session

from app.models.account import Account, Membership, Person
from app.models.base import utcnow
from tests.test_organizations import V, accept, issue, login, profile, team
from tests.test_organizations import api as api
from tests.test_organizations import sent as sent
from tests.test_ownership_choices import home


def release_when_blocked(db: Session, future: Future[Any]) -> None:
    deadline = monotonic() + 10
    try:
        while not future.done() and monotonic() < deadline:
            db.execute(text("select pg_stat_clear_snapshot()"))
            if db.scalar(
                text(
                    "SELECT EXISTS(SELECT FROM pg_stat_activity WHERE datname=current_database() "
                    "AND pg_backend_pid()=ANY(pg_blocking_pids(pid)))"
                )
            ):
                return
            sleep(0.02)
        pytest.fail("Expected the second transaction to wait for the first")
    finally:
        db.commit()


@pytest.mark.parametrize("operation", ["create", "cancel", "delete", "join"])
def test_locked_exit(api: TestClient, db: Session, operation: str) -> None:
    a = home(api)
    who = UUID(profile(api, a)["id"])
    if operation == "create":
        db.get_one(Person, who, with_for_update=True)
        org = Account(kind="team", name="Team")
        db.add(org)
        db.flush()
        db.add(Membership(person_id=who, account_id=org.id, role="owner"))
    elif operation == "join":
        t = team(api, login(api, "b"))
        org = db.get_one(Account, UUID(t["X-Organization"]), with_for_update=True)
        db.get_one(Person, who, with_for_update=True)
        db.add(Membership(person_id=who, account_id=org.id, role="editor"))
    else:
        t = team(api, a)
        assert api.delete(V + "/organization", headers=t).is_success
        if operation == "cancel":
            org = db.get_one(Account, UUID(t["X-Organization"]), with_for_update=True)
            org.deleted_at = None
        else:
            org = db.get_one(Account, UUID(t["X-Organization"]))
            db.get_one(Person, who, with_for_update=True).deleted_at = utcnow()
    db.flush()
    with ThreadPoolExecutor(max_workers=1) as pool:
        if operation == "delete":
            pending = pool.submit(api.post, V + "/organization/cancel-deletion", headers=t)
        else:
            pending = pool.submit(api.delete, V + "/me", headers=a)
        release_when_blocked(db, pending)
        code = pending.result().status_code
    db.expire_all()
    if operation == "delete":
        assert code == 404 and org.deleted_at
    elif operation == "cancel":
        assert code == 202 and org.deleted_at and db.get_one(Person, who).deleted_at
    else:
        assert code == 409 and not org.deleted_at and not db.get_one(Person, who).deleted_at


def test_crossed_homes(api: TestClient, db: Session, engine: Engine, sent: list[str]) -> None:
    a = home(api)
    b = login(api, "b")
    b = b | {"X-Organization": profile(api, b)["homeOrganizationId"]}
    issue(api, a, "b", "owner")
    assert accept(api, b, sent[-1]).is_success
    issue(api, b, "a", "owner")
    assert accept(api, a, sent[-1]).is_success
    barrier = Barrier(2)
    queries: list[str] = []

    def synchronize(conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        if "FOR UPDATE" in statement and "FROM accounts" in statement and conn not in seen:
            seen.add(conn)
            queries.append(statement)
            barrier.wait(timeout=15)

    seen: set[Any] = set()
    event.listen(engine, "before_cursor_execute", synchronize)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            requests = [pool.submit(api.delete, V + "/me", headers=h) for h in (a, b)]
            assert [r.result().status_code for r in requests] == [202, 202]
    finally:
        event.remove(engine, "before_cursor_execute", synchronize)
    assert len(queries) == 2 and all(
        "ORDER BY accounts.id" in sql and "DESC" not in sql for sql in queries
    )
    assert not db.scalar(
        select(Account).where(Account.kind == "team", Account.deleted_at.is_(None))
    )
