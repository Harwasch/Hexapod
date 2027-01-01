"""One place, many scenes, on a simulated house (tools/live sim.house).

The person picks the place before every scan. Front and back of the house never overlap;
a later back walk overlaps the first back walk; a walk round the corner bridges front and
back; a lookalike house in the same GPS cell must never merge. Errors are against the
simulator's truth, in the founding front walk's frame (the place frame).
"""

import base64
import logging
import math
import re
import struct
import sys
import time
from functools import cache
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import numpy as np
import pytest
from fastapi.testclient import TestClient
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]
from sqlalchemy.orm import Session

from app.services import place_graph
from app.services.relocalize import View, matrix, pose_of, rays
from tests.test_places import HERE, ROOT, start
from tests.test_places import rooms as rooms

log = logging.getLogger(__name__)
PLACES = "/api/v1/places"
LIVE = Path(__file__).resolve().parents[3] / "tools" / "live"


@pytest.fixture(autouse=True)
def _explicit_realign(monkeypatch: pytest.MonkeyPatch) -> None:
    """These walks have no upload, so Stop re-aligns them itself (scenes.stop_scan); the
    tests here call re-align by hand to read its result (moves, batch), so Stop's own
    pass is off. tests/test_scan_mesh.py covers the re-align at Stop."""
    from app.api.v1 import scenes

    monkeypatch.setattr(scenes, "realign_without_upload", lambda *_: None)


@cache
def house() -> dict[str, Any]:
    sys.path.insert(0, str(LIVE))
    try:
        from sim.house import evidence, scenario  # type: ignore[import-not-found]
    finally:
        sys.path.remove(str(LIVE))
    return {
        name: (evidence(frames), truth.tolist()) for name, (frames, truth) in scenario().items()
    }


def error(pose: list[float], truth: list[float]) -> tuple[float, float]:
    metres = float(np.linalg.norm(np.subtract(pose[:3], truth[:3])))
    turn = Rotation.from_quat(pose[3:]) * Rotation.from_quat(truth[3:]).inv()
    return metres, float(np.degrees(turn.magnitude()))


def walk(
    client: TestClient,
    name: str,
    place: str | None = None,
    location: Any = HERE,
    **extra: Any,
) -> dict[str, Any]:
    """One visit: a start burst, the rest of the walk streamed live, then Stop."""
    frames, _ = house()[name]
    if place is None:
        scan, place = start(client, frames[:7], location=location)
        grant: dict[str, Any] = {"sceneId": place, "pose": [0, 0, 0, 0, 0, 0, 1]}
    else:
        scan, _ = start(
            client, frames[:1], location=location, placeId=place, provisional=True, **extra
        )
        reply = client.post(f"{ROOT}/phone/{scan}/match", json={"keyframes": frames[:3]})
        assert reply.status_code == 200, reply.text
        grant = reply.json()
    assert grant["sceneId"] == place
    record = scan_of(client, place, scan)
    sensor = record["sensorId"]
    through = matrix(grant["pose"])
    # Live keyframes are stamped with the phone's wall clock (ms), after the start call.
    clock = int(time.time() * 1000) + 1000
    for i, frame in enumerate(frames):
        pose = pose_of(through @ matrix(frame["pose"]))
        body = {
            "op": "upsert",
            "expectedVersion": 0,
            "previewBase64": frame["patch"],
            "element": {
                "id": f"kf:{sensor}:{clock + 1300 * i}",
                "class": "keyframe",
                "layer": "photo",
                "pose": pose,
                "bounds": [*np.subtract(pose[:3], 1), *np.add(pose[:3], 1)],
                "provenance": "observed",
                "evidenceRefs": [sensor],
            },
        }
        assert client.post(f"{ROOT}/{place}/versions", json=body).status_code == 200
    assert client.post(f"{ROOT}/phone/{scan}/stop").status_code == 200
    return {"scan": scan, "place": place, "sensor": sensor, "grant": grant, "clock": clock}


def scan_of(client: TestClient, place: str, scan: str) -> dict[str, Any]:
    snapshot = client.get(f"{ROOT}/{place}/snapshot").json()
    (record,) = [s for s in snapshot["scans"] if s["id"] == scan]
    return dict(record)


