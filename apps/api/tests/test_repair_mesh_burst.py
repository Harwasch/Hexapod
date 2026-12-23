import base64
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.scenes import append
from app.models.scene import Element, Revision, Scene, SceneScan, Sensor
from app.schemas import scene as s
from app.scripts import repair_mesh_burst as repair

T0 = datetime(2026, 12, 23, 16, 13, 25, tzinfo=UTC)
STOP = T0 + timedelta(seconds=67)


def chunk(sensor: str, anchor: int, received: datetime) -> s.ElementCreate:
    return s.ElementCreate.model_validate(
        {
            "id": f"mesh:{sensor}:{anchor}",
            "class": "chunk",
            "layer": "mesh",
            "pose": [0, 0, 0, 0, 0, 0, 1],
            "bounds": [0, 0, 0, 1, 1, 0],
            "provenance": "observed",
            "evidenceRefs": [sensor],
            "deviceMs": 1,
            "receivedMs": int(received.timestamp() * 1000),
        }
    )


def office(db: Session, chunks: int = 30, removes: int = 40) -> tuple[Scene, SceneScan]:
    """A scan, then Stop, then a reset that removes every anchor the phone ever sent."""
    head = Scene(id=uuid4(), name="Office", phone_owned=True)
    phone = Sensor(id=uuid4(), scene_id=head.id, name="iPhone", kind="phone", simulated=False)
    scan = SceneScan(
        id=uuid4(), scene_id=head.id, sensor_id=phone.id, started_at=T0, stopped_at=STOP
    )
    db.add(head)
    db.flush()
    db.add(phone)
    db.flush()
    db.add(scan)
    db.flush()
    sid = str(phone.id)

    def write(value: s.RevisionCreate, at: datetime) -> None:
        append(db, head, value, at)
        db.flush()

    blob = base64.b64encode(b"mesh-bytes").decode()
    for anchor in range(chunks):
        at = T0 + timedelta(seconds=anchor)
        write(
            s.RevisionCreate(
                op="upsert", element=chunk(sid, anchor, at), preview_base64=blob, expected_version=0
            ),
            at,
        )
    # An ARKit merge during the scan, and one after Stop that the backlog wrote late.
    write(s.RevisionCreate(op="remove", id=f"mesh:{sid}:0"), STOP - timedelta(seconds=5))
    # The writer's backlog stores scan data after Stop. It was received before.
    late = chunk(sid, chunks, STOP - timedelta(seconds=20))
    write(
        s.RevisionCreate(op="upsert", element=late, preview_base64=blob, expected_version=0),
        STOP + timedelta(seconds=10),
    )
    for anchor in range(removes):
        write(
            s.RevisionCreate(op="remove", id=f"mesh:{sid}:{anchor}"),
            STOP + timedelta(seconds=40 + anchor / 5),
        )
    db.commit()
    return head, scan


def alive(db: Session, head: Scene) -> set[str]:
    rows = db.execute(
        select(Revision.element_id, Revision.op)
        .where(Revision.scene_id == head.id, Revision.element_id.startswith("mesh:"))
        .order_by(Revision.effective_at, Revision.version)
    ).all()
    state: dict[str, str] = {}
    for key, op in rows:
        state[key] = op
    return {key for key, op in state.items() if op == "upsert"}


def test_restores_chunks_from_before_stop_and_is_idempotent(
    db: Session, engine: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    head, scan = office(db)
    assert alive(db, head) == set()
    (planned,) = list(repair.plan(db))
    # Chunk 0 was merged away before Stop; 1..29 and the late write come back.
    assert len(planned.restore) == 30 and f"mesh:{scan.sensor_id}:0" not in planned.restore
    assert planned.skipped == {"never stored before Stop": 9, "removed before Stop": 1}
    db.rollback()
    monkeypatch.setattr(
        repair, "get_session_factory", lambda: sessionmaker(bind=engine, expire_on_commit=False)
    )
    repair.main([])
    out = capsys.readouterr().out
    assert out.endswith("Dry run. Nothing written.\n") and '"restore": 30' in out
    assert alive(db, head) == set()
    repair.main(["--apply"])
    assert '{"repaired": 1, "chunks": 30, "failed": 0}' in capsys.readouterr().out
    db.expire_all()
    restored = alive(db, head)
    assert len(restored) == 30
    copy = db.scalars(
        select(Element)
        .where(Element.scene_id == head.id, Element.id == f"mesh:{scan.sensor_id}:3")
        .order_by(Element.version.desc())
    ).first()
    assert copy is not None and copy.data["received_ms"] < STOP.timestamp() * 1000
    # A second run finds nothing to do.
    repair.main(["--apply"])
    assert '{"repaired": 0, "chunks": 0, "failed": 0}' in capsys.readouterr().out
    db.expire_all()
    assert alive(db, head) == restored


def test_a_few_removes_after_stop_are_not_a_burst(db: Session) -> None:
    office(db, chunks=30, removes=5)
    assert list(repair.plan(db)) == []
