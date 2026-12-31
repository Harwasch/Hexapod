"""A placement always starts from the last non-placement edit."""

import base64
import gzip
import math
import struct
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.api.v1.scenes import append
from app.models.base import utcnow
from app.models.scene import Element, Scene, SceneEvent, ScenePlacement, ScenePreview, SceneScan
from app.models.scene_library import LibraryEntry
from app.schemas import scene as s
from app.services import place_graph as graph
from app.services.errors import ConflictError
from app.services.scene_history import visible_elements
from tests.test_places import observation
from tests.test_scan_mesh import realign_place

POINT = [0.125, 0.625, -1.25, 0.0, 0.6, 0.0, 0.8]
BOX = [0, 0, -2, 1, 1, -1]


def _pieces(db: Session, head: Scene, scan: SceneScan) -> None:
    device = scan.sensor_id
    key = f"kf:{device}:1"
    ref = f"{device}:1"
    xyz = b"".join(i.to_bytes(3, "little", signed=True) for i in (377, 812, -1383))
    raw = (
        struct.pack("<4sIIBBBB", b"NGSP", 2, 1, 0, 12, 0, 0)
        + xyz
        + bytes(range(7))
        + bytes([128] * 3)
    )
    tile = gzip.compress(raw, mtime=1)
    child = s.TilePart(pose=POINT, size=[1, 1, 1], color=123)
    uid = str(uuid4())
    db.add_all(
        [
            LibraryEntry(scene_id=head.id, kind="classes", key="chair", version=1, data={}),
            LibraryEntry(
                scene_id=head.id,
                kind="instances",
                key=uid,
                version=1,
                data=dict(
                    id=uid,
                    version=1,
                    class_name="chair",
                    class_version=1,
                    stage="big",
                    pose=POINT,
                    size=[1] * 3,
                    bounds=BOX,
                    parts=[child.model_dump()],
                    color=123,
                    appearance=[0.1, 0.3, 0.8],
                    match="new class",
                    confidence=0.9,
                    before=0.5,
                    score=0.6,
                    properties={},
                    simulated=True,
                    evidence=[dict(frame=ref, score=0.6, jpeg="/9j/AA==")],
                ),
            ),
        ]
    )
    for name, layer, kind, refs, preview in (
        ("box", "tiles", "chair", [ref], b"box preview"),
        ("library:" + uid, "library/big", "chair", [f"library/instances/1/{uid}", ref], None),
        (key, "photo", "keyframe", [str(device)], base64.b64decode(observation()["patch"])),
        (f"tile:{key}", "photo", "spz", [key], tile),
        ("tile:place", "photo", "spz", [key], tile),
        (f"mesh:{device}:1", "mesh", "chunk", [ref], b"chunk"),
        (f"real:{device}:1", "real", "mesh-lod", [ref], b"glb"),
        ("pin", "annotations", "pin", [ref], None),
        ("mixed", "tiles", "shared", [ref, "other:2"], None),
    ):
        item = s.ElementCreate(
            id=name,
            layer=layer,
            class_name=kind,
            pose=POINT,
            bounds=BOX,
            parts=[child] if name == "box" else None,
            provenance="observed",
            evidence_refs=refs,
        )
        append(
            db,
            head,
            s.RevisionCreate(
                op="upsert",
                expected_version=0,
                element=item,
                preview_base64=base64.b64encode(preview).decode() if preview else None,
            ),
            utcnow(),
        )
    db.commit()


def _snapshot(db: Session, head: Scene) -> dict[str, Any]:
    now = utcnow()
    result: dict[str, Any] = {}
    for row in visible_elements(db, head.id, now, now):
        preview = db.get(ScenePreview, (head.id, row.version))
        result[row.id] = (row.bounds, row.pose, row.parts, preview.content if preview else None)
        if row.layer.startswith("library/"):
            _, _, v, uid = row.evidence_refs[0].split("/")
            entry = db.get(LibraryEntry, (head.id, "instances", uid, int(v)))
            assert entry
            result["instance"] = {k: v for k, v in entry.data.items() if k != "version"}
    return result


def _move(db: Session, scan: SceneScan, angle: float) -> UUID:
    target = graph.planar(math.copysign(0.013, angle), 0, 0, math.radians(angle))
    result = graph.nudge(
        db, scan.scene_id, scan.scene_group or scan.id, target, adjust=True, sigma=(1, 1)
    )
    db.commit()
    return UUID(result["batch"])


@pytest.mark.parametrize("angle", [5, 45, 90, 137, 180])
def test_return_to_origin(db: Session, angle: int) -> None:
    head, (_, scan) = realign_place(db, 1)
    scan.placement = "approximate"
    tilt = math.radians(1)
    # The other sign of the same unit quaternion. A matrix round trip loses it.
    original_pose = [0.0, 0.0, 0.0, -math.sin(tilt), 0.0, 0.0, -math.cos(tilt)]
    scan.pose = original_pose.copy()
    _pieces(db, head, scan)
    expected = _snapshot(db, head)
    for _ in range(20):
        batch = _move(db, scan, angle)
        moved = _snapshot(db, head)
        assert "tile:place" not in moved
        assert moved["box"] != expected["box"] and moved["instance"] != expected["instance"]
        assert moved["pin"] == expected["pin"] and moved["mixed"] == expected["mixed"]
        graph.undo(db, head.id, batch)
        db.commit()
        assert _snapshot(db, head) == expected
        assert scan.pose == original_pose
    for step in range(20):
        _move(db, scan, angle if step < 10 else -angle)
        theta = math.radians(angle * min(step + 1, 19 - step))
        box = _snapshot(db, head)["box"][0]
        assert box[3] - box[0] == pytest.approx(
            abs(math.cos(theta)) + abs(math.sin(theta)), abs=1e-12
        )
    assert _snapshot(db, head) == expected
    assert scan.pose == original_pose
    for event in db.scalars(select(SceneEvent).where(SceneEvent.scene_id == head.id)):
        for move in event.payload["moves"]:
            assert set(move["from"]) == set(graph.Placement.of(scan).json())


