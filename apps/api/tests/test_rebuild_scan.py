"""One more build of a finished scan, by hand."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Job
from app.models.enums import RunStatus
from app.models.scene import SceneScan
from app.scripts.rebuild_scan import rebuild
from app.services.errors import ConflictError
from tests.test_phone_app_access import PHONE
from tests.test_phone_on_demand import upload
from tests.test_scan_mesh import ROOT, client, stopped_scan

__all__ = ["client"]


def count(db: Session) -> int | None:
    return db.scalar(select(func.count()).select_from(Job))


def test_a_finished_scan_is_built_again(client: TestClient, db: Session) -> None:
    place, scan = stopped_scan(client)
    cid = uuid.UUID(upload(client, scan))
    made = client.post(f"{ROOT}/{place}/build", headers=PHONE, json={"scanId": str(scan)})
    first = db.get_one(Job, uuid.UUID(made.json()["buildJobId"]))

    with pytest.raises(ConflictError, match="queued or running"):
        rebuild(db, scan, apply=True)
    first.status = RunStatus.COMPLETE
    db.commit()

    assert rebuild(db, scan) is None and count(db) == 1
    job = rebuild(db, scan, apply=True)
    assert job is not None and job.id != first.id and count(db) == 2
    assert (job.recipe, job.capture_id) == ("photo-mesh", cid)
    assert job.params == {"quick": {"enabled": False}}
    # The scan still points at its own build, as the page shows it.
    assert db.get_one(SceneScan, scan).build_job_id == first.id


def test_a_refusal_never_names_the_upload(client: TestClient, db: Session) -> None:
    _, scan = stopped_scan(client)
    with pytest.raises(ConflictError, match="not a finished scan"):
        rebuild(db, scan, apply=True)
    with pytest.raises(ConflictError, match="no such scan"):
        rebuild(db, uuid.uuid4())
    cid = uuid.UUID(upload(client, scan))
    row = db.get_one(SceneScan, scan)
    row.capture_id = cid
    db.commit()
    rebuild(db, scan, apply=True)
    with pytest.raises(ConflictError) as refused:
        rebuild(db, scan, apply=True)
    assert str(cid) not in str(refused.value)
