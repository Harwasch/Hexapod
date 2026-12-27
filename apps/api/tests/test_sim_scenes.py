"""Each place's physics scene: asked for by the Simulator, built by the worker, served as the
place is now. The conversion itself is tools/sim's to test; one test here runs it for real."""

from __future__ import annotations

import base64
import importlib.util
import json
import struct
import threading
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from uuid import UUID

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.models.base import utcnow
from app.models.sim_scene import SimScene
from app.services import sim_scenes, worker_wake
from app.worker import sim_scene
from app.worker.claim import anything_claimable
from tests.modeling_fixtures import POSE, ROOT, box, place, publish


@pytest.fixture(autouse=True)
def quiet(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sim_scenes, "QUIET", timedelta(seconds=-60))


@pytest.fixture
def sessions(db: Session) -> sessionmaker[Session]:
    return sessionmaker(bind=db.get_bind(), expire_on_commit=False)


class FakeConverter:
    """One solid an object; remembers what it was given."""

    def __init__(self) -> None:
        self.given: list[dict[str, Any]] = []
        self.shell_faces = -1

    def __call__(self, source: Path, out: Path, stop: threading.Event | None) -> None:
        with np.load(source) as data:
            self.given = json.loads(str(data["objects"]))
            self.shell_faces = len(data["shell_f"])
        objects = [
            o.get("built")
            or {"id": o["id"], "movable": o["movable"], "mass": 7, "friction": 0.5, "parts": [[1]]}
            for o in self.given
        ]
        out.write_text(
            json.dumps(
                {
                    "version": 1, "up": "z", "units": "m", "shell": [], "objects": objects,
                    "report": {"stray_faces": 0},
                }
            )
        )  # fmt: skip


def wall(key: str = "wall") -> dict[str, Any]:
    return dict(box(key), stage="shell", meshBase64=None)


def crate(color: int = 17, **extra: Any) -> dict[str, Any]:
    return dict(box("crate", color), **{"class": "crate", "movable": True, **extra})


def code(client: TestClient, scene: str) -> str:
    response = client.get(scene + "/sim/manifest")
    assert response.status_code == 404, response.text
    return str(response.json()["code"])


def scan(client: TestClient, scene: str, chunk: str = "mesh:scan:1") -> None:
    """A 2 m patch of LiDAR floor, as the phone sends it."""
    xyz = np.array([[-1, 0, -1], [1, 0, -1], [1, 0, 1], [-1, 0, 1]], "<f4")
    body = struct.pack("<BBQIIHH", 1, 1, 0, 1, 0x808080, 4, 6) + xyz.tobytes()
    body += np.array([0, 2, 1, 0, 3, 2], "<u2").tobytes()
    element = {
        "id": chunk, "pose": POSE, "bounds": [-1, 0, -1, 1, 0, 1], "layer": "mesh",
        "class": "chunk", "provenance": "observed", "evidenceRefs": [],
    }  # fmt: skip
    write = dict(
        op="upsert",
        element=element,
        previewBase64=base64.b64encode(body).decode(),
        expectedVersion=0,
    )
    response = client.post(scene + "/versions", json=write)
    assert response.is_success, response.text


def test_first_read_queues_and_the_worker_builds(
    client: TestClient, db: Session, sessions: sessionmaker[Session], monkeypatch: Any
) -> None:
    wake = Mock()
    monkeypatch.setattr(worker_wake, "start_soon", wake)
    scene = place(client, [wall(), crate(), dict(box("lamp"), movable=None)])
    assert not anything_claimable(db)
    assert code(client, scene) == "sim_pending"
    assert code(client, scene) == "sim_pending"
    assert wake.call_count == 1  # asking again starts nothing twice
    assert anything_claimable(db)
    fake = FakeConverter()
    assert sim_scene.convert_one(sessions, convert=fake)
    assert not sim_scene.convert_one(sessions, convert=fake)
    response = client.get(scene + "/sim/manifest")
    assert response.is_success and "x-sim-pending" not in response.headers
    objects = {o["id"]: o for o in response.json()["objects"]}
    assert {k: o["movable"] for k, o in objects.items()} == {
        "agent:model:wall": False,
        "agent:model:crate": True,
        "agent:model:lamp": False,  # unknown stays put
    }
    elements = client.get(scene + "/snapshot").json()["elements"]
    assert all(objects[e["id"]]["version"] == e["version"] for e in elements if e["id"] in objects)
    # A modelled building replaces the scan, which would double every wall.
    assert fake.shell_faces == 0


