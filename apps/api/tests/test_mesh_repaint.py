"""Finished models published with orange patches are repaired without a rebuild."""

from __future__ import annotations

import sys
import uuid
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from app.models.scene import ScenePreview
from app.scripts import repaint_models
from app.services import blob_store, mesh_repaint
from app.services.errors import ConflictError
from app.worker import mesh_publish
from app.worker.pipeline_bridge import PIPELINE_DIR, paint_gaps
from tests.test_scan_mesh import block_files, levels, mesh_place, with_blocks

sys.path.append(str(PIPELINE_DIR / "tests"))
from test_paint_gaps import (  # type: ignore[import-not-found]
    ORANGE,
    WALL,
    grid,
    pack,
    seen,
)


def published(db: Session, tmp_path: Path) -> uuid.UUID:
    """A place whose finished model has a coarse level with an orange hole, and a fine
    level with no texture at all."""
    head, _, capture = mesh_place(db)
    directory = with_blocks(levels(tmp_path / "real", [0, 1]))
    (directory / "lod0.glb").write_bytes(pack(*grid()))
    mesh_publish.publish(db, capture.id, uuid.uuid4(), directory)
    db.commit()
    return head.id


def content(db: Session, place: uuid.UUID, version: int) -> bytes:
    row = db.get(ScenePreview, (place, version))
    assert row is not None
    return blob_store.read(row)


def test_a_published_model_is_repaired_in_place(db: Session, tmp_path: Path) -> None:
    place = published(db, tmp_path)
    before = {e.lod: e for e in mesh_repaint.models(db, place)}

    (dry,) = [r for e in before.values() if (r := mesh_repaint.repaint(db, place, e, apply=False))]
    assert (dry.new, dry.painted, dry.dropped) == (None, 32, 1)
    assert {e.lod: e for e in mesh_repaint.models(db, place)} == before
    assert block_files(db, place)

    (done,) = [r for e in before.values() if (r := mesh_repaint.repaint(db, place, e, apply=True))]
    # The blocks cut from it would still show the old colours.
    assert block_files(db, place) == []
    after = {e.lod: e for e in mesh_repaint.models(db, place)}
    assert after[1] == before[1]
    old, new = before[0], after[0]
    assert done.new == new.version > old.version
    assert new.url == f"/api/v1/scenes/{place}/previews/{new.version}"
    assert (old.triangles, new.triangles) == (10, 9)
    # The same model from the same moment: the timeline gains nothing.
    same = {"version", "url", "triangles"}
    assert new.model_dump(exclude=same) == old.model_dump(exclude=same)
    _, colours = seen(content(db, place, new.version))
    assert abs(colours - WALL).max() < 12
    # The replaced file is still there.
    _, kept = seen(content(db, place, old.version))
    assert (abs(kept - ORANGE).max(1) < 12).any()

    assert all(
        mesh_repaint.repaint(db, place, e, apply=True) is None
        for e in mesh_repaint.models(db, place)
    )


def test_a_model_replaced_meanwhile_is_left_alone(db: Session, tmp_path: Path) -> None:
    place = published(db, tmp_path)
    (stale,) = [e for e in mesh_repaint.models(db, place) if e.lod == 0]
    mesh_repaint.repaint(db, place, stale, apply=True)
    now = {e.id: e.version for e in mesh_repaint.models(db, place)}
    with pytest.raises(ConflictError):
        mesh_repaint.repaint(db, place, stale, apply=True)
    db.rollback()
    assert {e.id: e.version for e in mesh_repaint.models(db, place)} == now


def test_a_model_is_read_in_pieces(
    db: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    place = published(db, tmp_path)
    version = mesh_repaint.models(db, place)[0].version
    whole = content(db, place, version)
    for piece in (7, len(whole) - 1, len(whole), len(whole) + 1):
        monkeypatch.setattr(blob_store, "PIECE", piece)
        assert blob_store.read_in_pieces(db, place, version) == whole
    assert blob_store.read_in_pieces(db, place, 10**6) is None


def test_the_script_paints_on_modal_unless_told_otherwise(
    db: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    place = published(db, tmp_path)
    asked: list[tuple[str, str]] = []

    class Function:
        def remote(self, data: bytes) -> tuple[bytes, dict[str, int]]:
            return paint_gaps(data)

    def from_name(app: str, name: str) -> Function:
        asked.append((app, name))
        return Function()

    fake = SimpleNamespace(Function=SimpleNamespace(from_name=from_name))
    monkeypatch.setitem(sys.modules, "modal", fake)
    monkeypatch.setattr("app.db.get_session_factory", lambda: lambda: nullcontext(db))
    monkeypatch.setattr(repaint_models, "die_first", lambda: None)
    monkeypatch.setattr(repaint_models, "available_mb", lambda: 4096)

    repaint_models.main(["--place", str(place), "--here", "--apply"])
    assert asked == []
    other = published(db, tmp_path / "other")
    repaint_models.main(["--place", str(other), "--apply"])
    assert set(asked) == {("twin-pipeline", "paint_model")}
    for repaired in (place, other):
        level = {e.lod: e for e in mesh_repaint.models(db, repaired)}[0]
        assert level.triangles == 9


def test_the_repaint_is_what_dies_when_memory_runs_out(tmp_path: Path) -> None:
    repaint_models.die_first(tmp_path / "score")
    assert (tmp_path / "score").read_text() == "1000"


def test_deleted_places_are_skipped(db: Session, tmp_path: Path) -> None:
    from app.models.scene import Scene

    place = published(db, tmp_path)
    assert mesh_repaint.places(db, [place]) == [place]
    head = db.get(Scene, place)
    assert head is not None
    head.deleted_at = datetime.now(tz=UTC)
    db.commit()
    assert mesh_repaint.places(db, [place]) == []


def test_free_memory_is_read_in_megabytes(tmp_path: Path) -> None:
    (tmp_path / "meminfo").write_text("MemTotal: 2048000 kB\nMemAvailable: 1024000 kB\n")
    assert repaint_models.available_mb(tmp_path / "meminfo") == 1000