def realign(client: TestClient, visit: dict[str, Any]) -> dict[str, Any]:
    reply = client.post(f"{PLACES}/{visit['place']}/scans/{visit['scan']}/realign")
    assert reply.status_code == 200, reply.text
    return dict(reply.json())


def keyframe_poses(client: TestClient, place: str, sensor: str) -> list[list[float]]:
    snapshot = client.get(f"{ROOT}/{place}/snapshot").json()
    return [e["pose"] for e in snapshot["elements"] if e["id"].startswith(f"kf:{sensor}:")]


def report(label: str, record: dict[str, Any], truth: list[float]) -> tuple[float, float]:
    metres, degrees = error(record["pose"], truth)
    log.info(
        f"{label}: {record['placement']} {100 * metres:.1f} cm {degrees:.2f} deg "
        f"(±{record['uncertaintyM']} m, ±{record['uncertaintyDeg']} deg)"
    )
    return metres, degrees


def test_sides_of_a_house_stay_apart_until_a_corner_walk_bridges_them(rooms: TestClient) -> None:
    truth = {name: t for name, (_, t) in house().items()}
    front = walk(rooms, "front")
    place = front["place"]
    # The back never overlaps the front: its own approximate scene, shown, not hidden.
    back = walk(rooms, "back", place)
    assert back["grant"]["result"] == "approximate"
    assert realign(rooms, back)["moves"] == []
    record = scan_of(rooms, place, back["scan"])
    assert record["placement"] == "approximate" and record["sceneGroup"] == back["scan"]
    assert keyframe_poses(rooms, place, back["sensor"])
    # A later back walk overlaps the first: one scene of two scans, still approximate.
    late = walk(rooms, "back-late", place)
    assert late["grant"]["result"] == "approximate"
    joined = realign(rooms, late)
    assert [m["scanId"] for m in joined["moves"]] == [late["scan"]]
    record = scan_of(rooms, place, late["scan"])
    assert record["placement"] == "approximate" and record["sceneGroup"] == back["scan"]
    # Relative to the first back walk it is measured: compare in that scene's frame.
    relative = np.linalg.inv(matrix(scan_of(rooms, place, back["scan"])["pose"])) @ matrix(
        record["pose"]
    )
    expected = np.linalg.inv(matrix(truth["back"])) @ matrix(truth["back-late"])
    cm, degrees = error(pose_of(relative), pose_of(expected))
    log.info(f"back-late in the back scene: {100 * cm:.1f} cm {degrees:.2f} deg")
    assert cm < 0.03 and degrees < 0.5
    # Round the corner: its start sees the front (locked), its end sees the back.
    corner = walk(rooms, "corner", place)
    assert corner["grant"]["result"] == "confirmed"
    bridged = realign(rooms, corner)
    assert bridged["reason"] == "bridge" and bridged["merged"]
    assert {m["scanId"] for m in bridged["moves"] if m["moved"]} == {back["scan"], late["scan"]}
    worst = 0.0
    for name, visit in (("corner", corner), ("back", back), ("back-late", late)):
        record = scan_of(rooms, place, visit["scan"])
        assert record["placement"] == "locked"
        assert record["sceneGroup"] == scan_of(rooms, place, front["scan"])["sceneGroup"]
        metres, degrees = report(name, record, truth[name])
        assert metres < 0.05 and degrees < 0.5
        worst = max(worst, metres)
    # The moved scan's evidence moved with it, onto the truth.
    elements = {
        e["id"]: e["pose"] for e in rooms.get(f"{ROOT}/{place}/snapshot").json()["elements"]
    }
    for i, frame in enumerate(house()["back"][0]):
        want = pose_of(matrix(truth["back"]) @ matrix(frame["pose"]))
        assert error(elements[f"kf:{back['sensor']}:{back['clock'] + 1300 * i}"], want)[0] < 0.05
    # The lookalike house shares the GPS cell and the shape: never merged.
    lookalike = walk(rooms, "lookalike", place)
    assert lookalike["grant"]["result"] == "approximate"
    result = realign(rooms, lookalike)
    assert result["moves"] == [] and not any(c["automatic"] for c in result["compared"])
    record = scan_of(rooms, place, lookalike["scan"])
    assert record["placement"] == "approximate" and record["sceneGroup"] == lookalike["scan"]
    scenes = rooms.get(f"{PLACES}/{place}/scenes").json()
    assert sorted(len(s["scans"]) for s in scenes["scenes"]) == [1, 4]
    log.info(f"worst lock error {100 * worst:.1f} cm; false merges 0")

    # Undo the bridge: the back scene goes back where it was, and is not re-linked.
    reply = rooms.post(f"{PLACES}/{place}/placements/{bridged['batch']}/undo")
    assert reply.status_code == 200, reply.text
    assert scan_of(rooms, place, back["scan"])["placement"] == "approximate"
    again = realign(rooms, corner)
    assert again["moves"] == [] and not any(c["automatic"] for c in again["compared"])
    assert scan_of(rooms, place, back["scan"])["placement"] == "approximate"


