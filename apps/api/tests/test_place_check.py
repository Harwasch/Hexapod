"""The photo check may decline a new automatic edge, never a person's decision."""

from typing import Any
from uuid import UUID

import numpy as np
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.scenes import append
from app.config import get_settings
from app.models.base import utcnow
from app.models.scene import PlaceLink, Scene, SceneScan
from app.schemas import scene as s
from app.services import place_graph as graph
from app.services.relocalize import Fit, View
from app.services.scene_history import visible_elements
from tests.test_places import ROOT, observation, start
from tests.test_places import rooms as rooms
from tests.test_scan_mesh import realign_place


def _photo(db: Session, head: Scene, scan: SceneScan, seed: int) -> None:
    item = s.ElementCreate(
        id=f"kf:{scan.sensor_id}:1",
        layer="photo",
        class_name="keyframe",
        pose=[0, 0, 0.25, 0, 0, 0, 1],
        bounds=[0, 0, 0, 1, 1, 1],
        evidence_refs=[str(scan.sensor_id)],
        provenance="observed",
    )
    append(
        db,
        head,
        s.RevisionCreate(
            op="upsert", element=item, expected_version=0, preview_base64=observation(seed)["patch"]
        ),
        utcnow(),
    )


def _pair(db: Session, monkeypatch: pytest.MonkeyPatch) -> tuple[Scene, SceneScan, SceneScan]:
    head, (old, scan) = realign_place(db, 1)
    scan.result = scan.placement = "approximate"
    scan.scene_group = scan.id
    scan.uncertainty_deg = 180
    _photo(db, head, old, 1)
    _photo(db, head, scan, 2)
    db.commit()
    # An apparently good live fit despite different pictures of the same flat surface.
    fit = Fit(
        graph.planar(0.025, 0, 0, 0),
        {"rmsM": 0.01, "spreadM": 1.0, "inliers": 900, "fraction": 0.8},
    )
    monkeypatch.setattr(graph, "solve", lambda *_: fit)
    return head, old, scan


