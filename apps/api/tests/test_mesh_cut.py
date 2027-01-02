"""Finished models published before builds cut them get their detail blocks without a rebuild."""

from __future__ import annotations

import sys
import uuid
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from app.models.scene import ScenePreview
from app.schemas import scene as s
from app.scripts import cut_models
from app.services import blob_store, mesh_cut, mesh_repaint
from app.services.errors import ConflictError
from app.worker import mesh_publish
from tests.test_scan_mesh import BLOCKS, block_files, levels, mesh_place, with_blocks
from tests.worker_stages import tiny_glb


def published(
    db: Session, tmp_path: Path, lods: list[int] | None = None, *, blocks: bool = False
) -> uuid.UUID:
    head, _, capture = mesh_place(db)
    made = levels(tmp_path / uuid.uuid4().hex, lods or [0, 1])
    mesh_publish.publish(db, capture.id, uuid.uuid4(), with_blocks(made) if blocks else made)
    db.commit()
    return head.id


def cut(data: bytes) -> tuple[bytes, int]:
    assert data == tiny_glb(20)  # the finest level
    return BLOCKS, 7


def by_level(db: Session, place: uuid.UUID) -> dict[int | None, s.ElementRead]:
    return {e.lod: e for e in mesh_repaint.models(db, place)}


def test_a_cut_model_is_as_if_its_build_had_cut_it(db: Session, tmp_path: Path) -> None:
    place, built = published(db, tmp_path), published(db, tmp_path, blocks=True)
    before = by_level(db, place)
    (level,) = mesh_cut.uncut(db, place)
    assert level == before[1]

    def never(_: bytes) -> tuple[bytes, int]:
        raise AssertionError("a dry run costs nothing")

    dry = mesh_cut.cut(db, place, level, apply=False, cutter=never)
    assert dry is not None and dry.new is None and block_files(db, place) == []

    done = mesh_cut.cut(db, place, level, apply=True, cutter=cut)
    (made,), (wanted,) = block_files(db, place), block_files(db, built)
    assert done is not None and (done.new, done.blocks) == (made.version, 7)
    assert made.id == level.id.replace("lod1", "blocks")
    assert made.url == f"/api/v1/scenes/{place}/previews/{made.version}"
    # Nothing of its own: no level changes, and it belongs to the same build and moment.
    assert by_level(db, place) == before
    assert made.created_at == level.created_at
    assert made.evidence_refs == before[0].evidence_refs
    assert (made.pose, made.triangles) == (level.pose, level.triangles)
    own = {"id", "url", "version", "evidence_refs", "created_at", "received_ms"}
    mine, theirs = made.model_dump(), wanted.model_dump()
    assert {k for k in mine if mine[k] != theirs[k]} <= own
    row = db.get(ScenePreview, (place, made.version))
    assert row is not None and blob_store.read(row) == BLOCKS
    assert mesh_cut.uncut(db, place) == []


def test_models_that_need_no_cut_are_left_alone(db: Session, tmp_path: Path) -> None:
    assert mesh_cut.uncut(db, published(db, tmp_path, blocks=True)) == []
    assert mesh_cut.uncut(db, published(db, tmp_path, [0])) == []


def test_a_model_replaced_while_it_was_cut_is_left_alone(db: Session, tmp_path: Path) -> None:
    place = published(db, tmp_path)
    (level,) = mesh_cut.uncut(db, place)

    def meanwhile(data: bytes) -> tuple[bytes, int]:
        assert mesh_cut.cut(db, place, level, apply=True, cutter=cut) is not None
        return cut(data)

    with pytest.raises(ConflictError):
        mesh_cut.cut(db, place, level, apply=True, cutter=meanwhile)
    db.rollback()
    assert len(block_files(db, place)) == 1


def test_the_script_cuts_on_modal_and_can_undo(
    db: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    place = published(db, tmp_path)
    asked: list[tuple[str, str]] = []

    def from_name(app: str, name: str) -> SimpleNamespace:
        asked.append((app, name))
        return SimpleNamespace(remote=cut)

    fake = SimpleNamespace(Function=SimpleNamespace(from_name=from_name))
    monkeypatch.setitem(sys.modules, "modal", fake)
    monkeypatch.setattr("app.db.get_session_factory", lambda: lambda: nullcontext(db))
    monkeypatch.setattr(cut_models, "die_first", lambda: None)
    monkeypatch.setattr(cut_models, "available_mb", lambda: 4096)

    cut_models.main(["--place", str(place)])
    assert asked == [] and block_files(db, place) == []
    cut_models.main(["--place", str(place), "--apply"])
    cut_models.main(["--place", str(place), "--apply"])
    assert asked == [("twin-pipeline", "cut_model")] and len(block_files(db, place)) == 1

    cut_models.main(["--place", str(place), "--undo"])
    assert len(block_files(db, place)) == 1
    cut_models.main(["--place", str(place), "--undo", "--apply"])
    assert block_files(db, place) == [] and len(by_level(db, place)) == 2
    # It can be cut again.
    cut_models.main(["--place", str(place), "--apply"])
    assert len(block_files(db, place)) == 1
    assert capsys.readouterr().out.count(cut_models.DONE) == 6


def test_a_place_must_be_named() -> None:
    with pytest.raises(SystemExit):
        cut_models.main([])
