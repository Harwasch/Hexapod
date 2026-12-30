"""One place, many scenes, on a simulated house (tools/live sim.house).

The person picks the place before every scan. Front and back of the house never overlap;
a later back walk overlaps the first back walk; a walk round the corner bridges front and
back; a lookalike house in the same GPS cell must never merge. Errors are against the
simulator's truth, in the founding front walk's frame (the place frame).
"""

import base64
import builtins
import gzip
import logging
import math
import struct
import sys
import time
from functools import cache
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

import numpy as np
import pytest
from fastapi.testclient import TestClient
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models import Capture
from app.models.base import utcnow
from app.models.enums import CaptureKind
from app.models.scene import PlaceLink, Scene, ScenePlacement, ScenePreview, SceneScan
from app.schemas import scene as s
from app.services import place_graph
from app.services.relocalize import Fit, matrix, pose_of
from app.services.scene_history import visible_elements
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


def _joint_scene(db: Session) -> tuple[Scene, SceneScan, SceneScan]:
    """A floating camera with a point, a box and a quantised splat."""
    from app.api.v1.scenes import append
    from tests.test_places import observation
    from tests.test_scan_mesh import realign_place

    head, (anchor, scan) = realign_place(db, 1)
    capture = Capture(id=uuid4(), slug=f"hex-{uuid4()}", name="Visit", kind=CaptureKind.VIDEO)
    db.add(capture)
    db.flush()
    scan.capture_id = capture.id
    scan.placement = "approximate"
    scan.uncertainty_m = 2.1234567
    device = scan.sensor_id
    key = f"kf:{device}:1"
    xyz = b"".join(x.to_bytes(3, "little", signed=True) for x in (377, 812, -1383))
    raw = (
        struct.pack("<4sIIBBBB", b"NGSP", 2, 1, 0, 12, 0, 0)
        + xyz
        + bytes(range(7))
        + bytes([128] * 3)
    )
    spz = base64.b64encode(gzip.compress(raw, mtime=0)).decode()
    point = [0.125, 0.625, -1.25, 0, 0, 0, 1]
    for name, layer, kind, refs, preview in (
        (
            f"kf:{anchor.sensor_id}:1",
            "photo",
            "keyframe",
            [str(anchor.sensor_id)],
            observation(1)["patch"],
        ),
        (key, "photo", "keyframe", [str(device)], observation(2)["patch"]),
        ("tile:own", "photo", "spz", [key], spz),
        ("tile:place", "photo", "spz", [key], spz),
        ("box", "tiles", "chair", [f"{device}:1"], None),
    ):
        item = s.ElementCreate(
            id=name,
            layer=layer,
            class_name=kind,
            pose=point,
            bounds=[0, 0, -2, 1, 1, -1],
            parts=[s.TilePart(pose=point, size=[1, 1, 1], color=0)] if name == "box" else None,
            provenance="observed",
            evidence_refs=refs,
        )
        append(
            db,
            head,
            s.RevisionCreate(op="upsert", expected_version=0, element=item, preview_base64=preview),
            utcnow(),
        )
    db.commit()
    return head, anchor, scan


def _geometry(db: Session, head: Scene, scan: SceneScan) -> dict[str, Any]:
    now = utcnow()
    out: dict[str, Any] = {"scan": list(scan.pose)}
    for e in visible_elements(db, head.id, now, now):
        if e.id == f"kf:{scan.sensor_id}:1":
            out["point"] = e.pose
        if e.id == "box" and e.parts:
            out["box"] = e.bounds
            out["part"] = e.parts[0].pose
        if e.id == "tile:place":
            preview = db.get(ScenePreview, (head.id, e.version))
            assert preview
            out["fused"] = list(gzip.decompress(preview.content))
        if e.id == "tile:own":
            preview = db.get(ScenePreview, (head.id, e.version))
            assert preview
            raw = gzip.decompress(preview.content)
            out["tile"] = [
                int.from_bytes(raw[i : i + 3], "little", signed=True) / 4096 for i in (16, 19, 22)
            ]
            out["rotation"] = list(raw[-3:])
    assert len(out) >= 6
    return out