def test_hold_is_visible_retryable_and_bounded(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    head, old, scan = _pair(db, monkeypatch)
    before = (scan.pose, scan.placement, scan.scene_group, head.version)
    for target in (scan, old, scan):
        graph.realign(db, head.id, target.id)
        db.commit()
        assert not graph.scenes(db, head.id)["links"]
        assert (scan.pose, scan.placement, scan.scene_group, head.version) == before
        assert scan.realigned_at
        assert len(visible_elements(db, head.id, utcnow(), utcnow())) == 2
    (audit,) = list(db.scalars(select(PlaceLink).where(PlaceLink.scene_id == head.id)))
    assert (
        audit.removed_reason == "picture-contradiction" and audit.removed_at and not audit.batch_id
    )
    assert audit.transform == scan.pose
    monkeypatch.setattr(get_settings(), "place_check", False)
    graph.realign(db, head.id, scan.id)
    db.commit()
    assert len(graph.scenes(db, head.id)["links"]) == 1
    assert scan.pose[0] == pytest.approx(0.025)


def test_supported_neighbour_still_joins(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    head, old, scan = _pair(db, monkeypatch)
    from app.models.scene import Sensor

    phone = Sensor(scene_id=head.id, name="Second", kind="phone", simulated=False)
    db.add(phone)
    db.flush()
    other = SceneScan(
        scene_id=head.id,
        sensor_id=phone.id,
        stopped_at=utcnow(),
        scene_group=old.id,
        placement="locked",
        result="matched",
    )
    db.add(other)
    db.flush()
    _photo(db, head, other, 2)
    db.commit()
    graph.realign(db, head.id, scan.id)
    db.commit()
    edges = list(db.scalars(select(PlaceLink).where(PlaceLink.scene_id == head.id)))
    assert {(e.b_scan_id, e.removed_reason) for e in edges} == {
        (old.id, "picture-contradiction"),
        (other.id, None),
    }


@pytest.mark.parametrize("stop", [MemoryError, TimeoutError, ValueError])
@pytest.mark.parametrize("second_pass", [False, True])
def test_check_failure_leaves_live(
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    stop: type[Exception],
    second_pass: bool,
) -> None:
    from app.services import place_check

    head, _, scan = _pair(db, monkeypatch)

    def fail(*_: Any) -> None:
        raise stop(str(scan.id))

    if second_pass:
        # The first contradiction alone may never survive a failed second pass.
        monkeypatch.setattr(place_check._Pair, "prediction", fail)
    else:
        monkeypatch.setattr(place_check, "check", fail)
    warnings: list[str] = []
    monkeypatch.setattr(graph.log, "warning", warnings.append)
    graph.realign(db, head.id, scan.id)
    assert len(graph.scenes(db, head.id)["links"]) == 1
    assert warnings == ["Picture check unavailable, keeping live comparison"]


def test_person_confirms_the_suggested_place(
    rooms: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import place_check

    monkeypatch.setattr(place_check, "check", lambda *_: pytest.fail("checked a confirmed match"))
    frame = observation()
    start(rooms, [frame])
    start(rooms, [frame], choice="new")
    key, _ = start(rooms)
    url = f"{ROOT}/phone/{key}/match"
    body = {"keyframes": [frame]}
    target = rooms.post(url, json=body).json()["suggestion"]["sceneId"]
    assert rooms.post(url, json={**body, "choice": target}).json()["sceneId"] == target
    scan = db.get(SceneScan, UUID(key))
    assert scan and scan.result == "confirmed"
    scan.stopped_at = utcnow()
    db.commit()
    graph.realign(db, scan.scene_id, scan.id)
    assert any(e["kind"] == "start" for e in graph.scenes(db, scan.scene_id)["links"])


@pytest.mark.parametrize(
    "source",
    ["estimated", "inferred", "browser", "hand", "confirmed", "moved", "group", "existing", "off"],
)
def test_unmeasured_or_protected_edges_do_not_run_check(
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
    source: str,
) -> None:
    from app.models.scene import Element, Sensor
    from app.services import place_check

    head, old, scan = _pair(db, monkeypatch)
    if source == "estimated" or source == "inferred":
        element = db.scalar(select(Element).where(Element.id == f"kf:{old.sensor_id}:1"))
        assert element
        if source == "estimated":
            element.data = {**element.data, "evidence_refs": [str(old.sensor_id), "estimated:true"]}
        else:
            element.data = {**element.data, "provenance": "inferred"}
    elif source == "browser":
        phone = db.get(Sensor, scan.sensor_id)
        assert phone
        phone.kind = "browser"
    elif source == "hand":
        scan.placement = "hand"
    elif source in ("confirmed", "moved"):
        scan.result = source
    elif source == "group":
        scan.scene_group = old.id
    elif source == "existing":
        graph.link(db, head.id, scan, old, "vision", np.eye(4), (1, 1), {}, None, utcnow())
    else:
        monkeypatch.setattr(get_settings(), "place_check", False)
        monkeypatch.setattr(
            graph, "_check_pictures", lambda *_: pytest.fail("checked with flag off")
        )
    db.commit()
    monkeypatch.setattr(place_check, "check", lambda *_: pytest.fail("checked protected pair"))
    plan = graph.compare(db, head.id, scan.id)
    assert not plan.contradictions
    assert len(plan.candidates) == (0 if source == "existing" else 1)
    if source == "off":
        assert all(type(v) is View for v in plan.mine)


def test_missing_evidence_never_vetoes() -> None:
    import base64
    import io
    import math

    from PIL import Image

    from app.services import place_check

    pose = [0.0, 0.0, 0.25, 0.0, 0.0, 0.0, 1.0]
    views = [View.read(pose, base64.b64decode(observation(k)["patch"])) for k in (1, 2)]
    a, b = views
    assert place_check.check([a], [b], np.eye(4), math.inf)
    assert not place_check.check([a], [], np.eye(4), math.inf)
    assert not place_check.check([a], [b], graph.planar(20, 0, 0, 0), math.inf)
    image = b.patch
    jpeg = io.BytesIO()
    Image.new("L", (640, 360), 80).save(jpeg, "JPEG")
    b.patch = b.patch[: 24 + 2 * 80 * 60] + jpeg.getvalue()
    assert not place_check.check([a], [b], np.eye(4), math.inf)
    b.patch = image
    a.patch = a.patch[:24] + bytes(80 * 60 * 2) + a.patch[24 + 2 * 80 * 60 :]
    assert not place_check.check([a], [b], np.eye(4), math.inf)


def test_hold_refreshes_tracking_then_allows_a_hand_move(
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    head, _, scan = _pair(db, monkeypatch)
    scan.walked_m = 4
    # A tracking edge internal to the floating group must survive.
    from app.models.scene import Sensor

    sensor = Sensor(scene_id=head.id, name="Map", kind="phone", simulated=True)
    db.add(sensor)
    db.flush()
    peer = SceneScan(
        scene_id=head.id,
        sensor_id=sensor.id,
        scene_group=scan.id,
        placement="approximate",
        result="approximate",
        stopped_at=utcnow(),
    )
    db.add(peer)
    db.flush()
    edge = graph.link(db, head.id, scan, peer, "relocalized", np.eye(4), (1, 1), {}, None, utcnow())
    db.commit()
    graph.realign(db, head.id, scan.id)
    db.commit()
    assert edge.removed_at is None and edge.stats["walkedM"] == 4
    assert scan.realigned_at and scan.placement == "approximate"
    graph.nudge(db, head.id, scan.id, graph.planar(1, 0, 0, 0), adjust=True, sigma=(1, 1))
    assert graph.Placement.of(scan).placement == "hand"


def test_changed_view_invalidates_a_hold(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    head, old, scan = _pair(db, monkeypatch)
    plan = graph.compare(db, head.id, scan.id)
    assert old.id in plan.contradictions
    append(db, head, s.RevisionCreate(op="remove", id=f"kf:{old.sensor_id}:1"), utcnow())
    db.commit()
    graph.apply_plan(db, plan)
    db.commit()
    assert db.scalar(select(PlaceLink).where(PlaceLink.scene_id == head.id)) is None


def test_failed_audit_rolls_back_the_hold(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    head, _, scan = _pair(db, monkeypatch)

    def fail(*_: Any) -> None:
        raise RuntimeError("cannot write")

    monkeypatch.setattr(graph, "_record_hold", fail)
    graph.realign(db, head.id, scan.id)
    db.commit()
    assert len(graph.scenes(db, head.id)["links"]) == 1


def test_independent_search_cannot_reward_unrelated_shifts() -> None:
    from math import inf

    from app.services import place_check

    # The odd cells all shift right. Voting cells shift left and cannot
    # explain themselves, despite perfect individual matches inside 100 mm.
    rng = np.random.default_rng(17)
    a, b = np.zeros((120, 240), np.uint8), np.zeros((120, 240), np.uint8)
    uv = []
    for i in range(6):
        x, y = 20 + 38 * i, 60
        dx = 6 if i % 2 else -6
        patch = rng.integers(0, 256, (11, 11), np.uint8)
        a[y - 5 : y + 6, x - 5 : x + 6] = patch
        b[y - 5 : y + 6, x + dx - 5 : x + dx + 6] = patch
        uv.append([x + 0.5, y + 0.5])
    cells = np.column_stack((np.arange(6), np.zeros((6, 2), int)))
    pair = place_check._Pair(
        a,
        b,
        np.array(uv),
        np.array(uv),
        np.full(6, 2.0),
        np.array([200, 200]),
        cells,
        np.ones(6, bool),
        inf,
    )
    scores = list(pair.scores(shifted=True))
    assert len(scores) == 3
    assert all(score < 0.5 for _, score in scores)
    np.testing.assert_allclose(pair.prediction()[:, 0] - pair.xy[:, 0], 6)

    # The same six pixels at four metres suggest 120 mm. Limit that to
    # 100 mm, which predicts ten pixels at two metres and five at four.
    pair.z[1::2] = 4
    np.testing.assert_allclose(pair.prediction()[:, 0] - pair.xy[:, 0], [10, 5] * 3)
    pair.valid[-1] = False
    np.testing.assert_array_equal(pair.prediction(), pair.xy)
    assert list(pair.scores(shifted=True)) == list(pair.scores(shifted=False))


def test_supported_live_pose_needs_no_shift(monkeypatch: pytest.MonkeyPatch) -> None:
    import base64
    import math

    from app.services import place_check

    view = View.read([0, 0, 0.25, 0, 0, 0, 1], base64.b64decode(observation()["patch"]))
    monkeypatch.setattr(
        place_check._Pair, "prediction", lambda _: pytest.fail("overruling a supported fit")
    )
    assert not place_check.check([view], [view], np.eye(4), math.inf)


def test_coherent_shift_can_release_a_hold_without_moving_cameras() -> None:
    import base64
    import math

    from app.services import place_check

    pose = [0.0, 0.0, 0.25, 0.0, 0.0, 0.0, 1.0]
    photo = View.read(pose.copy(), base64.b64decode(observation()["patch"]))
    fit = graph.planar(0.078125, 0, 0, 0)  # Six pixels at three metres.
    saved = fit.copy()
    assert place_check._review([photo], [photo], fit, math.inf, shifted=False)
    assert not place_check.check([photo], [photo], fit, math.inf)
    assert photo.pose == pose
    np.testing.assert_array_equal(fit, saved)