def test_relocalized_scan_shares_the_earlier_scan_frame(rooms: TestClient, db: Session) -> None:
    front = walk(rooms, "front")
    place = front["place"]
    rooms_scan = scan_of(rooms, place, front["scan"])
    # The founding scan saved its world map under this session id.
    session_id = "arsession-1"
    _set_session(db, front["scan"], session_id)
    # The lookalike walk views nothing of the front, so only tracking can place it.
    visit = walk(
        rooms,
        "lookalike",
        place,
        arSessionId=session_id,
        previousScanId=front["scan"],
        relocalized=True,
    )
    assert visit["grant"]["result"] == "relocalized"
    assert visit["grant"]["pose"] == pytest.approx(rooms_scan["pose"])
    record = scan_of(rooms, place, visit["scan"])
    assert record["placement"] == "relocalized"
    assert record["sceneGroup"] == rooms_scan["sceneGroup"]
    assert 0.02 < record["uncertaintyM"] < 0.05
    # Re-align counts the walk after relocalization into the drift term.
    realign(rooms, visit)
    record = scan_of(rooms, place, visit["scan"])
    assert record["placement"] == "relocalized" and record["uncertaintyM"] > 0.05
    links = rooms.get(f"{PLACES}/{place}/scenes").json()["links"]
    assert any(link["kind"] == "relocalized" for link in links)
    # A claim for a session the earlier scan never had is refused: approximate, alone.
    other = walk(
        rooms,
        "back",
        place,
        arSessionId="arsession-other",
        previousScanId=front["scan"],
        relocalized=True,
    )
    assert other["grant"]["result"] == "approximate"
    assert scan_of(rooms, place, other["scan"])["sceneGroup"] == other["scan"]


@pytest.mark.parametrize(
    ("off", "moves", "compared"),
    [(0.3, True, "visit"), (0.3, True, "front"), (3.0, False, "visit")],
)
def test_photos_move_a_scan_its_phone_recognised(
    rooms: TestClient,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    off: float,
    moves: bool,
    compared: str,
) -> None:
    """Tracking puts a scan down a little wrong; its photos, once they match, put it right,
    along with a scan that hangs on it, whichever scan was compared. Photos that say metres are a lookalike's."""
    from app.api.v1 import places

    front = walk(rooms, "front")
    place = front["place"]
    _set_session(db, front["scan"], "arsession-1")
    frames, truth = house()["corner"]
    # The same walk, in a tracking frame that is really `off` metres from the front's.
    start_pose = scan_of(rooms, place, front["scan"])["pose"]
    aside = np.eye(4)
    aside[0, 3] = off
    real = matrix(start_pose) @ aside
    shifted = [
        {**f, "pose": pose_of(np.linalg.inv(real) @ matrix(truth) @ matrix(f["pose"]))}
        for f in frames
    ]
    monkeypatch.setitem(house(), "shifted", (shifted, pose_of(real)))
    monkeypatch.setattr(places, "place_fit", lambda *_: None)
    claim = {"arSessionId": "arsession-1", "relocalized": True}
    visit = walk(rooms, "shifted", place, previousScanId=front["scan"], **claim)
    assert visit["grant"]["result"] == "relocalized"
    hanging = walk(rooms, "lookalike", place, previousScanId=visit["scan"], **claim)
    assert hanging["grant"]["result"] == "relocalized"
    before = scan_of(rooms, place, visit["scan"])
    photos = keyframe_poses(rooms, place, visit["sensor"])
    assert error(before["pose"], pose_of(real))[0] == pytest.approx(off, abs=0.01)

    summary = realign(rooms, {"visit": visit, "front": front}[compared])
    links = rooms.get(f"{PLACES}/{place}/scenes").json()["links"]
    assert any(x["kind"] == "vision" for x in links)
    after = scan_of(rooms, place, visit["scan"])
    follower = scan_of(rooms, place, hanging["scan"])
    assert scan_of(rooms, place, front["scan"])["pose"] == start_pose
    if not moves:
        assert after["pose"] == before["pose"] and after["placement"] == "relocalized"
        assert follower["pose"] == before["pose"]
        return
    metres, degrees = report("recognised, then matched", after, pose_of(real))
    assert metres < 0.05 and degrees < 1.0
    assert after["placement"] == "locked"
    assert follower["pose"] == pytest.approx(after["pose"])
    assert follower["placement"] == "relocalized"
    step = matrix(after["pose"]) @ np.linalg.inv(matrix(before["pose"]))
    for old, new in zip(photos, keyframe_poses(rooms, place, visit["sensor"]), strict=True):
        assert new == pytest.approx(pose_of(step @ matrix(old)), abs=1e-5)
    undo = rooms.post(f"{PLACES}/{place}/placements/{summary['batch']}/undo")
    assert undo.status_code == 200, undo.text
    assert scan_of(rooms, place, visit["scan"])["pose"] == pytest.approx(before["pose"])
    assert scan_of(rooms, place, hanging["scan"])["pose"] == pytest.approx(before["pose"])


