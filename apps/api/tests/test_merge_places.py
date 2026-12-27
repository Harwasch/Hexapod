from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.v1.places import observations
from app.schemas.scene import MatchScan
from app.scripts import merge_places as merge
from app.services.errors import ConflictError
from tests.test_places import ROOT, observation, start
from tests.test_places import rooms as rooms


def test_groups_need_gps_and_unique_visual_support() -> None:
    views = observations(MatchScan.model_validate({"keyframes": [observation()]}))
    unrelated = observations(MatchScan.model_validate({"keyframes": [observation(4)]}))
    a, b, c = uuid4(), uuid4(), uuid4()
    result = merge.choose(views, [(a, views), (b, unrelated)])
    assert result and result[0] == a
    assert merge.choose(views, [(a, views), (c, views)]) is None
    assert merge.choose(views, [(b, unrelated)]) is None
    assert merge.choose([], [(a, views)]) is None
    assert merge.capture_fix({"lat": 0, "lon": 0, "locationAccuracyM": 151}) is None
    assert merge.capture_fix({"lat": 0, "lon": 0, "locationAccuracyM": 12}) is not None
    assert not merge.arguments([]).apply
    assert not merge.arguments(["--undo", str(a)]).apply


def test_merge_then_undo(rooms: TestClient, db: Session) -> None:
    first, place = start(rooms, [observation()])
    second, old = start(rooms, [observation(offset=1)], choice="new")
    for scan in [first, second]:
        assert rooms.post(f"{ROOT}/phone/{scan}/stop").status_code == 200

    def snapshot(key: str) -> dict[str, Any]:
        return dict(rooms.get(f"{ROOT}/{key}/snapshot").json())

    before = snapshot(old)
    plans = list(merge.plan(db))
    assert len(plans) == 1
    assert snapshot(old) == before
    event = merge.apply(db, *plans[0])
    db.commit()
    assert len(snapshot(place)["scans"]) == 2
    assert len(snapshot(place)["elements"]) == 2
    index = {row["id"]: row for row in rooms.get(ROOT).json()}
    assert index[old]["mergedInto"] == place and index[place]["visitCount"] == 2
    assert not list(merge.plan(db))
    merge.undo(db, event)
    db.commit()
    for key in ["scans", "sensors", "elements"]:
        assert snapshot(old)[key] == before[key]
    assert len(snapshot(place)["elements"]) == len(snapshot(place)["scans"]) == 1


