"""The history routes check current visibility within the released round-trip budget."""

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from app.api.v1 import scenes
from app.models.base import utcnow
from app.models.scene import Scene
from app.services.errors import NotFoundError
from tests.test_query_counts import counting


@pytest.mark.parametrize("route", ["events", "versions", "activity"])
def test_history_reads(db: Session, engine: Engine, route: str) -> None:
    room = Scene(name="Room")
    db.add(room)
    db.commit()
    key = room.id
    db.expunge_all()

    def read() -> None:
        if route == "events":
            assert scenes.events(key, db) == []
        else:
            for reader in scenes.snapshot_reader(db):
                if route == "versions":
                    assert scenes.versions(key, reader) == []
                else:
                    assert scenes.scene_activity(key, reader).spans == []

    with counting(engine) as statements:
        read()
    assert len(statements) == (4 if route == "activity" else 2)
    db.add(room)
    room.deleted_at = utcnow()
    db.add(Scene(name="Other"))
    db.commit()
    with pytest.raises(NotFoundError):
        read()


def test_history_snapshot(db: Session) -> None:
    for reader in scenes.snapshot_reader(db):
        assert reader.scalar(text("SHOW transaction_isolation")) == "repeatable read"
        assert reader.scalar(text("SHOW transaction_read_only")) == "on"
    assert db.scalar(text("SHOW transaction_read_only")) == "off"