def test_joint_undo_twenty_rounds(db: Session) -> None:
    head, anchor, scan = _joint_scene(db)
    original = _geometry(db, head, scan)
    assert "fused" in original
    worst = dict.fromkeys(original, 0.0)
    transform = place_graph.at(np.array([0.12345, 0.04123, -0.23765]), math.radians(5))
    for _ in range(20):
        # Directly authorise a fresh batch for the stress test. Automatic re-linking
        # after undo is separately forbidden and tested through realign_capture.
        now, batch = utcnow(), uuid4()
        place_graph.link(
            db,
            head.id,
            scan,
            anchor,
            "vision",
            transform,
            (0.02, 1),
            {"method": "joint"},
            batch,
            now,
        )
        placement = place_graph.settle(db, head, "realign", now, batch, joint=True)
        assert placement["moves"] and scan.placement == "locked"
        db.commit()
        place_graph.undo(db, head.id, batch)
        db.commit()
        current = _geometry(db, head, scan)
        for k in original:
            worst[k] = max(worst[k], float(np.max(np.abs(np.subtract(current[k], original[k])))))
    log.info("20 cycles, peak absolute differences %s", worst)
    assert not any(worst.values()), worst
    assert current == original
    assert scan.uncertainty_m == 2.1234567 and scan.scene_group is None


def _live_fit(*_: Any) -> Fit:
    return Fit(
        place_graph.at(np.array([0.1, 0.2, -0.3]), 0.1),
        {"fraction": 0.95, "inliers": 500, "rmsM": 0.01, "spreadM": 1.1},
    )