def test_an_owner_edit_needs_no_new_scene(
    client: TestClient, sessions: sessionmaker[Session]
) -> None:
    scene = place(client, [wall(), crate()])
    code(client, scene)
    sim_scene.convert_one(sessions, convert=FakeConverter())
    edits = [{"id": "crate", "movable": False, "pose": [1, 0, 0, 0, 0, 0, 1]}]
    edit = client.post(scene + "/agent/versions/1/edits", json={"edits": edits})
    assert edit.is_success, edit.text
    response = client.get(scene + "/sim/manifest")
    assert "x-sim-pending" not in response.headers
    moved = next(o for o in response.json()["objects"] if o["id"] == "agent:model:crate")
    assert moved["movable"] is False and moved["parts"] == [[1]] and moved["version"] > 1


def test_a_changed_object_is_marked_and_only_it_is_rebuilt(
    client: TestClient, sessions: sessionmaker[Session]
) -> None:
    scene = place(client, [wall(), crate(), box("lamp")])
    code(client, scene)
    sim_scene.convert_one(sessions, convert=FakeConverter())
    bigger = dict(crate(), parts=[dict(pose=POSE, size=[3] * 3, color=1)])
    second = publish(client, scene, [wall(), bigger, box("new")], parent=1, psnr=11)
    assert second.is_success, second.text
    response = client.get(scene + "/sim/manifest")
    assert response.headers["x-sim-pending"] == "1"
    versions = {o["id"]: o["version"] for o in response.json()["objects"]}
    # The lamp is gone; the crate and the new object get stand-in solids in the viewer.
    assert versions.pop("agent:model:wall") > 0
    assert versions == {"agent:model:crate": 0, "agent:model:new": 0}
    fake = FakeConverter()
    assert sim_scene.convert_one(sessions, convert=fake)
    assert [o["id"] for o in fake.given if "built" in o] == ["agent:model:wall"]
    assert "x-sim-pending" not in client.get(scene + "/sim/manifest").headers
    # A changed wall can't be guessed at: a doorway in it would close.
    taller = dict(wall(), parts=[dict(pose=POSE, size=[4] * 3, color=1)])
    third = publish(client, scene, [taller, bigger, box("new")], parent=2, psnr=12)
    assert third.is_success, third.text
    assert code(client, scene) == "sim_pending"


def test_a_plain_scan_is_its_own_building(
    client: TestClient, db: Session, sessions: sessionmaker[Session], monkeypatch: Any
) -> None:
    scene = ROOT + "/" + client.post(ROOT, json={"name": "Room"}).json()["id"]
    assert code(client, scene) == "not_scanned"
    scan(client, scene)
    # Still arriving: nothing is queued until it has been quiet.
    monkeypatch.setattr(sim_scenes, "QUIET", timedelta(seconds=60))
    assert code(client, scene) == "sim_pending" and not anything_claimable(db)
    monkeypatch.setattr(sim_scenes, "QUIET", timedelta(seconds=-60))
    assert code(client, scene) == "sim_pending" and anything_claimable(db)
    fake = FakeConverter()
    sim_scene.convert_one(sessions, convert=fake)
    assert fake.shell_faces == 2 and fake.given == []
    assert client.get(scene + "/sim/manifest").is_success
    scan(client, scene, "mesh:scan:2")
    assert code(client, scene) == "sim_pending"