def rewrite(client: TestClient, visit: dict[str, Any], poses: list[list[float]]) -> None:
    """Put a scan's photos on another path, as the photo pass after a build does. Its first
    ones too: on a real scan those are right already, being where the path began."""
    snapshot = client.get(f"{ROOT}/{visit['place']}/snapshot").json()
    mine = {e["id"]: e for e in snapshot["elements"]}
    stamped = [(f"{visit['clock'] + 1300 * i}", i) for i in range(len(poses))]
    for stamp, i in [*stamped, *((f"start{i}", i) for i in range(len(poses)))]:
        row = mine.get(f"kf:{visit['sensor']}:{stamp}")
        if row is None:
            assert stamp.startswith("start")
            continue
        pose = poses[i]
        body = {
            "op": "upsert",
            "expectedVersion": row["version"],
            "previewBase64": visit["frames"][i]["patch"],
            "element": {
                **{k: row[k] for k in ("id", "class", "layer", "provenance", "evidenceRefs")},
                "pose": pose,
                "bounds": [*np.subtract(pose[:3], 1), *np.add(pose[:3], 1)],
            },
        }
        reply = client.post(f"{ROOT}/{visit['place']}/versions", json=body)
        assert reply.status_code == 200, reply.text


@pytest.mark.parametrize("whose", ["later", "founding"])
def test_a_corrected_path_measures_the_link_again(
    rooms: TestClient,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    whose: str,
) -> None:
    """A link made on the phone's own path is as wrong as that path. Once the build has put
    the photos right it is measured again, whichever of the two scans was corrected."""
    from app.api.v1 import places
    from app.scripts import realign_scan

    walks = dict(house())
    names = {"later": "corner", "founding": "front"}
    right, truth = walks[names[whose]]
    bend = np.eye(4)
    bend[0, 3] = 0.25
    bent = [{**f, "pose": pose_of(bend @ matrix(f["pose"]))} for f in right]
    monkeypatch.setitem(house(), names[whose], (bent, truth))
    front = walk(rooms, "front")
    place = front["place"]
    _set_session(db, front["scan"], "arsession-1")
    monkeypatch.setattr(places, "place_fit", lambda *_: None)
    # The phone recognised the room: right at its start, as the truth of the walk says.
    real = pose_of(matrix(scan_of(rooms, place, front["scan"])["pose"]))
    corner, corner_truth = house()["corner"]
    shift = np.linalg.inv(matrix(real)) @ matrix(corner_truth)
    monkeypatch.setitem(
        house(),
        "recognised",
        ([{**f, "pose": pose_of(shift @ matrix(f["pose"]))} for f in corner], real),
    )
    visit = walk(
        rooms,
        "recognised",
        place,
        previousScanId=front["scan"],
        arSessionId="arsession-1",
        relocalized=True,
    )
    realign(rooms, visit)
    wrong = scan_of(rooms, place, visit["scan"])
    assert wrong["placement"] == "locked"
    assert error(wrong["pose"], real)[0] > 0.1, "the bent path moved it off"

    fixed = {"later": visit, "founding": front}[whose]
    fixed["frames"] = right
    through = matrix(scan_of(rooms, place, fixed["scan"])["pose"])
    if whose == "later":
        through = through @ shift
    rewrite(rooms, fixed, [pose_of(through @ matrix(f["pose"])) for f in right])

    def visions() -> list[dict[str, Any]]:
        links = rooms.get(f"{PLACES}/{place}/scenes").json()["links"]
        return [x for x in links if x["kind"] == "vision"]

    first = visions()
    # Without `again` the pair is skipped, and nothing moves.
    ids = UUID(place), UUID(fixed["scan"])
    db.rollback()
    place_graph.apply_plan(db, place_graph.compare(db, *ids))
    db.commit()
    assert scan_of(rooms, place, visit["scan"])["pose"] == wrong["pose"]

    # By hand: a dry run says how far it would go and writes nothing, then the real one.
    monkeypatch.setattr(realign_scan, "get_session_factory", lambda: lambda: db)
    monkeypatch.setattr(realign_scan, "die_first", lambda: None)
    monkeypatch.setattr("os.nice", lambda _n: 0)
    realign_scan.main(["--scan", fixed["scan"]])
    said = capsys.readouterr().out
    ask = re.search(r"to line up with \S+: (\S+) m", said)
    assert re.search(r"standing at \S+ \S+ \S+, heading [+-]\d", said)
    assert ask is not None and float(ask[1]) == pytest.approx(
        error(wrong["pose"], real)[0], abs=0.05
    )
    assert scan_of(rooms, place, visit["scan"])["pose"] == wrong["pose"] and visions() == first

    summary = place_graph.apply_plan(db, place_graph.compare(db, *ids, again=True))
    db.commit()
    after = scan_of(rooms, place, visit["scan"])
    metres, degrees = report("measured again", after, real)
    assert metres < 0.05 and degrees < 1.0
    assert scan_of(rooms, place, front["scan"])["pose"] == real
    assert visions() != first and len(visions()) == 1
    undo = rooms.post(f"{PLACES}/{place}/placements/{summary['batch']}/undo")
    assert undo.status_code == 200, undo.text
    assert scan_of(rooms, place, visit["scan"])["pose"] == pytest.approx(wrong["pose"])
    assert visions() == first


