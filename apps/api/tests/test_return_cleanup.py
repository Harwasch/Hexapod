"""First release return drill, including the operator's documented SQL."""

from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.account import Account, DeletionReceipt, Membership, Person
from app.models.base import utcnow
from app.services import full_delete


@pytest.mark.parametrize("path", ["scheduled", "operator"])
def test_return_cleanup(db: Session, path: str) -> None:
    # The shared fixture retains people across tests. Isolate these legacy bindings.
    db.execute(delete(Person))
    at = utcnow() - timedelta(days=8)
    peers = Account(kind="team")
    db.add(peers)
    db.flush()
    rows = {}
    blocked = set()
    for case in (
        "finished",
        "active",
        "team",
        "pending",
        "reassigned",
        "email",
        "missing",
        "place",
        "wrong_owner",
        "wrong_subject",
        "earlier",
        "new_login",
        "other_team",
        "linked",
        "other_home",
        "other_legacy",
        "staff",
        "scheduled_erasure",
    ):
        principal = uuid4().hex
        home = Account(
            kind="team" if case == "team" else "personal",
            principal_id=principal if case == "pending" else None,
            email="person@example.com" if case == "email" else None,
        )
        # A changed login on the old account and a new account for the old
        # login must independently protect their owners.
        if case == "reassigned":
            home.principal_id = uuid4().hex
        db.add(home)
        db.flush()
        person = Person(
            principal_id=principal,
            email="person@example.com",
            legacy_account_id=peers.id if case == "other_legacy" else home.id,
            last_account_id=peers.id if case == "other_home" else home.id,
        )
        db.add(person)
        db.flush()
        rows[case] = person.id
        db.add(Membership(account_id=home.id, person_id=person.id, role="owner"))
        db.flush()
        if case != "active":
            home.deleted_at = at
        if case == "new_login":
            db.add(Account(principal_id=principal))
        if case == "other_team":
            db.add(Membership(account_id=peers.id, person_id=person.id, role="viewer"))
        if case in ("pending", "reassigned"):
            blocked.add(home.id)
        if case == "staff":
            db.execute(text("INSERT INTO staff VALUES(:id,'support')"), {"id": person.id})
        if case == "scheduled_erasure":
            from app.models.privacy import AccountErasure

            db.add(
                AccountErasure(
                    account_id=home.id, person_id=person.id, subject=principal, requested_at=at
                )
            )
        if case == "linked":
            db.execute(
                text("INSERT INTO signin_links VALUES(:p,:id,'example',true,false)"),
                {"p": principal, "id": person.id},
            )
        if case != "missing":
            db.add(
                DeletionReceipt(
                    owner_id=peers.id if case == "wrong_owner" else home.id,
                    subject_id=peers.id if case == "wrong_subject" else home.id,
                    subject="place" if case == "place" else "account",
                    requested_at=at - timedelta(days=1) if case == "earlier" else at,
                    backups_clear_at=utcnow() + timedelta(days=7),
                )
            )
    db.commit()
    for _ in range(2):
        if path == "operator":
            guide = Path("../../docs/ACCOUNTS_GO_LIVE.md").read_text()
            query = guide.split("```sql\n", 1)[1].split("```", 1)[0]
            assert query.strip() == str(full_delete._RETURN_CLEANUP).strip()
            db.execute(text(query))
        else:
            full_delete.finish_accounts(
                db,
                settings=Settings(_env_file=None, organizations=False, data_export=False),
                blocked=blocked,
            )
        db.commit()
        assert set(db.scalars(select(Person.id))) == set(rows.values()) - {rows["finished"]}
        assert not db.scalar(
            select(Membership.person_id).where(Membership.person_id == rows["finished"])
        )