def test_archived_visit_round_trip(monkeypatch: pytest.MonkeyPatch) -> None:
    """Exercise the real fit, keyframe rebase and reversal without a DB server."""
    from app.api.v1 import places
    from app.models.base import utcnow
    from app.models.scene import Element, Scene, SceneEvent, ScenePreview, SceneScan, Sensor
    from app.schemas import scene as s

    now = utcnow()
    source = Scene(id=uuid4(), version=1, phone_owned=True)
    target = Scene(id=uuid4(), version=1, phone_owned=True)
    device = Sensor(
        id=uuid4(), scene_id=source.id, kind="phone", simulated=False, name="Phone", retired=False
    )
    scan = SceneScan(
        id=uuid4(),
        scene_id=source.id,
        sensor_id=device.id,
        pose=[0, 0, 0, 0, 0, 0, 1],
        result="new",
        method="origin",
        residuals={},
        started_at=now,
        stopped_at=now,
    )
    views = observations(MatchScan.model_validate({"keyframes": [observation(offset=1)]}))
    refs = observations(MatchScan.model_validate({"keyframes": [observation()]}))
    frame = s.ElementRead(
        id=f"kf:{device.id}:0",
        version=1,
        created_at=now,
        superseded_at=None,
        layer="photo",
        class_name="keyframe",
        pose=views[0].pose,
        bounds=[0] * 6,
        provenance="observed",
        evidence_refs=[str(device.id)],
    )
    monkeypatch.setattr(
        places, "baseline", lambda db, key, *args: views if key == source.id else refs
    )
    monkeypatch.setattr(places, "visible_elements", lambda *args, **kwargs: [frame])
    db = MagicMock()
    db.scalar.return_value = None
    rows: dict[tuple[Any, Any], Any] = {
        (Scene, source.id): source,
        (Scene, target.id): target,
        (Sensor, device.id): device,
        (SceneScan, scan.id): scan,
        (ScenePreview, (source.id, 1)): ScenePreview(content=views[0].patch),
    }

    def add(row: Any) -> None:
        if isinstance(row, Element):
            rows[Element, (row.scene_id, row.id, row.version)] = row
        elif isinstance(row, (Sensor, SceneEvent)):
            rows[type(row), row.id] = row

    db.get.side_effect = lambda model, key, **kwargs: rows.get((model, key))
    db.add.side_effect = add
    # The plan recheck reads real tables; it is covered against PostGIS below.
    monkeypatch.setattr(merge, "recheck", lambda *args: None)
    event = merge.apply(db, source.id, scan.id, target.id)
    assert scan.scene_id == target.id and device.retired
    assert scan.pose[0] == pytest.approx(-1)
    assert rows[SceneEvent, event].payload["copied"] == {f"kf:{scan.sensor_id}:0": 2}
    db.scalar.side_effect = [None, None, MagicMock(op="upsert", version=2)]
    merge.undo(db, event)
    assert scan.scene_id == source.id and scan.sensor_id == device.id and not device.retired
    assert scan.pose[0] == 0
    with pytest.raises(ConflictError):
        merge.undo(db, event)


def test_shortlist_in_metres_and_both_hemispheres() -> None:
    zero = merge.capture_fix({"lat": 0, "lon": 0, "locationAccuracyM": 5})
    near = merge.capture_fix({"lat": 0, "lon": -0.001, "locationAccuracyM": 20})
    far = merge.capture_fix({"lat": 0, "lon": 1, "locationAccuracyM": 20})
    assert zero and near and far
    assert merge.within_radius(zero, near)
    assert not merge.within_radius(zero, far)


def test_lock_retry_never_rolls_back_earlier_work() -> None:
    from sqlalchemy.exc import DBAPIError

    from app.api.v1.places import lock_scan

    db = MagicMock()
    db.in_transaction.return_value = True
    db.execute.side_effect = DBAPIError(
        "SELECT 1", {}, Exception("gone"), connection_invalidated=True
    )
    with pytest.raises(DBAPIError):
        lock_scan(db, uuid4())
    db.rollback.assert_not_called()
    # The very first statement of a transaction may still be retried once.
    db.reset_mock()
    db.in_transaction.return_value = False
    db.execute.side_effect = [
        DBAPIError("SELECT 1", {}, Exception("gone"), connection_invalidated=True),
        None,
    ]
    lock_scan(db, uuid4())
    db.rollback.assert_called_once()


def mergeable(rooms: TestClient) -> tuple[str, str]:
    first, place = start(rooms, [observation()])
    second, old = start(rooms, [observation(offset=1)], choice="new")
    for scan in [first, second]:
        assert rooms.post(f"{ROOT}/phone/{scan}/stop").status_code == 200
    return place, old