def finish(db: Session, visit: dict[str, Any], frames: list[dict[str, Any]], out: Path) -> None:
    """A finished model for a visit, with a camera for each of its photos (scan frame)."""
    from app.models import Capture
    from app.models.enums import CaptureKind
    from app.models.scene import PhotoPose, SceneScan
    from app.worker import mesh_publish
    from tests.test_photo_poses import build
    from tests.test_scan_mesh import levels

    scan = db.get(SceneScan, UUID(visit["scan"]))
    assert scan is not None
    capture = Capture(id=uuid4(), slug=f"hex-{uuid4()}", name="Scan", kind=CaptureKind.VIDEO)
    db.add(capture)
    db.flush()
    scan.capture_id = capture.id
    job = build(db, capture.id)
    mesh_publish.publish(db, capture.id, job.id, levels(out, [0]))
    for i, frame in enumerate(frames):
        fx, fy, cx, cy = struct.unpack_from("<4f", base64.b64decode(frame["patch"]), 8)
        params = {"fx": 1000 * fx, "fy": 800 * fy, "cx": 1000 * cx, "cy": 800 * cy}
        db.add(
            PhotoPose(
                job_id=job.id,
                capture_id=capture.id,
                frame_us=i * 1_300_000,
                frame_index=i,
                device_ms=visit["clock"] + 1300 * i,
                first=False,
                status="solved" if i % 2 else "estimated",
                pose=frame["pose"],
                lens={"model": "PINHOLE", "width": 1000, "height": 800, "params": params},
            )
        )
    db.commit()


