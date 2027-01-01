"""A scan's published mesh levels move with the scan: re-align and a move between places."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import Capture
from app.models.enums import CaptureKind
from app.models.scene import Scene, ScenePreview, SceneScan
from app.services import place_graph
from app.services.relocalize import matrix, pose_of
from app.worker import mesh_publish
from tests.test_places import ROOT, observation, start
from tests.test_places import rooms as rooms
from tests.test_scan_mesh import BLOCKS, block_files, levels, mesh_place, meshes, with_blocks
from tests.worker_stages import tiny_glb


def test_a_realign_moves_the_scans_mesh_levels(db: Session, tmp_path: Path) -> None:
    head, scan, capture = mesh_place(db)
    made = with_blocks(levels(tmp_path / "a", [0, 1]))
    mesh_publish.publish(db, capture.id, uuid.uuid4(), made)
    db.commit()
    before = meshes(db, head)
    delta = matrix([0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0])
    locked = db.get(Scene, head.id, with_for_update=True)
    assert locked is not None
    moved = place_graph.move_elements(db, locked, scan, delta, datetime.now(tz=UTC))
    db.commit()
    assert moved == 3
    after = meshes(db, head)
    (blocks,) = block_files(db, head.id)
    coarse = after[f"real:{scan.sensor_id}:lod0"]
    assert (blocks.pose, blocks.evidence_refs) == (coarse.pose, coarse.evidence_refs)
    file = db.get(ScenePreview, (head.id, blocks.version))
    assert file is not None and file.content == BLOCKS
    assert sorted(after) == sorted(before)
    for key, old in before.items():
        new = after[key]
        assert new.version > old.version
        np.testing.assert_allclose(new.pose, pose_of(delta @ matrix(old.pose)), atol=1e-9)
        np.testing.assert_allclose(
            new.bounds, [*old.bounds[:2], old.bounds[2] + 1, *old.bounds[3:5], old.bounds[5] + 1]
        )
        # Its own preview row, with the same GLB, and the url to it.
        assert new.url == f"/api/v1/scenes/{head.id}/previews/{new.version}"
        copied = db.get(ScenePreview, (head.id, new.version))
        assert copied is not None and copied.content == tiny_glb(new.triangles or 0)


def test_a_moved_scan_takes_its_mesh_to_the_new_place(
    rooms: TestClient, db: Session, tmp_path: Path
) -> None:
    _, source = start(rooms, [observation()])
    second, _ = start(rooms, [observation(offset=1)])
    _, target = start(rooms, [observation(offset=2)], choice="new")
    assert rooms.post(f"{ROOT}/phone/{second}/stop").status_code == 200
    scan = db.get(SceneScan, UUID(second))
    assert scan is not None
    capture = Capture(slug=f"hex-{uuid.uuid4()}", name="Room", kind=CaptureKind.VIDEO)
    db.add(capture)
    db.flush()
    scan.capture_id = capture.id
    db.commit()
    made = with_blocks(levels(tmp_path / "a", [0]))
    mesh_publish.publish(db, capture.id, uuid.uuid4(), made)
    db.commit()
    old = rooms.get(f"{ROOT}/{source}/snapshot").json()
    (mesh,) = [e for e in old["elements"] if e["class"] == "mesh-lod"]
    moved = rooms.post(f"{ROOT}/{source}/scans/{second}/move", json={"sceneId": target})
    assert moved.status_code == 200, moved.text
    left = rooms.get(f"{ROOT}/{source}/snapshot").json()
    assert not [e for e in left["elements"] if e["layer"] == "real"]
    arrived = rooms.get(f"{ROOT}/{target}/snapshot").json()
    (placed,) = [e for e in arrived["elements"] if e["class"] == "mesh-lod"]
    sensor = moved.json()["sensorId"]
    assert placed["id"] == f"real:{sensor}:lod0" and placed["layer"] == "real"
    assert placed["url"] == f"/api/v1/scenes/{target}/previews/{placed['version']}"
    served = rooms.get(placed["url"])
    assert served.status_code == 200 and served.content == tiny_glb(10)
    (blocks,) = [e for e in arrived["elements"] if e["class"] == "mesh-blocks"]
    assert blocks["id"] == f"real:{sensor}:blocks"
    assert blocks["evidenceRefs"] == placed["evidenceRefs"]
    assert rooms.get(blocks["url"], headers={"Range": "bytes=4-9"}).content == BLOCKS[4:10]
    # Its pose is the scan's capture-to-place transform, in the new place.
    assert mesh["pose"] != moved.json()["pose"]
    np.testing.assert_allclose(placed["pose"], moved.json()["pose"], atol=1e-6)


@pytest.fixture(autouse=True)
def _no_stop_realign(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.api.v1 import scenes

    monkeypatch.setattr(scenes, "realign_without_upload", lambda *_: None)