def test_a_place_that_cannot_be_built_is_given_up_until_it_changes(
    client: TestClient, db: Session, sessions: sessionmaker[Session]
) -> None:
    def broken(*_: object) -> None:
        raise sim_scene.ConversionError("no")

    scene = place(client, [wall(), crate()])
    code(client, scene)
    for _ in range(sim_scene.MAX_ATTEMPTS):
        assert sim_scene.convert_one(sessions, convert=broken)
    assert not sim_scene.convert_one(sessions, convert=broken)
    assert code(client, scene) == "sim_failed" and not anything_claimable(db)
    assert publish(client, scene, [wall(), crate(), box("x")], parent=1, psnr=11).is_success
    assert code(client, scene) == "sim_pending" and anything_claimable(db)


def test_a_stopping_worker_and_a_lost_claim(
    client: TestClient, db: Session, sessions: sessionmaker[Session]
) -> None:
    def stopping(*_: object) -> None:
        raise sim_scene.StoppedError

    scene = place(client, [wall()])
    sid = UUID(scene.rsplit("/", 1)[1])
    code(client, scene)
    sim_scene.convert_one(sessions, convert=stopping)
    row = db.get(SimScene, sid, populate_existing=True)
    assert row is not None and row.attempts == 0 and row.claimed_at is None and row.requested_at

    fake = FakeConverter()

    def slow(source: Path, out: Path, stop: threading.Event | None) -> None:
        with sessions() as other:  # another worker took it over meanwhile
            taken = other.get_one(SimScene, sid)
            taken.claimed_at = utcnow()
            other.commit()
        fake(source, out, stop)

    sim_scene.convert_one(sessions, convert=slow)
    db.commit()
    assert code(client, scene) == "sim_pending"


def test_a_modelled_object_is_not_also_part_of_the_scanned_building(
    client: TestClient, sessions: sessionmaker[Session]
) -> None:
    scene = place(client, [crate()])  # 2 m across, and the whole scanned patch is inside it
    scan(client, scene)
    fake = FakeConverter()
    code(client, scene)
    sim_scene.convert_one(sessions, convert=fake)
    assert fake.shell_faces == 0 and len(fake.given) == 1


@pytest.mark.skipif(
    importlib.util.find_spec("mujoco") is None or importlib.util.find_spec("coacd") is None,
    reason="needs the `sim` extra",
)
def test_the_real_converter_builds_a_place(
    client: TestClient, sessions: sessionmaker[Session]
) -> None:
    def solid(key: str, at: list[float], size: list[float], **extra: Any) -> dict[str, Any]:
        part = dict(pose=[*at, 0, 0, 0, 1], size=size, color=1)
        return dict(box(key), meshBase64=None, parts=[part], **extra)

    floor = solid("floor", [0, -0.05, 0], [4, 0.1, 4])
    # The mesh is one degenerate triangle: its boxes stand in.
    chair = solid("chair", [1, 0.2, 1], [0.4, 0.4, 0.4], movable=True, **{"class": "chair"})
    scene = place(
        client, [dict(floor, stage="shell"), dict(chair, meshBase64=box("x")["meshBase64"])]
    )
    code(client, scene)
    assert sim_scene.convert_one(sessions)
    response = client.get(scene + "/sim/manifest")
    assert response.is_success, response.text
    built = {o["id"]: o for o in response.json()["objects"]}
    chair_z = built["agent:model:chair"]["parts"][0][2::3]
    # Z up, in metres, resting on the floor, and the scene's -Z is the physics +Y.
    assert min(chair_z) == pytest.approx(0, abs=0.002) and max(chair_z) == pytest.approx(
        0.4, abs=0.002
    )
    assert max(built["agent:model:chair"]["parts"][0][1::3]) == pytest.approx(-0.8)
    assert built["agent:model:chair"]["mass"] == 7.0