def test_a_view_looks_through_the_finished_lens() -> None:
    frame = house()["front"][0][0]
    patch = base64.b64decode(frame["patch"])
    fx, fy, cx, cy = struct.unpack_from("<4f", patch, 8)
    params = {"fx": 1000 * fx, "fy": 800 * fy, "cx": 1000 * cx, "cy": 800 * cy}
    lens: dict[str, Any] = {"model": "PINHOLE", "width": 1000, "height": 800, "params": params}
    plain = View.read(frame["pose"], patch)
    same = View.read(frame["pose"], patch, lens)
    assert np.allclose(same.xyz, plain.xyz, atol=1e-4)
    assert np.allclose(same.surface, plain.surface, atol=1e-4)
    # A bent lens: what it lifts falls back on the pixels it came from.
    bent = {**params, "k1": 0.05, "k2": -0.01, "p1": 0.001, "p2": -0.002, "cx": 1000 * cx + 9}
    uv = np.random.default_rng(1).uniform(0.05, 0.95, (200, 2))
    x, y = rays({**lens, "model": "OPENCV", "params": bent}, uv).T
    r2 = x * x + y * y
    k = 1 + bent["k1"] * r2 + bent["k2"] * r2 * r2
    u = x * k + 2 * bent["p1"] * x * y + bent["p2"] * (r2 + 2 * x * x)
    v = y * k + bent["p1"] * (r2 + 2 * y * y) + 2 * bent["p2"] * x * y
    back = np.column_stack((u * bent["fx"] + bent["cx"], v * bent["fy"] + bent["cy"]))
    assert np.abs(back - uv * [1000, 800]).max() < 0.1