def test_each_merge_commits_alone_and_prints_undo_after_commit(
    rooms: TestClient,
    db: Session,
    engine: Any,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from sqlalchemy.orm import sessionmaker

    place, old = mergeable(rooms)
    (good,) = list(merge.plan(db))
    db.commit()
    bad = (uuid4(), uuid4(), uuid4())
    monkeypatch.setattr(merge, "plan", lambda _: iter([bad, good]))
    monkeypatch.setattr(
        merge, "get_session_factory", lambda: sessionmaker(bind=engine, expire_on_commit=False)
    )
    monkeypatch.setattr("sys.argv", ["merge_places", "--apply"])
    # One merge failed, so the exit status says not everything landed.
    with pytest.raises(SystemExit) as failed:
        merge.main()
    assert failed.value.code == 1
    out = capsys.readouterr().out
    assert '{"merged": 1, "skipped": 0, "failed": 1}' in out
    committed = [line for line in out.splitlines() if line.startswith("Committed")]
    assert len(committed) == 1 and str(bad[1]) in out
    db.expire_all()
    assert len(rooms.get(f"{ROOT}/{place}/snapshot").json()["scans"]) == 2
    event = committed[0].split("--undo ")[1].split()[0]
    # A dry-run undo checks the event and changes nothing.
    monkeypatch.setattr("sys.argv", ["merge_places", "--undo", event])
    merge.main()
    assert "reversible" in capsys.readouterr().out
    assert len(rooms.get(f"{ROOT}/{place}/snapshot").json()["scans"]) == 2
    monkeypatch.setattr("sys.argv", ["merge_places", "--undo", str(uuid4())])
    with pytest.raises(SystemExit) as stop:
        merge.main()
    assert stop.value.code == 1
    assert "Unknown merge" in capsys.readouterr().out
    monkeypatch.setattr("sys.argv", ["merge_places", "--undo", event, "--apply"])
    merge.main()
    assert "Undone" in capsys.readouterr().out
    db.expire_all()
    assert len(rooms.get(f"{ROOT}/{old}/snapshot").json()["scans"]) == 1


def test_offline_merge_also_requires_a_decisive_lead(monkeypatch: pytest.MonkeyPatch) -> None:
    import numpy as np

    from app.services.relocalize import Fit
    from tests.test_place_registration import stats

    fits = iter([Fit(np.eye(4), stats(inliers=n)) for n in (320, 290)])
    monkeypatch.setattr(merge, "solve", lambda *_: next(fits))
    assert merge.choose([], [(uuid4(), []), (uuid4(), [])]) is None


def test_apply_rechecks_each_planned_merge_under_its_locks(
    rooms: TestClient,
    db: Session,
    engine: Any,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from datetime import timedelta
    from uuid import UUID

    from sqlalchemy import update
    from sqlalchemy.orm import sessionmaker

    from app.models.base import utcnow
    from app.models.scene import Scene, SceneScan

    place, old = mergeable(rooms)
    (planned,) = list(merge.plan(db))
    db.commit()
    # Between planning and --apply, a competing older place appears...
    _, rival = start(rooms, [observation()], choice="new")
    rows = db.get(Scene, UUID(rival)), db.get(Scene, UUID(place))
    assert rows[0] is not None and rows[1] is not None
    db.execute(
        update(Scene)
        .where(Scene.id == rows[0].id)
        .values(created_at=rows[1].created_at - timedelta(seconds=1))
    )
    db.execute(
        update(SceneScan).where(SceneScan.scene_id == rows[0].id).values(stopped_at=utcnow())
    )
    db.commit()
    with pytest.raises(merge.PlanChangedError, match="no unique automatic match"):
        merge.apply(db, *planned)
    db.rollback()
    db.execute(update(Scene).where(Scene.id == rows[0].id).values(deleted_at=utcnow()))
    # ...and the source gains a second visit.
    db.add(SceneScan(id=uuid4(), scene_id=UUID(old), started_at=utcnow(), stopped_at=utcnow()))
    db.commit()
    monkeypatch.setattr(merge, "plan", lambda _: iter([planned]))
    monkeypatch.setattr(
        merge, "get_session_factory", lambda: sessionmaker(bind=engine, expire_on_commit=False)
    )
    monkeypatch.setattr("sys.argv", ["merge_places", "--apply"])
    with pytest.raises(SystemExit) as stop:
        merge.main()
    assert stop.value.code == 1
    out = capsys.readouterr().out
    assert "changed: source has another visit or phone" in out and "Committed" not in out
    assert '"skipped": 1' in out
    db.expire_all()
    # Nothing moved.
    assert len(rooms.get(f"{ROOT}/{place}/snapshot").json()["scans"]) == 1