def test_joint_off_uses_exact_legacy_path(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings.model_fields["joint_solve"].default is False
    monkeypatch.delenv("JOINT_SOLVE", raising=False)
    monkeypatch.setattr(get_settings(), "joint_solve", False)
    monkeypatch.setattr(place_graph, "solve", _live_fit)
    imports = builtins.__import__

    def guard(name: str, *args: Any, **kwargs: Any) -> Any:
        assert "joint_" not in name
        if name == "app.services" and len(args) >= 3:
            assert all("joint_" not in key for key in args[2] or ())
        return imports(name, *args, **kwargs)

    def run(legacy: bool) -> tuple[Any, ...]:
        head, _, scan = _joint_scene(db)
        capture = scan.capture_id
        assert capture
        db.expunge_all()
        statements: list[str] = []

        def record(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
            statements.append(statement)

        engine = db.get_bind()
        event.listen(engine, "before_cursor_execute", record)
        try:
            if legacy:
                owner = db.scalar(select(SceneScan).where(SceneScan.capture_id == capture))
                assert owner
                place, key = owner.scene_id, owner.id
                db.rollback()
                plan = place_graph.compare(db, place, key, budget_s=place_graph.BUILT_BUDGET_S)
                db.rollback()
                place_graph.apply_plan(db, plan)
            else:
                with monkeypatch.context() as context:
                    context.setattr(builtins, "__import__", guard)
                    place_graph.realign_capture(db, capture)
            db.commit()
        finally:
            event.remove(engine, "before_cursor_execute", record)
        edge = db.scalars(select(PlaceLink).where(PlaceLink.scene_id == head.id)).one()
        history = list(db.scalars(select(ScenePlacement).where(ScenePlacement.scene_id == head.id)))
        moves = [
            (r.reason, r.before["pose"], r.after["pose"], r.after["placement"]) for r in history
        ]
        current = db.get(SceneScan, scan.id)
        assert current and current.placement == "locked" and moves
        return (
            statements,
            edge.kind,
            edge.stats,
            edge.transform,
            edge.sigma_m,
            edge.sigma_deg,
            moves,
            _geometry(db, head, current),
        )

    assert run(True) == run(False)


def _capture_visit(db: Session, rgb: bool) -> tuple[Scene, SceneScan, SceneScan]:
    from app.api.v1.scenes import append
    from tests.test_scan_mesh import realign_place

    sys.path.insert(0, str(LIVE))
    try:
        from sim import house as simulation  # type: ignore[import-not-found]
        from sim import room
    finally:
        sys.path.remove(str(LIVE))
    # Use the dependency-light renderer already used by the API's house test.
    path = [
        ((float(x), 1.6, 2.15), (0.27 * float(x), 1.1, -1.4)) for x in np.linspace(-2.15, 2.15, 18)
    ]
    with (
        patch.object(simulation, "boxes", return_value=room.BASE),
        patch.dict(simulation.WALKS, front=path),
    ):
        source = simulation.house.__wrapped__(44001)
        target = simulation.house.__wrapped__(45001)
        if rgb:
            target = source
        else:
            for j in (0, 3, 4, 15, 16, 17, 18):
                tile = slice(j * 256, (j + 1) * 256)
                target.texture[tile] = source.texture[tile]
        scans = [simulation.walk("front", 0, source)[0], simulation.walk("front", 1, target)[0]]
    head, (anchor, query) = realign_place(db, 1)
    capture = Capture(id=uuid4(), slug=f"hex-{uuid4()}", name="Revisit", kind=CaptureKind.VIDEO)
    db.add(capture)
    db.flush()
    query.placement = "approximate"
    query.capture_id = capture.id
    for owner, photos in zip((anchor, query), scans, strict=True):
        for i, p in enumerate(photos):
            measured = owner is anchor or not rgb
            if not measured:
                p.depth[:] = 0
            item = s.ElementCreate(
                id=f"kf:{owner.sensor_id}:{100 + i}",
                class_name="keyframe",
                layer="photo",
                pose=p.pose.tolist(),
                bounds=[-5, -5, -5, 5, 5, 5],
                provenance="observed" if measured else "inferred",
                evidence_refs=[str(owner.sensor_id)] + ([] if measured else ["estimated:true"]),
            )
            append(
                db,
                head,
                s.RevisionCreate(
                    op="upsert",
                    element=item,
                    expected_version=0,
                    preview_base64=base64.b64encode(p.patch()).decode(),
                ),
                utcnow(),
            )
    db.commit()
    return head, anchor, query


@pytest.mark.parametrize("rgb", [True, False])
def test_joint_capture_accept_undo_or_audit_live_contradiction(
    db: Session, monkeypatch: pytest.MonkeyPatch, rgb: bool
) -> None:
    monkeypatch.setattr(get_settings(), "joint_solve", True)
    head, anchor, scan = _capture_visit(db, rgb)
    assert scan.capture_id
    before = list(scan.pose)
    result = place_graph.realign_capture(db, scan.capture_id)
    db.commit()
    assert result
    links = list(db.scalars(select(PlaceLink).where(PlaceLink.scene_id == head.id)))
    (edge,) = [row for row in links if row.removed_at is None]
    assert edge.kind == "vision" and scan.placement == "locked" and result["moves"]
    if not rgb:
        # A bent true revisit also contradicted live. Leave the live decision intact.
        assert edge.stats.get("method") != "joint"
        (audit,) = [row for row in links if row.removed_reason == "joint-refused"]
        assert audit.stats["reason"] == "contradicting region" and audit.removed_at
        assert audit.stats["method"] == "joint" and audit.batch_id is None
        assert audit.transform == pose_of(np.linalg.inv(matrix(anchor.pose)) @ matrix(scan.pose))
        assert len(place_graph.scenes(db, head.id)["links"]) == 1
        return
    assert len(links) == 1 and edge.stats["method"] == "joint"
    assert edge.stats["sharedBias"] == "unknown" and len(edge.stats["areas"]) == 3
    assert all(a["estimateMm"] is None and len(a["centre"]) == 3 for a in edge.stats["areas"])
    place_graph.undo(db, head.id, UUID(result["batch"]))
    db.commit()
    assert scan.pose == before and str(scan.placement) == "approximate"
    assert edge.removed_reason == "undone"
    place_graph.realign_capture(db, scan.capture_id)
    db.commit()
    assert not place_graph.scenes(db, head.id)["links"] and scan.pose == before


def test_joint_refusal_only_adds_an_audit_row(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    head, anchor, scan = _joint_scene(db)
    scan.walked_m = 5
    place_graph.link(
        db, head.id, scan, anchor, "relocalized", np.eye(4), (1, 5), {}, None, utcnow()
    )
    db.commit()
    capture = scan.capture_id
    assert capture
    now = utcnow()
    monkeypatch.setattr(place_graph, "utcnow", lambda: now)
    monkeypatch.setattr(place_graph, "solve", lambda *_: None)
    monkeypatch.setattr(place_graph, "agree", lambda *_: None)

    def run(enabled: bool) -> tuple[Any, ...]:
        monkeypatch.setattr(get_settings(), "joint_solve", enabled)
        result = place_graph.realign_capture(db, capture)
        db.flush()
        assert result
        links = list(db.scalars(select(PlaceLink).where(PlaceLink.scene_id == head.id)))
        active = [
            (e.id, e.transform, e.sigma_m, e.sigma_deg, e.stats) for e in links if not e.removed_at
        ]
        audits = [e for e in links if e.removed_reason == "joint-refused"]
        assert [e.stats["reason"] for e in audits] == (["insufficient views"] if enabled else [])
        scans = [
            {c.name: getattr(row, c.name) for c in SceneScan.__table__.columns}
            for row in place_graph.place_scans(db, head.id, fresh=True)
        ]
        moves = [
            (r.scan_id, r.reason, r.before, r.after, r.created_at)
            for r in db.scalars(
                select(ScenePlacement)
                .where(ScenePlacement.scene_id == head.id)
                .order_by(ScenePlacement.scan_id)
            )
        ]
        elements = [e.model_dump() for e in visible_elements(db, head.id, now, now)]
        return scans, active, moves, elements, _geometry(db, head, scan)

    baseline = run(False)
    assert baseline[1][0][-1]["walkedM"] == 5 and baseline[2] and scan.realigned_at == now
    db.rollback()  # Replay the very same place, including its existing tracking link.
    assert run(True) == baseline


@pytest.mark.parametrize("edit", ["none", "keyframe", "pose", "undo"])
def test_joint_refusal_or_stale_read_keeps_live_placement(
    db: Session, monkeypatch: pytest.MonkeyPatch, edit: str
) -> None:
    from app.api.v1.scenes import append
    from app.services import joint_solve
    from tests.test_places import observation

    monkeypatch.setattr(get_settings(), "joint_solve", True)
    head, anchor, scan = _joint_scene(db)
    assert scan.capture_id
    current = _geometry(db, head, scan)
    plan_apply = place_graph.apply_plan
    monkeypatch.setattr(place_graph, "solve", lambda *_: None)
    monkeypatch.setattr(place_graph, "agree", lambda *_: None)

    def decide(
        scans: list[list[joint_solve.Photo]], live: Any, deadline: float
    ) -> joint_solve.Review:
        assert not db.in_transaction() and live is None and deadline > time.monotonic()
        return joint_solve.Review(
            {"method": "joint", "reason": "no seed"}, None if edit == "none" else _live_fit()
        )

    def intervene(session: Session, plan: place_graph.Comparison) -> dict[str, Any]:
        if edit == "keyframe":
            now = utcnow()
            frame = next(
                e
                for e in visible_elements(db, head.id, now, now)
                if e.id.startswith(f"kf:{anchor.sensor_id}:")
            )
            item = s.ElementCreate.model_validate(
                frame.model_dump(exclude={"created_at", "version", "superseded_at"})
            )
            append(
                db,
                head,
                s.RevisionCreate(
                    op="upsert",
                    element=item,
                    expected_version=frame.version,
                    preview_base64=observation(3)["patch"],
                ),
                now,
            )
        elif edit == "pose":
            anchor.pose = pose_of(_live_fit().transform)
        elif edit == "undo":
            edge = place_graph.link(
                db, head.id, scan, anchor, "vision", np.eye(4), (0.1, 1), {}, None, utcnow()
            )
            edge.removed_at, edge.removed_reason = utcnow(), "undone"
        db.commit()
        return plan_apply(session, plan)

    monkeypatch.setattr(joint_solve, "review", decide)
    monkeypatch.setattr(place_graph, "apply_plan", intervene)
    response = place_graph.realign_capture(db, scan.capture_id)
    db.commit()
    assert response
    assert current == _geometry(db, head, scan)
    assert not place_graph.scenes(db, head.id)["links"]
    assert scan.scene_group in (None, scan.id) and scan.placement == "approximate"
    assert scan.realigned_at is not None
    assert all(
        "originals" not in row.before
        for row in db.scalars(select(ScenePlacement).where(ScenePlacement.scene_id == head.id))
    )
    audit = db.scalars(select(PlaceLink).where(PlaceLink.removed_reason == "joint-refused")).one()
    assert audit.removed_at and audit.stats["reason"] == (
        "no seed" if edit == "none" else "stale or refused"
    )
    np.testing.assert_allclose(
        matrix(audit.transform), np.linalg.inv(matrix(anchor.pose)) @ matrix(scan.pose)
    )


@pytest.mark.parametrize("stop", ["memory", "deadline"])
def test_joint_stop_preserves_live_link(
    db: Session, monkeypatch: pytest.MonkeyPatch, stop: str
) -> None:
    from app.services import joint_check, joint_solve

    monkeypatch.setattr(get_settings(), "joint_solve", True)
    _head, _, scan = _joint_scene(db)
    assert scan.capture_id
    monkeypatch.setattr(place_graph, "solve", _live_fit)
    monkeypatch.setattr(
        joint_solve,
        "solve",
        lambda scans, live, **kw: joint_solve.Result(live, joint_check.Verdict(reason=stop)),
    )
    place_graph.realign_capture(db, scan.capture_id)
    db.commit()
    active = db.scalars(select(PlaceLink).where(PlaceLink.removed_at.is_(None))).one()
    np.testing.assert_allclose(matrix(active.transform), _live_fit().transform)
    assert scan.placement == "locked" and active.stats == _live_fit().stats
    audit = db.scalars(select(PlaceLink).where(PlaceLink.removed_reason == "joint-refused")).one()
    assert audit.stats["reason"] == stop and audit.removed_at
    np.testing.assert_allclose(matrix(audit.transform), matrix(scan.pose))


def test_joint_skips_locked_capture(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services import joint_solve

    monkeypatch.setattr(get_settings(), "joint_solve", True)
    head, anchor, scan = _joint_scene(db)
    scan.placement, scan.scene_group = "locked", anchor.id
    db.commit()
    before = _geometry(db, head, scan)
    assert scan.capture_id
    with patch.object(joint_solve, "review") as review:
        place_graph.realign_capture(db, scan.capture_id)
        db.commit()
        review.assert_not_called()
    assert before == _geometry(db, head, scan)


def test_joint_depth_requires_observed_phone_range(db: Session) -> None:
    from app.api.v1.scenes import append
    from app.models.scene import Sensor
    from tests.test_places import observation

    head, anchor, scan = _joint_scene(db)
    sensor = db.get(Sensor, anchor.sensor_id)
    assert sensor
    sensor.kind = "browser"
    scan.tracking_resets = 1
    for i in (2, 3):
        item = s.ElementCreate(
            id=f"kf:{scan.sensor_id}:{i}",
            class_name="keyframe",
            layer="photo",
            pose=scan.pose,
            bounds=[0, 0, 0, 1, 1, 1],
            provenance="inferred" if i == 2 else "observed",
            evidence_refs=[str(scan.sensor_id)] + (["estimated:true"] if i == 3 else []),
        )
        append(
            db,
            head,
            s.RevisionCreate(
                op="upsert",
                element=item,
                expected_version=0,
                preview_base64=observation(i)["patch"],
            ),
            utcnow(),
        )
    db.commit()
    read = place_graph.JointRead()
    views = place_graph.scan_views(db, head.id, [anchor, scan], utcnow(), joint=read)
    assert len(views[scan.id]) == 3 and len(views[anchor.id]) == 1
    assert [p.measured for p in read.photos[scan.id]] == [True, False, False]
    assert not read.photos[anchor.id][0].measured
    assert not any(p.motion for p in read.photos[scan.id])