def test_edits_new_items_and_deletion_become_the_baseline(db: Session) -> None:
    head, (_, scan) = realign_place(db, 1)
    scan.placement = "approximate"
    _pieces(db, head, scan)
    batch = _move(db, scan, 45)
    now = utcnow()
    for key in ("box", "extra"):
        item = s.ElementCreate(
            id=key,
            class_name="chair",
            layer="tiles",
            pose=POINT,
            bounds=BOX,
            provenance="observed",
            evidence_refs=[f"{scan.sensor_id}:2"],
        )
        append(db, head, s.RevisionCreate(op="upsert", element=item), now)
    append(db, head, s.RevisionCreate(op="remove", id=f"mesh:{scan.sensor_id}:1"), now)
    db.commit()
    edited = _snapshot(db, head)
    graph.undo(db, head.id, batch)
    db.commit()
    restored = _snapshot(db, head)
    assert restored["box"] == restored["extra"] != edited["box"]
    assert f"mesh:{scan.sensor_id}:1" not in restored
    _move(db, scan, 45)
    assert _snapshot(db, head) == edited


def test_old_history_and_two_scans_moving_together(db: Session) -> None:
    head, (_, a, b) = realign_place(db, 2)
    a.placement = b.placement = "approximate"
    a.scene_group = b.scene_group = a.id
    for scan in (a, b):
        item = s.ElementCreate(
            id=str(scan.id),
            class_name="chair",
            layer="tiles",
            pose=POINT,
            bounds=BOX,
            provenance="observed",
            evidence_refs=[f"{scan.sensor_id}:2"],
        )
        append(db, head, s.RevisionCreate(op="upsert", element=item), utcnow())
    db.commit()
    first = _move(db, a, 5)
    for row in db.scalars(select(ScenePlacement).where(ScenePlacement.batch_id == first)):
        row.before = graph.Placement.read(row.before).json()
    db.commit()
    expected = _snapshot(db, head)
    second = _move(db, a, 45)
    with pytest.raises(ConflictError, match="later placement"):
        graph.undo(db, head.id, first)
    db.rollback()
    assert all(item[0] != expected[k][0] for k, item in _snapshot(db, head).items())
    graph.undo(db, head.id, second)
    db.commit()
    assert _snapshot(db, head) == expected
    graph.undo(db, head.id, first)
    db.commit()
    # An old batch remains undoable even without the original version pointers.
    assert len(_snapshot(db, head)) == 2


def test_missing_original_never_blocks_a_move(db: Session) -> None:
    head, (_, scan) = realign_place(db, 1)
    scan.placement = "approximate"
    _pieces(db, head, scan)
    batch = _move(db, scan, 45)
    db.execute(
        delete(Element).where(Element.scene_id == head.id, Element.superseded_at.is_not(None))
    )
    db.commit()
    moved = _snapshot(db, head)
    graph.undo(db, head.id, batch)
    db.commit()
    assert _snapshot(db, head)["box"] != moved["box"]


@pytest.mark.parametrize("intervention", ["neither", "photo", "tile", "scan"])
def test_fusion_waits_for_both_inputs(db: Session, intervention: str) -> None:
    head, (_, a, b) = realign_place(db, 2)
    a.placement = b.placement = "approximate"
    a.scene_group = b.scene_group = a.id
    refs = [f"kf:{x.sensor_id}:1" for x in (a, b)]

    def publish(key: str, blob: bytes, version: int = 0) -> None:
        tile = key == "tile:place"
        item = s.ElementCreate(
            id=key,
            class_name="spz" if tile else "keyframe",
            layer="photo",
            evidence_refs=refs if tile else [key.split(":")[1]],
            provenance="observed",
            bounds=BOX,
            pose=POINT,
        )
        append(
            db,
            head,
            s.RevisionCreate(
                op="upsert",
                element=item,
                expected_version=version,
                preview_base64=base64.b64encode(blob).decode(),
            ),
            utcnow(),
        )

    for key in refs:
        publish(key, b"photo")
    publish("tile:place", b"combined")
    db.commit()
    expected = _snapshot(db, head)
    batch = _move(db, a, 137)
    assert "tile:place" not in _snapshot(db, head)
    if intervention == "scan":
        b.deleted_at = utcnow()
    if intervention == "photo":
        current = visible_elements(db, head.id, utcnow(), utcnow())
        publish(refs[1], b"edited", next(r.version for r in current if r.id == refs[1]))
    if intervention == "tile":
        publish("tile:place", b"replaced")
    db.commit()
    graph.undo(db, head.id, batch)
    db.commit()
    result = _snapshot(db, head)
    if intervention == "neither":
        assert result == expected
    elif intervention == "photo":
        assert "tile:place" not in result and result[refs[1]][3] == b"edited"
    elif intervention == "scan":
        assert "tile:place" not in result and refs[1] not in result
    else:
        # The replacement belongs to the shifted inputs. It must come back
        # only there, never be overwritten by the first scan's stale fusion.
        assert "tile:place" not in result
        _move(db, a, 137)
        assert _snapshot(db, head)["tile:place"][3] == b"replaced"
