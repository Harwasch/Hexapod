"""A live scan's surface is saved in batches that ask the database once, not per piece."""

from __future__ import annotations

import base64
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.models.scene import Scene, SceneScan
from tests.test_phone_app_access import ADMIN
from tests.test_scan_mesh import client, mesh_place

__all__ = ["client"]


def pieces(sensor: str, count: int, expected: int = 0) -> list[dict[str, Any]]:
    return [
        {
            "op": "upsert",
            "element": {
                "id": f"mesh:{sensor}:{i}",
                "class": "chunk",
                "layer": "mesh",
                "pose": [0, 0, 0, 0, 0, 0, 1],
                "bounds": [0, 0, 0, 1, 1, 1],
                "provenance": "observed",
                "evidenceRefs": [sensor],
            },
            "previewBase64": base64.b64encode(b"piece").decode(),
            "expectedVersion": expected,
        }
        for i in range(count)
    ]


@contextmanager
def statements(db: Session) -> Iterator[list[str]]:
    seen: list[str] = []

    def note(*args: Any) -> None:
        seen.append(args[2])

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", note)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", note)


def path(head: Scene) -> str:
    return f"/api/v1/scenes/{head.id}/versions/batch"


def test_a_bigger_batch_takes_no_more_database_trips(client: TestClient, db: Session) -> None:
    head, scan, _ = mesh_place(db)
    sensor = str(scan.sensor_id)
    with statements(db) as small:
        assert client.post(path(head), headers=ADMIN, json=pieces(sensor, 2)).status_code == 200
    with statements(db) as large:
        rows = client.post(path(head), headers=ADMIN, json=pieces(str(sensor), 34)[2:]).json()
    assert [row["version"] for row in rows] == list(range(3, 35))
    assert len(large) == len(small) < 20


def test_a_batch_still_refuses_what_changed(client: TestClient, db: Session) -> None:
    head, scan, _ = mesh_place(db)
    sensor = str(scan.sensor_id)
    first = client.post(path(head), headers=ADMIN, json=pieces(sensor, 3)).json()
    # Written again from nothing: every piece is already there, and none is replaced.
    assert client.post(path(head), headers=ADMIN, json=pieces(sensor, 4)).status_code == 409
    key = f"mesh:{sensor}:0"
    again = pieces(sensor, 1, first[0]["version"])
    # Within one batch a later write sees the earlier one.
    stale = client.post(path(head), headers=ADMIN, json=[*again, *again])
    assert stale.status_code == 409
    gone = [{"op": "remove", "id": key, "expectedVersion": first[0]["version"]}, *pieces(sensor, 1)]
    done = client.post(path(head), headers=ADMIN, json=gone)
    assert [row["version"] for row in done.json()] == [4, 5]


def test_a_batch_for_a_deleted_scan_is_refused(client: TestClient, db: Session) -> None:
    head, scan, _ = mesh_place(db)
    sensor = str(scan.sensor_id)
    row = db.get(SceneScan, scan.id)
    assert row is not None
    row.deleted_at = datetime.now(tz=UTC)
    db.commit()
    assert client.post(path(head), headers=ADMIN, json=pieces(sensor, 2)).status_code == 409
    assert (
        client.post(path(head), headers=ADMIN, json=pieces(str(uuid.uuid4()), 2)).status_code == 200
    )
