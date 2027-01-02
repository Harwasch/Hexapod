"""An earlier build's model can be shown again when a rebuild came out worse."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Job
from app.models.enums import RunStatus
from app.models.scene import ScenePreview
from app.scripts import show_model
from app.services import blob_store, mesh_repaint
from app.services.errors import ConflictError
from app.worker import mesh_publish
from tests.test_scan_mesh import block_files, levels, mesh_place, with_blocks
from tests.worker_stages import tiny_glb


@pytest.fixture(autouse=True)
def roomy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(show_model, "available_mb", lambda: 4096)


def built(db: Session, capture: uuid.UUID, made: Path) -> uuid.UUID:
    job = Job(
        id=uuid.uuid4(),
        capture_id=capture,
        recipe="photo-mesh",
        recipe_version="1",
        params={},
        status=RunStatus.COMPLETE,
        provider="modal",
    )
    db.add(job)
    db.flush()
    mesh_publish.publish(db, capture, job.id, made)
    db.commit()
    return job.id


def shown(db: Session, place: uuid.UUID) -> dict[int | None, tuple[str, bytes]]:
    found = {}
    for e in mesh_repaint.models(db, place):
        row = db.get_one(ScenePreview, (place, e.version))
        assert e.url == f"/api/v1/scenes/{place}/previews/{e.version}"
        found[e.lod] = (e.evidence_refs[2], blob_store.read(row))
    return found


def test_an_earlier_model_comes_back_without_the_new_blocks(db: Session, tmp_path: Path) -> None:
    head, _, capture = mesh_place(db)
    first = built(db, capture.id, levels(tmp_path / "a", [0, 1]))
    second = built(db, capture.id, with_blocks(levels(tmp_path / "b", [0, 1, 2])))
    before = shown(db, head.id)
    assert {build for build, _ in before.values()} == {str(second)}

    assert len(show_model.show(db, first)) == 4  # two levels back; the third and blocks out
    assert shown(db, head.id) == before and len(block_files(db, head.id)) == 1

    show_model.show(db, first, apply=True)
    assert shown(db, head.id) == {0: (str(first), tiny_glb(10)), 1: (str(first), tiny_glb(20))}
    assert block_files(db, head.id) == []

    # Shown already: nothing is written again, and nothing was lost of the other build.
    versions = len(db.scalars(select(ScenePreview.version)).all())
    assert all("shown now" in line for line in show_model.show(db, first, apply=True))
    assert len(db.scalars(select(ScenePreview.version)).all()) == versions
    show_model.show(db, second, apply=True)
    assert shown(db, head.id) == before


def test_what_cannot_be_shown_is_refused(db: Session, tmp_path: Path) -> None:
    head, scan, capture = mesh_place(db)
    first = built(db, capture.id, levels(tmp_path / "a", [0, 1]))
    with pytest.raises(ConflictError, match="not the build of a scan"):
        show_model.show(db, uuid.uuid4())
    scan.pose = [5.0, *scan.pose[1:]]
    db.commit()
    built(db, capture.id, levels(tmp_path / "b", [0, 1]))
    before = shown(db, head.id)
    with pytest.raises(ConflictError, match="moved"):
        show_model.show(db, first, apply=True)
    db.rollback()
    assert shown(db, head.id) == before