def test_the_finished_cameras_give_the_heading(
    rooms: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The first real pair: the build turned scan 1's cameras in place by 0.2 to 1.1 degrees,
    and the line-up, reading the saved ones, stopped 0.57 degrees short."""
    from app.api.v1 import places

    right, truth = house()["front"]
    turned = []
    for f, angle in zip(right, np.linspace(0.2, 1.1, len(right)), strict=True):
        pose = matrix(f["pose"])
        pose[:3, :3] = Rotation.from_euler("y", -angle, degrees=True).as_matrix() @ pose[:3, :3]
        turned.append({**f, "pose": pose_of(pose)})
    monkeypatch.setitem(house(), "front", (turned, truth))
    front = walk(rooms, "front")
    place = front["place"]
    _set_session(db, front["scan"], "arsession-1")
    monkeypatch.setattr(places, "place_fit", lambda *_: None)
    real = scan_of(rooms, place, front["scan"])["pose"]
    corner, corner_truth = house()["corner"]
    shift = np.linalg.inv(matrix(real)) @ matrix(corner_truth)
    monkeypatch.setitem(
        house(),
        "recognised",
        ([{**f, "pose": pose_of(shift @ matrix(f["pose"]))} for f in corner], real),
    )
    visit = walk(
        rooms,
        "recognised",
        place,
        previousScanId=front["scan"],
        arSessionId="arsession-1",
        relocalized=True,
    )
    realign(rooms, visit)
    _, saved = report("saved cameras", scan_of(rooms, place, visit["scan"]), real)
    assert saved > 0.3, "the saved cameras turn it"

    finish(db, front, right, tmp_path / "out")
    ids = UUID(place), UUID(front["scan"])
    db.rollback()
    plan = place_graph.compare(db, *ids, again=True)
    assert plan.refined == {UUID(front["scan"])}  # the other has no finished model
    place_graph.apply_plan(db, plan)
    db.commit()
    metres, degrees = report("finished cameras", scan_of(rooms, place, visit["scan"]), real)
    assert metres < 0.05 and degrees < 0.1


def test_photos_from_the_recording_stand_alone(
    rooms: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first real pair: live photos saved with another moment's position stayed beside
    the ones taken from the recording, and the line-up read both."""
    from app.api.v1.scenes import append, scene
    from app.models.base import utcnow
    from app.models.scene import SceneScan
    from app.schemas import scene as s
    from app.worker.photo import SOURCE

    right, truth = house()["front"]
    wrong = []
    for f in right:
        pose = matrix(f["pose"])
        pose[:3, :3] = Rotation.from_euler("y", -2, degrees=True).as_matrix() @ pose[:3, :3]
        wrong.append({**f, "pose": pose_of(pose)})
    monkeypatch.setitem(house(), "front", (wrong, truth))
    front = walk(rooms, "front")
    place, sensor = UUID(front["place"]), front["sensor"]

    def views() -> list[View]:
        db.rollback()
        scan = db.get(SceneScan, UUID(front["scan"]))
        assert scan is not None
        return place_graph.scan_views(db, place, [scan], utcnow())[scan.id]

    def record(frames: list[dict[str, Any]], first: int) -> None:
        head = scene(db, place, lock=True)
        for i, f in enumerate(frames, first):
            element = s.ElementCreate(
                id=f"kf:{sensor}:full{i:05d}",
                class_name="keyframe",
                layer="photo",
                pose=f["pose"],
                bounds=[-1, -1, -1, 1, 1, 1],
                provenance="observed",
                evidence_refs=[sensor, front["scan"]],
                frame_us=i * 1_300_000,
                source=SOURCE,
            )
            value = s.RevisionCreate(
                op="upsert", element=element, expected_version=0, preview_base64=f["patch"]
            )
            append(db, head, value, utcnow())
        db.commit()

    live = len(views())
    few = place_graph.SHORTLIST - 1
    record(right[:few], 0)
    assert len(views()) == live + few, "too few to stand alone"
    record(right[few:], few)
    read = views()
    assert len(read) == len(right)
    for view, f in zip(read, right, strict=True):
        assert view.pose == pytest.approx(f["pose"])


def _set_session(db: Session, scan: str, session_id: str) -> None:
    from app.models.scene import SceneScan

    row = db.get(SceneScan, UUID(scan))
    assert row is not None
    row.ar_session_id = session_id
    db.commit()


def test_relocalized_mid_scan_joins_on_report(rooms: TestClient, db: Session) -> None:
    front = walk(rooms, "front")
    place = front["place"]
    _set_session(db, front["scan"], "arsession-2")
    visit = walk(rooms, "lookalike", place, arSessionId="arsession-2", previousScanId=front["scan"])
    # Not yet relocalized at the start: through the earlier frame, but kept apart.
    assert visit["grant"]["result"] == "approximate"
    assert scan_of(rooms, place, visit["scan"])["placement"] == "approximate"
    # The events route (claude/live-clarity) hands the event to place_graph.
    from app.models.base import utcnow
    from app.models.scene import SceneScan

    row = db.get(SceneScan, UUID(visit["scan"]))
    assert row is not None
    camera = np.eye(4)
    camera[:3, 3] = (0.4, 1.5, 6.2)
    link = place_graph.on_relocalized(db, row, utcnow(), camera.T.ravel().tolist())
    assert link is not None and link.stats["cameraPose"][:3] == pytest.approx([0.4, 1.5, 6.2])
    db.commit()
    record = scan_of(rooms, place, visit["scan"])
    assert record["placement"] == "relocalized"
    assert record["sceneGroup"] == scan_of(rooms, place, front["scan"])["sceneGroup"]


def test_nudge_places_a_scene_by_hand_and_undoes(rooms: TestClient) -> None:
    front = walk(rooms, "front")
    place = front["place"]
    back = walk(rooms, "back", place)
    before = scan_of(rooms, place, back["scan"])
    frames_before = keyframe_poses(rooms, place, back["sensor"])
    url = f"{PLACES}/{place}/scenes/{back['scan']}/pose"
    body = {
        "mode": "set",
        "x": 2.0,
        "y": 0.0,
        "z": -9.6,
        "yawDeg": 180.0,
        "uncertaintyM": 0.5,
        "uncertaintyDeg": 5.0,
    }
    reply = rooms.post(url, json=body)
    assert reply.status_code == 200, reply.text
    nudged = scan_of(rooms, place, back["scan"])
    assert nudged["placement"] == "hand" and nudged["uncertaintyM"] == pytest.approx(0.5)
    assert nudged["pose"][:3] == pytest.approx([2.0, 0.0, -9.6], abs=1e-6)
    assert math.degrees(place_graph.yaw(matrix(nudged["pose"]))) == pytest.approx(180, abs=1e-6)
    # Its keyframes moved with it.
    assert keyframe_poses(rooms, place, back["sensor"]) != frames_before
    # Adjust: half a metre east of there.
    adjust = {**body, "mode": "adjust", "x": 0.5, "z": 0.0, "yawDeg": 0.0}
    assert rooms.post(url, json=adjust).status_code == 200
    assert scan_of(rooms, place, back["scan"])["pose"][0] == pytest.approx(2.5, abs=1e-6)
    # The founding scene is the place frame: it cannot be moved by hand.
    main = scan_of(rooms, place, front["scan"])["sceneGroup"]
    assert rooms.post(f"{PLACES}/{place}/scenes/{main}/pose", json=body).status_code == 409
    # Undo is newest first: the set cannot be undone before the adjust.
    batch = reply.json()["batch"]
    assert rooms.post(f"{PLACES}/{place}/placements/{batch}/undo").status_code == 409
    latest = rooms.get(f"{PLACES}/{place}/scenes").json()["batches"][0]["batch"]
    assert rooms.post(f"{PLACES}/{place}/placements/{latest}/undo").status_code == 200
    assert rooms.post(f"{PLACES}/{place}/placements/{batch}/undo").status_code == 200
    restored = scan_of(rooms, place, back["scan"])
    assert restored["placement"] == "approximate"
    assert restored["pose"] == pytest.approx(before["pose"], abs=1e-9)
    for now, then in zip(
        sorted(keyframe_poses(rooms, place, back["sensor"])), sorted(frames_before), strict=True
    ):
        metres, degrees = error(now, then)
        assert metres < 1e-6 and degrees < 1e-4


def test_gps_and_compass_place_an_unlinked_scan() -> None:
    from app.models.scene import SceneScan

    founding = SceneScan(
        pose=[0, 0, 0, 0, 0, 0, 1],
        placement="locked",
        latitude=45.0,
        longitude=-122.0,
        location_accuracy_m=5.0,
        heading_deg=90.0,  # the place frame's -Z points east
        heading_accuracy_deg=5.0,
    )
    ref = place_graph.reference([founding])
    assert ref.heading_deg == pytest.approx(90)
    # 20 m north, facing north (-Z bearing 0).
    north = 20 / 110_540.0
    scan = SceneScan(
        latitude=45.0 + north, longitude=-122.0, heading_deg=0.0, heading_accuracy_deg=5.0
    )
    prior = place_graph.approximate(scan, ref)
    # Place -Z is east, so +X is south and north is -X.
    assert prior.pose[:3, 3] == pytest.approx([-20, 0, 0], abs=1e-6)
    # The scan's -Z (north) is the place's -X: a turn of +90 degrees about up.
    forward = prior.pose[:3, :3] @ [0, 0, -1]
    assert forward == pytest.approx([-1, 0, 0], abs=1e-9)
    assert prior.sigma_deg == pytest.approx(math.hypot(5, 5))
    assert prior.sigma_m == pytest.approx(math.sqrt(15**2 + 5**2 + 2 * 6**2))
    # No compass: yaw unknown, still placed, direction folded into the position error.
    blind = place_graph.approximate(SceneScan(latitude=45.0 + north, longitude=-122.0), ref)
    assert blind.sigma_deg == 180
    unknown = place_graph.reference([SceneScan(**{**_fields(founding), "heading_deg": None})])
    far = place_graph.approximate(scan, unknown)
    assert far.sigma_m is not None and far.sigma_m > 20
    assert far.pose[:3, 3] == pytest.approx([0, 0, 0])


def _fields(scan: Any) -> dict[str, Any]:
    keys = ("pose", "placement", "latitude", "longitude", "location_accuracy_m", "heading_deg")
    return {k: getattr(scan, k) for k in keys}


def test_pose_graph_holds_the_larger_scene_and_moves_the_other() -> None:
    a, b, c = (UUID(int=i) for i in (1, 2, 3))
    truth = {
        a: place_graph.planar(0, 0, 0, 0),
        b: place_graph.planar(4, 0, 1, 0.3),
        c: place_graph.planar(8, 0, -2, -0.7),
    }

    def edge(x: UUID, y: UUID, noise: float = 0.0) -> place_graph.Edge:
        rel = np.linalg.inv(truth[y]) @ truth[x]
        rel[:3, 3] += noise
        return place_graph.Edge(x, y, rel, 0.02, 0.5, "vision")

    start = {a: truth[a], b: truth[b], c: place_graph.planar(30, 0, 30, 2.0)}
    solved = place_graph.optimise(
        {a: truth[a], b: truth[b]}, [c], start, [edge(a, b), edge(c, b, 0.01), edge(c, a, -0.01)]
    )
    assert solved[c][:3, 3] == pytest.approx(truth[c][:3, 3], abs=0.02)
    assert place_graph.yaw(solved[c]) == pytest.approx(-0.7, abs=1e-3)
    sigma = place_graph.spread({a: (0, 0)}, [a, b, c], [edge(a, b), edge(c, b)])
    assert sigma[c][0] == pytest.approx(math.hypot(0.02, 0.02))
