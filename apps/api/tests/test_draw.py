import base64
import io
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pydantic import ValidationError
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.api import gate
from app.api.deps import _db
from app.config import Settings, get_settings
from app.main import create_app
from app.models import DrawView, Scene
from app.models.account import FOUNDER_ACCOUNT_ID
from app.models.base import utcnow
from app.models.scene import Calibration, SceneEvent, SceneScan, Sensor
from app.schemas import draw as s
from app.services import draw, place_retention
from app.services.errors import ConflictError, InvalidInputError
from app.storage import S3Storage, get_storage
from tests.test_scan_lockdown import OPERATOR, WRITE, bearer
from tests.test_scan_lockdown import locked as locked
from tests.test_scan_lockdown import rooms as rooms

CAMERA = dict(width=1280, height=720, fx=700, fy=700, cx=640, cy=360, pose=[2, 3, 4, 0, 0, 0, 1])
CAL = dict(
    intrinsics=[500, 510, 319.5, 179.5],
    pose=[1, 2, 3, 0, 0, 0, 1],
    resolution=[640, 360],
    quality=1,
    method="manual",
    registration="registered",
)
WORKER = bearer(gate.live_service_key(WRITE))


def payload(**kw: object) -> dict[str, object]:
    return dict(camera=CAMERA, model="atlas", idempotencyKey=str(uuid4())) | kw


def encoded(fmt: str = "PNG", size: tuple[int, int] = (1280, 720)) -> str:
    out = io.BytesIO()
    Image.new("RGB", size).save(out, fmt)
    return base64.b64encode(out.getvalue()).decode()


def test_schema_and_placement() -> None:
    body = payload(automatic=False)
    assert (
        s.DrawRequest.model_validate(body).model_dump(by_alias=True, mode="json", exclude_none=True)
        == body
    )
    with pytest.raises(ValidationError):
        s.DrawRequest.model_validate(payload(automatic=True, hiddenSensorId=str(uuid4())))
    for bad in (
        {"fx": 0},
        {"cy": float("nan")},
        {"fy": True},
        {"width": 720},
        {"height": 721},
        {"pose": [0] * 7},
        {"pose": [1] * 7},
        {"pose": [0, 1, 2]},
        {"distortion": [0]},
    ):
        with pytest.raises(ValidationError):
            s.DrawRequest.model_validate(payload(camera=CAMERA | bad))
    for invalid in ({"model": "unknown"}, {"idempotencyKey": ""}, {"hiddenSensorId": "x"}):
        with pytest.raises(ValidationError):
            s.DrawRequest.model_validate(payload(**invalid))
    with pytest.raises(ValidationError):
        s.DrawProgress(lease=uuid4(), stage="drawing")
    with pytest.raises(ValidationError):
        s.DrawFail(lease=uuid4(), error_code="timeout", billed=False, cost_usd=1)
    assert draw.placed(Calibration(data=CAL))
    for broken in ({"registration": "lost"}, {"resolution": None}, {"intrinsics": [0, 1, 2, 3]}):
        assert not draw.placed(Calibration(data=CAL | broken))
    for picture in (encoded("GIF"), encoded(size=(1, 2)), "!", "AAAA"):
        with pytest.raises(InvalidInputError):
            draw.image_data(picture)


def test_gate_without_postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    # Use the actual bearer gate and dependency chain. Stand in for the ownership queries.
    settings = Settings(
        api_write_token=WRITE,
        api_service_keys=None,
        draw_view="off",
        draw_models=("atlas",),
        draw_daily_cap_cents=200,
        draw_request_cap_cents=50,
    )
    app = create_app(settings)
    scene_id = uuid4()
    db = MagicMock(spec=Session)
    db.get.return_value = Scene(id=scene_id, name="Studio", owner_id=FOUNDER_ACCOUNT_ID)
    db.scalar.side_effect = lambda stmt: (
        db.get.return_value.owner_id if "scenes.owner_id" in str(stmt) else 0
    )

    # Gate and handler have independent SQLAlchemy state, including transaction events.
    # Only the queries themselves are doubles. No connection is opened.
    def sessions() -> Iterator[Session]:
        with Session() as session:
            monkeypatch.setattr(session, "get", db.get)
            monkeypatch.setattr(session, "scalar", db.scalar)
            monkeypatch.setattr(session, "scalars", db.scalars)
            monkeypatch.setattr(session, "execute", db.execute)
            yield session

    app.dependency_overrides[_db] = sessions
    url = f"/api/v1/scenes/{scene_id}/draw"
    with TestClient(app) as client:
        assert client.get(url + "/status", headers=OPERATOR).status_code == 404
        assert client.post(url + "/claim", headers=WORKER).status_code == 404
        settings.draw_view = "owner"
        assert client.get(url + "/status").status_code == 401
        assert client.get(url + "/status", headers=WORKER).status_code == 403
        assert client.post(url + "/claim", headers=OPERATOR).status_code == 403
        status = client.get(url + "/status", headers=OPERATOR)
        assert status.status_code == 200 and status.json()["remainingUsd"] == 2
        assert (
            client.post(url, headers=OPERATOR, json=payload(camera=CAMERA | {"fx": 0})).status_code
            == 422
        )
        assert status.json()["remainingByModelUsd"] == {"atlas": 2}
        settings.draw_models = ("atlas", "worldverse")
        for cap, models in (
            (0, []),
            (50, ["atlas"]),
            (68, ["atlas"]),
            (69, ["atlas", "worldverse"]),
            (201, []),
        ):
            settings.draw_request_cap_cents = cap
            assert client.get(url + "/status", headers=OPERATOR).json()["models"] == models
        for account in (uuid4(), FOUNDER_ACCOUNT_ID):
            db.get.return_value.owner_id = account
            monkeypatch.setattr(
                gate, "identify", lambda *_: gate.Caller("customer", db.get.return_value.owner_id)
            )
            r = client.get(url + "/status", headers=OPERATOR)
            assert r.status_code == (200 if account == FOUNDER_ACCOUNT_ID else 404)


@pytest.mark.parametrize(
    ("billed", "cost", "expected"), [(False, None, 0), (True, None, 500_000), (True, 0.12, 120_000)]
)
def test_failure_settlement(billed: bool, cost: float | None, expected: int) -> None:
    row = DrawView(reserved_micros=500_000, request={"model": "atlas"})
    draw.fail(row, s.DrawFail(lease=uuid4(), error_code="timeout", billed=billed, cost_usd=cost))
    assert row.status == "failed" and row.cost_micros == expected


def test_single_authorization_and_settlement(storage: S3Storage) -> None:
    request = s.DrawRequest.model_validate(payload())
    now = utcnow()
    db = MagicMock(spec=Session)
    settings = Settings(draw_models=("atlas",), draw_request_cap_cents=50, draw_daily_cap_cents=100)
    row = DrawView(
        id=uuid4(),
        scene_id=uuid4(),
        request=request.model_dump(mode="json"),
        camera=CAMERA,
        lease=uuid4(),
        reserved_micros=500_000,
        stage="collecting",
        status="collecting",
        skipped=[],
        created_at=now,
        deadline=now + timedelta(minutes=5),
    )
    prepare = s.DrawProgress(lease=row.lease, stage="preparing")
    start = s.DrawProgress(
        lease=row.lease, stage="drawing", estimate_usd=0.4, source_sensor_ids=[uuid4()]
    )
    with pytest.raises(ConflictError):
        draw.progress(db, settings, row, start, None)
    draw.progress(db, settings, row, prepare, None)
    row.created_at = now - timedelta(days=1)
    with pytest.raises(ConflictError, match="expired"):
        draw.progress(db, settings, row, start, None)
    row.created_at = now
    with pytest.raises(ConflictError):
        draw.progress(db, settings, row, start.model_copy(update={"estimate_usd": 0.51}), None)
    row.deadline = now
    with pytest.raises(ConflictError, match="expired"):
        draw.progress(db, settings, row, start, None)
    row.deadline = now + timedelta(minutes=5)
    with pytest.raises(InvalidInputError, match="sources"):
        draw.progress(db, settings, row, start.model_copy(update={"source_sensor_ids": []}), None)
    draw.progress(db, settings, row, start, None)
    assert row.source_sensor_ids == start.source_sensor_ids
    assert draw.job(row).context is None  # older worker
    with pytest.raises(ConflictError):
        draw.progress(db, settings, row, start, None)
    finish = s.DrawFinish(
        lease=row.lease, picture=encoded(), seconds=1, cost_usd=0.0820001, model_version="v1"
    )
    pending = finish.model_copy(update={"unconfirmed_assets": 3})
    row.request["model"] = "worldverse"
    with pytest.raises(InvalidInputError):
        draw.finish(row, pending, storage)
    row.request["model"] = "atlas"
    draw.finish(row, pending, storage)
    assert draw.job(row).unconfirmed_assets == 3
    assert draw.job(row).cost_usd == 0.082001
    assert storage.get_object(draw.key(row, "picture")) == base64.b64decode(finish.picture)
    from app.api.v1.draw import draw_progress, fail_draw, finish_draw

    db.scalar.return_value = row
    db.get.return_value = Scene(id=row.scene_id)
    row.deadline = now
    cleanup = s.DrawCleanup(lease=row.lease, stage="cleanup", unconfirmed_assets=2)
    with pytest.raises(ConflictError):
        draw_progress(
            row.scene_id,
            row.id,
            cleanup.model_copy(update={"lease": uuid4()}),
            db,
            settings,
            storage,
        )
    saved = draw_progress(row.scene_id, row.id, cleanup, db, settings, storage)
    assert saved.unconfirmed_assets == 2 and saved.status == "done"
    sink = MagicMock()
    assert finish_draw(row.scene_id, row.id, finish, db, sink) == saved
    sink.put_object.assert_not_called()
    late = s.DrawFail(lease=row.lease, error_code="timeout", billed=False)
    assert fail_draw(row.scene_id, row.id, late, db) == saved
    with pytest.raises(ConflictError):
        finish_draw(row.scene_id, row.id, finish.model_copy(update={"lease": uuid4()}), db, sink)


@pytest.fixture
def ready(
    locked: TestClient, db: Session, storage: S3Storage, monkeypatch: pytest.MonkeyPatch
) -> str:
    settings = get_settings()
    for name, value in dict(
        draw_view="owner",
        draw_models=("atlas", "worldverse"),
        draw_daily_cap_cents=100,
        draw_request_cap_cents=50,
        api_service_keys=None,
    ).items():
        monkeypatch.setattr(settings, name, value)
    locked.app.dependency_overrides[get_storage] = lambda: storage  # type: ignore[attr-defined]
    place = Scene(name="Studio")
    db.add(place)
    db.commit()
    return f"/api/v1/scenes/{place.id}/draw"


def test_hidden_score_and_purge(
    ready: str, locked: TestClient, db: Session, storage: S3Storage
) -> None:
    scene_id = UUID(ready.split("/")[-2])
    camera = Sensor(
        scene_id=scene_id, name="Camera", kind="fixed", simulated=False, calibration_version=2
    )
    db.add(camera)
    db.flush()
    now = utcnow()
    db.add_all(
        [
            Calibration(
                sensor_id=camera.id, version=1, data=CAL, created_at=now - timedelta(hours=2)
            ),
            Calibration(
                sensor_id=camera.id, version=2, data=CAL | {"pose": CAMERA["pose"]}, created_at=now
            ),
        ]
    )
    db.commit()
    assert locked.get(ready + "/status", headers=OPERATOR).json()["sensors"][0]["id"] == str(
        camera.id
    )
    body = payload(hiddenSensorId=str(camera.id))
    created = locked.post(ready, headers=OPERATOR, json=body)
    assert created.status_code == 202
    job = created.json()
    assert job["instant"] is None
    url = ready + "/jobs/" + job["id"]
    assert locked.post(ready, headers=OPERATOR, json=body).json() == job
    assert (
        locked.post(ready, headers=OPERATOR, json=body | {"model": "worldverse"}).status_code == 409
    )
    assert locked.put(url + "/score", headers=OPERATOR, json={"score": "good"}).status_code == 409
    claim = locked.post(ready + "/claim", headers=WORKER).json()
    assert claim["job"]["status"] == "collecting"
    assert locked.post(ready + "/claim", headers=WORKER).json() is None
    lease = {"lease": claim["lease"]}
    prep = locked.post(
        url + "/progress",
        headers=WORKER,
        json=lease
        | dict(
            stage="preparing",
            realPhotoOffsetMs=-3600000,
            calibrationVersion=1,
            realPhotoCamera=CAMERA | {"pose": CAL["pose"]},
        ),
    )
    assert prep.json()["camera"]["pose"] == CAL["pose"]
    sources = [uuid4(), uuid4()]
    start = lease | dict(stage="drawing", estimateUsd=0.25, sourceSensorIds=list(map(str, sources)))
    assert locked.post(url + "/progress", headers=WORKER, json=start).status_code == 200
    assert locked.post(url + "/progress", headers=WORKER, json=start).status_code == 409
    stored = db.scalar(select(DrawView.source_sensor_ids).where(DrawView.id == UUID(job["id"])))
    assert stored and set(stored) == {*sources, camera.id}
    finish = lease | dict(picture=encoded(), modelVersion="v1", seconds=2, costUsd=0.1)
    assert locked.post(url + "/finish", headers=WORKER, json=finish).status_code == 422
    finish["realPhoto"] = encoded("JPEG")
    finish["unconfirmedAssets"] = 3
    result = locked.post(url + "/finish", headers=WORKER, json=finish).json()
    assert result["unconfirmedAssets"] == 3
    cleanup = lease | dict(stage="cleanup", unconfirmedAssets=1)
    assert locked.post(url + "/progress", headers=OPERATOR, json=cleanup).status_code == 403
    assert locked.post(url + "/progress", headers=WORKER, json=cleanup).status_code == 200
    result = locked.post(url + "/finish", headers=WORKER, json=finish).json()
    assert result["unconfirmedAssets"] == 1
    assert "sourceSensorIds" not in result
    assert result["realPhotoOffsetMs"] == -3600000 and result["costUsd"] == 0.1
    assert locked.get(ready + "/status", headers=OPERATOR).json()["remainingUsd"] == 0.9
    assert locked.get(ready + "/jobs", headers=OPERATOR).json() == [result]
    for field in ("picture", "realPhoto"):
        path = result[field + "Url"]
        assert locked.get(path, headers=WORKER).status_code == 403
        r = locked.get(path, headers=OPERATOR)
        assert r.headers["cache-control"] == "private, no-store"
        assert r.content == base64.b64decode(finish[field])
    for score in ("good", "bad", None):
        assert (
            locked.put(url + "/score", headers=OPERATOR, json={"score": score}).json()["score"]
            == score
        )
        assert locked.get(url, headers=OPERATOR).json()["score"] == score
    camera.retired = True
    db.commit()
    assert locked.post(ready, headers=OPERATOR, json=body).json()["id"] == job["id"]
    assert locked.delete(ready.removesuffix("/draw"), headers=OPERATOR).status_code == 204
    assert locked.get(result["pictureUrl"], headers=OPERATOR).status_code == 404
    place_retention.purge(db, utcnow() + timedelta(days=8), write=True, stores=[storage])
    db.commit()
    assert not storage.list_objects(f"places/{scene_id}/draw/").objects
    assert db.get(DrawView, UUID(job["id"])) is None


def test_last_slot_is_atomic_across_places(ready: str, engine: Engine, db: Session) -> None:
    settings = get_settings()
    other = Scene(name="Second")
    db.add(other)
    db.commit()
    ids = [UUID(ready.split("/")[-2]), other.id]
    draw.reserve(db, settings, other.id, s.DrawRequest.model_validate(payload()))
    db.commit()
    barrier = Barrier(2)

    def submit(scene_id: UUID) -> bool:
        with Session(engine) as session:
            barrier.wait(timeout=10)
            try:
                draw.reserve(session, settings, scene_id, s.DrawRequest.model_validate(payload()))
                session.commit()
                return True
            except ConflictError as error:
                assert error.code == "over_limit"
                return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(submit, ids)) == 1
    assert draw.remaining(db, settings, utcnow(), "atlas") == 0


def test_daily_limit_is_per_model(
    ready: str, locked: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "draw_request_cap_cents", 100)
    assert locked.post(ready, headers=OPERATOR, json=payload()).status_code == 202
    status = locked.get(ready + "/status", headers=OPERATOR).json()
    assert status["remainingByModelUsd"] == {"atlas": 0, "worldverse": 1}
    assert status["remainingUsd"] == 0 and status["dailyLimitUsd"] == 1
    refused = locked.post(ready, headers=OPERATOR, json=payload())
    assert refused.status_code == 409 and refused.json()["code"] == "over_limit"
    other = locked.post(ready, headers=OPERATOR, json=payload(model="worldverse"))
    assert other.status_code == 202
    status = locked.get(ready + "/status", headers=OPERATOR).json()
    assert status["remainingByModelUsd"] == {"atlas": 0, "worldverse": 0}


def test_lost_worker_and_failed_charge(ready: str, locked: TestClient, db: Session) -> None:
    for billed in (False, True, None):
        job = locked.post(ready, headers=OPERATOR, json=payload()).json()
        url = ready + "/jobs/" + job["id"]
        claim = locked.post(ready + "/claim", headers=WORKER).json()
        fail = dict(lease=claim["lease"], errorCode="timeout", billed=bool(billed))
        if billed is None:
            row = db.scalars(select(DrawView).where(DrawView.id == UUID(job["id"]))).one()
            row.deadline = utcnow() - timedelta(seconds=1)
            db.commit()
            assert locked.post(url + "/fail", headers=WORKER, json=fail).status_code == 409
        else:
            assert locked.post(url + "/fail", headers=WORKER, json=fail).status_code == 200
        result = locked.get(url, headers=OPERATOR).json()
        assert result["status"] == "failed" and result["errorCode"] == "timeout"
        assert result["costUsd"] == (0.5 if billed else 0)
        assert locked.post(url + "/fail", headers=WORKER, json=fail).status_code == 409
    assert locked.post(ready, headers=OPERATOR, json=payload()).status_code == 202


def test_hidden_fixed_uses_exact_lens_version() -> None:
    db = MagicMock(spec=Session)
    db.scalar.return_value = Calibration(data=CAL, version=3)
    camera = Sensor(id=uuid4(), kind="fixed")
    settings = Settings()
    row = DrawView(stage="collecting", started_at=utcnow() - timedelta(seconds=5))
    prep = s.DrawProgress(
        lease=uuid4(),
        stage="preparing",
        real_photo_offset_ms=0,
        calibration_version=3,
        real_photo_camera=s.DrawCamera.model_validate(CAMERA),
    )
    with pytest.raises(ConflictError):
        draw.progress(db, settings, row, prep.model_copy(update={"calibration_version": 2}), camera)
    with pytest.raises(ValidationError):
        s.DrawProgress(
            lease=uuid4(), stage="preparing", real_photo_offset_ms=0, calibration_version=3
        )
    draw.progress(db, settings, row, prep, camera)
    assert row.camera["pose"] == CAMERA["pose"] and row.camera["fx"] == 700
    assert not draw.placed(Calibration(data=CAL | {"registration": None}))
    with pytest.raises(ValidationError):
        s.DrawProgress(
            lease=uuid4(), stage="preparing", real_photo_camera=s.DrawCamera.model_validate(CAMERA)
        )


def test_discovery_reclaim_and_cancel(
    ready: str, locked: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api.v1.scenes import room_sensors
    from app.services import live_wake

    wake = MagicMock()
    monkeypatch.setattr(live_wake.WAKER, "nudge", wake)
    locked.app.dependency_overrides[room_sensors] = lambda: []  # type: ignore[attr-defined]
    scene_id = ready.split("/")[-2]
    for authorize in (False, True):
        job = locked.post(ready, headers=OPERATOR, json=payload()).json()
        url = ready + "/jobs/" + job["id"]
        active = locked.get("/api/v1/scenes/active", headers=WORKER)
        assert active.json() == [scene_id]
        assert active.headers["X-Live-Draw"] == active.headers["X-Live-Draw-Only"] == scene_id
        assert locked.get("/api/v1/scenes/active", headers=OPERATOR).json() == []
        claim = locked.post(ready + "/claim", headers=WORKER).json()
        lease = {"lease": claim["lease"]}
        assert locked.post(url + "/heartbeat", headers=WORKER, json=lease).status_code == 200
        assert (
            locked.post(
                url + "/progress", headers=WORKER, json=lease | {"stage": "preparing"}
            ).status_code
            == 200
        )
        if authorize:
            assert (
                locked.post(
                    url + "/progress",
                    headers=WORKER,
                    json=lease
                    | {"stage": "drawing", "estimateUsd": 0.1, "sourceSensorIds": [str(uuid4())]},
                ).status_code
                == 200
            )
        row = db.get(DrawView, UUID(job["id"]))
        assert row
        row.heartbeat = utcnow() - timedelta(seconds=31)
        db.commit()
        reclaimed = locked.post(ready + "/claim", headers=WORKER).json()
        if authorize:
            assert reclaimed is None
        else:
            assert reclaimed["lease"] != lease["lease"]
            assert locked.post(url + "/heartbeat", headers=WORKER, json=lease).status_code == 409
            lease["lease"] = reclaimed["lease"]
        assert locked.post(url + "/cancel", headers=WORKER).status_code == 403
        done = locked.post(url + "/cancel", headers=OPERATOR).json()
        assert done["errorCode"] == "cancelled" and done["costUsd"] == (0.5 if authorize else 0)
        assert locked.post(url + "/heartbeat", headers=WORKER, json=lease).status_code == 409
        finish = lease | dict(picture=encoded(), modelVersion="v1", seconds=2, costUsd=0.1)
        assert locked.post(url + "/finish", headers=WORKER, json=finish).status_code == 409
        assert locked.get(url, headers=OPERATOR).json() == done
        assert locked.get("/api/v1/scenes/active", headers=WORKER).json() == []
    assert wake.call_count == 2


def test_heartbeat_and_cancellation_without_postgres() -> None:
    from app.api.v1.draw import cancel_draw, claim_draw, draw_heartbeat

    db = MagicMock(spec=Session)
    now = utcnow()
    row = DrawView(
        id=uuid4(),
        scene_id=uuid4(),
        request=s.DrawRequest.model_validate(payload()).model_dump(mode="json"),
        camera=CAMERA,
        reserved_micros=500_000,
        stage="queued",
        status="queued",
        skipped=[],
        created_at=now,
        deadline=now + timedelta(minutes=5),
    )
    db.scalar.return_value = row
    claim = claim_draw(row.scene_id, db)
    assert claim and row.heartbeat and row.started_at
    assert claim.model_dump(by_alias=True)["recordContext"] is True
    assert claim.job.instant == int(row.started_at.timestamp() * 1000) + 4000
    lease = s.DrawLease(lease=claim.lease)
    with pytest.raises(ConflictError):
        draw_heartbeat(row.scene_id, row.id, s.DrawLease(lease=uuid4()), db)
    draw_heartbeat(row.scene_id, row.id, lease, db)
    report = s.DrawLease(lease=claim.lease, step="read_scan", step_seconds={"capture": 5})
    draw_heartbeat(row.scene_id, row.id, report, db)
    result = cancel_draw(row.scene_id, row.id, db)
    assert result.stage == "failed" and result.failed_stage == "collecting"
    assert result.step == "read_scan" and result.step_seconds == {"capture": 5}
    assert result.error_code == "cancelled" and result.cost_usd == 0
    with pytest.raises(ConflictError):
        draw_heartbeat(row.scene_id, row.id, lease, db)
    row.stage = row.status = "drawing"
    assert cancel_draw(row.scene_id, row.id, db).cost_usd == 0.5
    with pytest.raises(ConflictError):
        draw.finish(
            row,
            s.DrawFinish(
                lease=claim.lease, picture=encoded(), seconds=1, cost_usd=0.1, model_version="test"
            ),
            MagicMock(),
        )
    assert row.cost_micros == 500_000 and row.error_code == "cancelled"
    from app.api.v1.draw import draw_progress

    cleanup = s.DrawCleanup(lease=claim.lease, stage="cleanup", unconfirmed_assets=1)
    updated = draw_progress(row.scene_id, row.id, cleanup, db, Settings(), MagicMock())
    assert updated.unconfirmed_assets == 1 and updated.error_code == "cancelled"
    assert updated.cost_usd == 0.5 and updated.picture_url is None


def test_concurrent_claims(ready: str, locked: TestClient, engine: Engine) -> None:
    from app.api.v1.draw import claim_draw

    job = locked.post(ready, headers=OPERATOR, json=payload()).json()
    barrier = Barrier(2)

    def claim() -> s.DrawClaim | None:
        with Session(engine) as session:
            barrier.wait(timeout=10)
            return claim_draw(UUID(ready.split("/")[-2]), session)

    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = [pool.submit(claim) for _ in range(2)]
        wins = [c for f in claims if (c := f.result())]
    assert len(wins) == 1 and str(wins[0].job.id) == job["id"]


def test_daily_boundary(
    ready: str, locked: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api.v1 import draw as routes

    midnight = utcnow().replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    now = midnight - timedelta(seconds=10)
    monkeypatch.setattr(draw, "utcnow", lambda: now)
    monkeypatch.setattr(routes, "utcnow", lambda: now)
    jobs = []
    for _ in range(2):
        job = locked.post(ready, headers=OPERATOR, json=payload()).json()
        url = ready + "/jobs/" + job["id"]
        lease = dict(lease=locked.post(ready + "/claim", headers=WORKER).json()["lease"])
        assert (
            locked.post(
                url + "/progress", headers=WORKER, json=lease | dict(stage="preparing")
            ).status_code
            == 200
        )
        jobs.append((url, lease))
    start = dict(stage="drawing", estimateUsd=0.1, sourceSensorIds=[str(uuid4())])
    url, lease = jobs[0]
    assert locked.post(url + "/progress", headers=WORKER, json=lease | start).status_code == 200
    assert draw.remaining(db, get_settings(), now, "atlas") == 0
    now = midnight
    assert draw.remaining(db, get_settings(), now, "atlas") == draw.USD
    finish = lease | dict(picture=encoded(), modelVersion="v1", seconds=2, costUsd=0.1)
    assert locked.post(url + "/finish", headers=WORKER, json=finish).status_code == 200
    url, lease = jobs[1]
    assert locked.post(url + "/progress", headers=WORKER, json=lease | start).status_code == 409
    assert draw.remaining(db, get_settings(), now, "atlas") == draw.USD


@pytest.mark.parametrize("code", ["timeout", "provider_error"])
def test_worldverse_uncertain_cost_keeps_reservation(code: s.DrawCode) -> None:
    row = DrawView(request={"model": "worldverse"}, reserved_micros=900_000)
    draw.fail(row, s.DrawFail(lease=uuid4(), error_code=code, billed=True, cost_usd=0.1))
    assert row.cost_micros == 900_000


def test_hidden_phone_without_calibration() -> None:
    db = MagicMock(spec=Session)
    camera = Sensor(id=uuid4(), scene_id=uuid4(), kind="phone")
    row = DrawView(stage="collecting", started_at=utcnow() - timedelta(seconds=5))
    prep = s.DrawProgress(
        lease=uuid4(),
        stage="preparing",
        real_photo_offset_ms=0,
        real_photo_camera=s.DrawCamera.model_validate(CAMERA),
    )
    db.scalars.return_value = []
    with pytest.raises(ConflictError):
        draw.progress(db, Settings(), row, prep, camera)
    db.scalars.return_value = [camera.id]
    draw.progress(db, Settings(), row, prep, camera)
    assert row.camera == CAMERA


def test_private_draw_sources() -> None:
    sources = [uuid4(), uuid4()]
    progress = s.DrawProgress.model_validate(
        dict(lease=uuid4(), stage="drawing", estimateUsd=0.1, sourceSensorIds=sources)
    )
    assert progress.source_sensor_ids == sources
    assert "sourceSensorIds" not in s.DrawProgress.model_json_schema()["properties"]
    assert "sourceSensorIds" not in progress.model_dump(by_alias=True)
    assert str(sources[0]) not in repr(progress)


def test_phone_placement_and_scan_purge(
    ready: str, locked: TestClient, db: Session, storage: S3Storage
) -> None:
    place = UUID(ready.split("/")[-2])
    now = utcnow()
    phones = []
    for result, placement in [
        ("new", "locked"),
        ("relocalized", "relocalized"),
        ("pending", "locked"),
        ("unregistered", "locked"),
        ("confirmed", "hand"),
        ("approximate", "approximate"),
    ]:
        phone = Sensor(scene_id=place, kind="phone", name="Camera", simulated=False)
        db.add(phone)
        db.flush()
        db.add(
            SceneScan(
                scene_id=place,
                sensor_id=phone.id,
                result=result,
                placement=placement,
                stopped_at=now,
            )
        )
        phones.append(phone.id)
    db.commit()
    status = locked.get(ready + "/status", headers=OPERATOR).json()
    assert {s["id"] for s in status["sensors"]} == set(map(str, phones[:2]))
    assert set(locked.get(ready + "/phones", headers=WORKER).json()) == set(map(str, phones[:2]))
    assert (
        locked.post(
            ready, headers=OPERATOR, json=payload(hiddenSensorId=str(phones[2]))
        ).status_code
        == 409
    )
    for sid in [phones[0], phones[-1]]:
        visit = db.scalar(select(SceneScan).where(SceneScan.sensor_id == sid))
        assert visit
        for automatic in [False, True]:
            response = locked.post(
                ready,
                params={"sceneGroup": str(visit.id)},
                headers=OPERATOR,
                json=payload(automatic=automatic),
            )
            if sid == phones[-1]:
                assert response.status_code == 409 and response.json()["code"] == "unplaced"
            else:
                assert response.status_code == 202
                locked.post(ready + "/jobs/" + response.json()["id"] + "/cancel", headers=OPERATOR)
    scan = db.scalar(select(SceneScan).where(SceneScan.sensor_id == phones[0]))
    assert scan
    previous = uuid4()
    db.add(
        SceneEvent(
            scene_id=place,
            time=now,
            kind="departed",
            element_refs=[],
            version=1,
            payload={"scan": {"id": str(scan.id), "sensorId": str(previous)}},
        )
    )
    rows = []
    requests = []
    for sid in [*phones[:2], previous]:
        value = s.DrawRequest.model_validate(payload(hiddenSensorId=str(phones[1])))
        requests.append(value.model_dump(mode="json", by_alias=True))
        row = draw.reserve(db, get_settings(), place, value)
        db.flush()
        row.lease = uuid4()
        row.status, row.stage = "collecting", "preparing"
        row.real_photo_offset_ms = 0
        start = s.DrawProgress(
            lease=row.lease,
            stage="drawing",
            estimate_usd=0.1,
            source_sensor_ids=[sid],
            photos=[s.DrawScanPhoto(source="scan", sensor_id=sid, revision=5)]
            if sid != phones[1]
            else None,
            skipped=[s.DrawSkipped(sensor_id=phones[0], reason="no_frame")],
        )
        draw.progress(db, get_settings(), row, start, db.get(Sensor, phones[1]))
        draw.finish(
            row,
            s.DrawFinish(
                lease=row.lease,
                picture=encoded(),
                real_photo=encoded(),
                seconds=1,
                cost_usd=0.1,
                model_version="test",
            ),
            storage,
        )
        rows.append(row.id)
    place_retention.delete_scan(db, scan, now)
    db.commit()
    history = locked.get(ready + "/jobs", headers=OPERATOR).json()
    for i in (0, 2):
        url = f"{ready}/jobs/{rows[i]}"
        assert all(job["id"] != str(rows[i]) for job in history)
        assert locked.get(url, headers=OPERATOR).status_code == 404
        assert locked.post(url + "/cancel", headers=OPERATOR).status_code == 404
        assert locked.post(ready, headers=OPERATOR, json=requests[i]).status_code == 404
    assert locked.post(ready + "/claim", headers=WORKER).json() is None
    place_retention.purge(db, now + timedelta(days=8), write=True, stores=[storage])
    db.commit()
    db.expire_all()
    assert db.get(DrawView, rows[0]) is None
    remaining = db.get(DrawView, rows[1])
    assert remaining and str(phones[0]) not in str(remaining.skipped)
    assert db.get(DrawView, rows[2]) is None
    assert {item.key for item in storage.list_objects(f"places/{place}/draw/").objects} == {
        f"places/{place}/draw/{rows[1]}/{kind}" for kind in ("picture", "real-photo")
    }


@pytest.mark.parametrize("status", ["queued", "collecting", "drawing"])
def test_expired_reservations(ready: str, locked: TestClient, db: Session, status: str) -> None:
    job = locked.post(ready, headers=OPERATOR, json=payload()).json()
    row = db.get(DrawView, UUID(job["id"]))
    assert row
    row.status = status
    row.stage = "preparing" if status == "collecting" else status
    row.lease = uuid4()
    row.deadline = utcnow() - timedelta(seconds=1)
    db.commit()
    spent = 0.5 if status == "drawing" else 0
    assert locked.get(ready + "/status", headers=OPERATOR).json()["remainingUsd"] == 1 - spent
    url = ready + "/jobs/" + job["id"]
    assert (
        locked.post(
            url + "/progress",
            headers=WORKER,
            json=dict(lease=str(row.lease), stage="drawing", estimateUsd=0.1),
        ).status_code
        == 409
    )
    assert locked.get(url, headers=OPERATOR).json()["costUsd"] == spent


def test_purge_includes_the_scans_previous_sensors() -> None:
    from app.services import full_delete

    db = MagicMock(spec=Session)
    scan = SceneScan(id=uuid4(), scene_id=uuid4(), sensor_id=uuid4())
    former = uuid4()
    moved = DrawView(id=uuid4(), scene_id=uuid4(), source_sensor_ids=[former])
    db.execute.return_value.tuples.return_value = [(uuid4(), str(former))]  # departures
    # Preview keys, related draws, library entries.
    db.scalars.side_effect = [[], [moved], []]
    keys = full_delete.scan_copies(db, scan, [], [])
    query = db.scalars.call_args_list[1].args[0]
    assert scan.sensor_id and sorted([scan.sensor_id, former]) in query.compile().params.values()
    assert keys == {draw.key(moved, "picture"), draw.key(moved, "real-photo")}
    db.delete.assert_called_once_with(moved)


@pytest.mark.parametrize(
    "data",
    [
        {"step": "private"},
        {"stepSeconds": {"private": 1}},
        {"stepSeconds": {"model": -1}},
        {"stepSeconds": {"model": 1e30}},
    ],
)
def test_bounded_diagnostics(data: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        s.DrawLease.model_validate(dict(lease=uuid4(), **data))


@pytest.mark.parametrize("state", ["queued", "collecting", "drawing"])
def test_preparation_backstop(ready: str, locked: TestClient, db: Session, state: str) -> None:
    body = payload()
    job = locked.post(ready, headers=OPERATOR, json=body).json()
    url = ready + "/jobs/" + job["id"]
    if state != "queued":
        lease = locked.post(ready + "/claim", headers=WORKER).json()["lease"]
        report = dict(lease=lease, step="choose_photos", stepSeconds={"read_scan": 4.2})
        assert locked.post(url + "/heartbeat", headers=WORKER, json=report).status_code == 200
        assert locked.post(ready, headers=OPERATOR, json=body).json()["id"] == job["id"]
    row = db.get(DrawView, UUID(job["id"]))
    assert row
    row.created_at = utcnow() - timedelta(seconds=121 if state == "queued" else 301)
    if state == "drawing":
        row.status = row.stage = "drawing"
    elif state == "collecting":
        row.stage = "preparing"
    db.commit()
    result = locked.get(url, headers=OPERATOR).json()
    if state == "drawing":
        assert result["status"] == "drawing" and result["costUsd"] is None
        return
    assert result["errorCode"] == ("unavailable" if state == "queued" else "timeout")
    assert result["failedStage"] == ("queued" if state == "queued" else "preparing")
    assert result["costUsd"] == 0
    if state == "collecting":
        assert result["step"] == "choose_photos" and result["stepSeconds"] == {"read_scan": 4.2}


def test_old_request_retry_and_warm_instant() -> None:
    from app.api.v1.draw import claim_draw

    db = MagicMock(spec=Session)
    now = utcnow()
    value = s.DrawRequest.model_validate(payload())
    row = DrawView(
        id=uuid4(),
        scene_id=uuid4(),
        camera=CAMERA,
        request=value.model_dump(mode="json", exclude={"automatic"}),
        stage="collecting",
        status="collecting",
        skipped=[],
        reserved_micros=500_000,
        created_at=now,
        started_at=now,
        deadline=now + timedelta(minutes=5),
    )
    db.scalar.return_value = row
    assert not draw.job(row).automatic
    assert draw.instant(row) == int(now.timestamp() * 1000) + 4000
    assert draw.reserve(db, Settings(), row.scene_id, value) is row
    claim = claim_draw(row.scene_id, db, s.DrawClaimRequest(warm=True))
    assert claim and row.started_at
    assert claim.job.instant == int(row.started_at.timestamp() * 1000) - 1000
    assert draw.reserve(db, Settings(), row.scene_id, value) is row
    with pytest.raises(ConflictError):
        draw.reserve(db, Settings(), row.scene_id, value.model_copy(update={"automatic": True}))


def test_auto_replaces_only_waiter_and_settles_authorized_job(
    ready: str, locked: TestClient
) -> None:
    def submit() -> str:
        result = locked.post(ready, headers=OPERATOR, json=payload(automatic=True))
        assert result.status_code == 202 and result.json()["automatic"]
        return ready + "/jobs/" + str(result.json()["id"])

    first = submit()
    claim = locked.post(ready + "/claim", headers=WORKER, json={"warm": True}).json()
    lease = {"lease": claim["lease"]}
    assert claim["job"]["instant"] <= int(utcnow().timestamp() * 1000)
    replaced = submit()
    newest = submit()
    old = locked.get(replaced, headers=OPERATOR).json()
    assert old["costUsd"] == 0 and old["errorCode"] == "cancelled"
    assert locked.post(ready + "/claim", headers=WORKER).json() is None
    for body in (
        dict(stage="preparing"),
        dict(stage="drawing", estimateUsd=0.04, sourceSensorIds=[str(uuid4())]),
    ):
        assert locked.post(first + "/progress", headers=WORKER, json=lease | body).is_success
    assert locked.post(first + "/cancel", headers=OPERATOR).json()["status"] == "drawing"
    assert locked.post(ready + "/claim", headers=WORKER).json() is None
    done = locked.post(
        first + "/finish",
        headers=WORKER,
        json=lease | dict(costUsd=0.04, picture=encoded(), seconds=5, modelVersion="test"),
    ).json()
    assert done["costUsd"] == 0.04
    assert (
        locked.post(ready + "/claim", headers=WORKER).json()["job"]["id"] == newest.split("/")[-1]
    )
    assert locked.post(newest + "/cancel", headers=OPERATOR).json()["costUsd"] == 0
    status = locked.get(ready + "/status", headers=OPERATOR).json()
    assert status["pictureUsd"]["atlas"] == 0.04 and status["remainingByModelUsd"]["atlas"] == 0.96


def test_picture_cost_fallback_and_average() -> None:
    db = MagicMock(spec=Session)
    settings = Settings(draw_request_cap_cents=70, draw_atlas_picture_cents=5)
    now = utcnow()
    assert draw.picture_usd(db, settings, now, "atlas") == 0.05
    db.scalar.return_value = None
    assert draw.picture_usd(db, settings, now, "worldverse") == 0.70
    db.scalar.return_value = 23_000
    assert draw.picture_usd(db, settings, now, "worldverse") == 0.023


def test_job_read_only_expires_overdue_work(
    ready: str, locked: TestClient, db: Session, engine: Engine
) -> None:
    from sqlalchemy import event

    job = locked.post(ready, headers=OPERATOR, json=payload()).json()
    url = ready + "/jobs/" + job["id"]
    row = db.get(DrawView, UUID(job["id"]))
    assert row
    statements: list[str] = []

    def record(conn: object, cursor: object, sql: str, *args: object) -> None:
        statements.append(sql)

    def read() -> tuple[dict[str, object], int]:
        statements.clear()
        result = locked.get(url, headers=OPERATOR)
        assert result.status_code == 200
        return result.json(), sum(sql.startswith("UPDATE draw_views") for sql in statements)

    event.listen(engine, "before_cursor_execute", record)
    try:
        current, writes = read()
        assert current["status"] == "queued" and writes == 0
        row.created_at = utcnow() - draw.QUEUE_LIMIT
        db.commit()
        overdue, writes = read()
        assert overdue["errorCode"] == "unavailable" and writes == 1
        settled, writes = read()
        assert settled == overdue and writes == 0
    finally:
        event.remove(engine, "before_cursor_execute", record)


def test_durable_deletion_before_and_after_id(ready: str, locked: TestClient, db: Session) -> None:
    body = payload(automatic=True)
    job = locked.post(ready, headers=OPERATOR, json=body).json()
    url = ready + "/jobs/" + job["id"]
    lease = locked.post(ready + "/claim", headers=WORKER).json()["lease"]

    def update(stage: str, **extra: object) -> object:
        result = locked.post(
            url + "/progress", json=dict(lease=lease, stage=stage) | extra, headers=WORKER
        )
        assert result.status_code == 200
        return result.json()

    update("preparing")
    update("drawing", estimateUsd=0.04, sourceSensorIds=[str(uuid4())], atlasFrames=3)
    cleanup = ready + "/cleanup"
    assert locked.get(cleanup, headers=OPERATOR).status_code == 403
    (pending,) = locked.get(cleanup, headers=WORKER).json()
    assert pending["jobId"] == job["id"] and pending["lease"] == lease
    assert pending["frames"] == 3 and pending["camera"] == CAMERA
    assert pending["operationId"] is None and pending["start"] <= utcnow().timestamp()
    update("operation", operationId="op_1", terminal=True)
    assert locked.post(ready, headers=OPERATOR, json=body).status_code == 202
    assert (
        locked.post(
            url + "/progress",
            json=dict(lease=lease, stage="operation", operationId="op_2", terminal=True),
            headers=WORKER,
        ).status_code
        == 409
    )
    row = db.get(DrawView, UUID(job["id"]))
    assert row
    row.deadline = utcnow() - timedelta(seconds=1)
    db.commit()
    expired = locked.get(url, headers=OPERATOR)
    assert expired.json()["status"] == "failed" and expired.json()["cleanupPending"]
    assert "op_1" not in expired.text
    update("cleanup", unconfirmedAssets=1, terminal=True)
    assert locked.get(cleanup, headers=WORKER).json()[0]["operationId"] == "op_1"
    assert locked.get(url, headers=OPERATOR).json()["unconfirmedAssets"] == 1
    update("cleanup", unconfirmedAssets=0, terminal=True)
    assert locked.get(cleanup, headers=WORKER).json() == []
    assert not locked.get(url, headers=OPERATOR).json()["cleanupPending"]


@pytest.mark.parametrize("stale", [False, True])
def test_atlas_one_running_across_places(
    ready: str, locked: TestClient, db: Session, stale: bool
) -> None:
    other = Scene(name="Second room")
    db.add(other)
    db.commit()

    def start(base: str) -> tuple[str, dict[str, object]]:
        job = locked.post(base, headers=OPERATOR, json=payload()).json()
        url = base + "/jobs/" + job["id"] + "/progress"
        lease = locked.post(base + "/claim", headers=WORKER).json()["lease"]
        assert (
            locked.post(url, json=dict(lease=lease, stage="preparing"), headers=WORKER).status_code
            == 200
        )
        return url, dict(
            lease=lease,
            stage="drawing",
            estimateUsd=0.04,
            sourceSensorIds=[str(uuid4())],
            atlasFrames=2,
        )

    first, a = start(ready)
    second, b = start(f"/api/v1/scenes/{other.id}/draw")
    assert locked.post(first, json=a, headers=WORKER).status_code == 200
    assert locked.post(second, json=b, headers=WORKER).status_code == 409
    # Expiry is a billing decision. A lost reply may still be running.
    row = db.get(DrawView, UUID(first.split("/")[-2]))
    assert row
    row.deadline = utcnow() - timedelta(seconds=1)
    db.commit()
    assert locked.post(second, json=b, headers=WORKER).status_code == 409
    operation = dict(lease=a["lease"], stage="operation", operationId="op", terminal=False)
    assert locked.post(first, json=operation, headers=WORKER).status_code == 200
    assert locked.post(second, json=b, headers=WORKER).status_code == 409
    if stale:
        # Its place never came back. Release the slot but keep its open deletion.
        db.refresh(row)
        row.deadline = utcnow() - timedelta(minutes=11)
        db.commit()
    else:
        done = operation | {"terminal": True}
        assert locked.post(first, json=done, headers=WORKER).status_code == 200
    db.refresh(row)
    assert "atlas_cleanup" in row.request
    assert locked.post(second, json=b, headers=WORKER).status_code == 200


def test_rate_limit_at_deadline_releases_reservation(
    ready: str, locked: TestClient, db: Session
) -> None:
    job = locked.post(ready, headers=OPERATOR, json=payload()).json()
    url = ready + "/jobs/" + job["id"]
    lease = locked.post(ready + "/claim", headers=WORKER).json()["lease"]
    steps: list[dict[str, object]] = [
        dict(stage="preparing"),
        dict(stage="drawing", estimateUsd=0.04, sourceSensorIds=[str(uuid4())], atlasFrames=3),
    ]
    for fields in steps:
        response = locked.post(url + "/progress", json=dict(lease=lease) | fields, headers=WORKER)
        assert response.status_code == 200
    row = db.get(DrawView, UUID(job["id"]))
    assert row
    row.deadline = utcnow() - timedelta(seconds=1)
    db.commit()
    # A lost response still counts. A definitive refusal can cross the expiry update.
    assert locked.get(url, headers=OPERATOR).json()["costUsd"] == 0.5
    failure = dict(lease=lease, billed=False, errorCode="timeout")
    assert (
        locked.post(
            url + "/fail", headers=WORKER, json=failure | {"lease": str(uuid4())}
        ).status_code
        == 409
    )
    assert locked.post(url + "/fail", headers=WORKER, json=failure).json()["costUsd"] == 0
    assert (
        locked.get(ready + "/status", headers=OPERATOR).json()["remainingByModelUsd"]["atlas"] == 1
    )


def test_only_worker_reads_draw_snapshot(ready: str, locked: TestClient) -> None:
    assert locked.get(ready + "/snapshot", headers=OPERATOR).status_code == 403
    response = locked.get(ready + "/snapshot", headers=WORKER)
    assert response.status_code == 200
    assert response.json() == {"elements": [], "scans": []}


@pytest.mark.parametrize("automatic", [False, True])
def test_record_at_authorization_and_settlement(automatic: bool, storage: S3Storage) -> None:
    db = MagicMock(spec=Session)
    now = utcnow()
    settings = Settings(draw_models=("atlas",), draw_request_cap_cents=50, draw_daily_cap_cents=100)
    request = s.DrawRequest.model_validate(payload(automatic=automatic))
    row = DrawView(
        id=uuid4(),
        scene_id=uuid4(),
        lease=uuid4(),
        request=request.model_dump(mode="json"),
        camera=CAMERA,
        status="collecting",
        stage="preparing",
        skipped=[],
        reserved_micros=500_000,
        created_at=now,
        deadline=now + timedelta(minutes=5),
    )
    a, b = str(uuid4()), str(uuid4())
    scan = dict(source="scan", sensorId=a, revision=27)
    photos = [scan, scan, dict(source="live", sensorId=b, offsetMs=-42)]
    start = s.DrawProgress.model_validate(
        dict(
            lease=row.lease,
            stage="drawing",
            estimateUsd=0.04,
            sourceSensorIds=[a, b],
            photos=photos,
            skipped=[dict(sensorId=a, reason="no_frame")],
            diagnostics=dict(step="authorize", stepSeconds={"capture": 2.5}),
        )
    )
    draw.progress(db, settings, row, start, None)
    wire = draw.job(row).model_dump(mode="json", by_alias=True)
    assert wire["context"] == dict(photos=photos, scan=2, live=1, slots=128)
    assert wire["stepSeconds"] == {"capture": 2.5}
    draw.finish(
        row,
        s.DrawFinish(
            lease=row.lease,
            picture=encoded(),
            seconds=1,
            cost_usd=0.04,
            model_version="test",
            diagnostics=s.DrawDiagnostics(
                step="finish", step_seconds={"capture": 2.5, "model": 1.25}
            ),
        ),
        storage,
    )
    job = draw.job(row)
    assert job.step_seconds == {"capture": 2.5, "model": 1.25}
    assert job.context and job.context.model_dump(mode="json", by_alias=True) == wire["context"]
    assert job.skipped[0].reason == "no_frame"
    db.scalar.return_value = row
    assert draw.reserve(db, settings, row.scene_id, request) is row
    db.scalars.return_value = [row]
    place_retention._drop_sensor(db, UUID(a))
    assert draw.job(row).context is None and not row.skipped
    assert row.source_sensor_ids == [UUID(b)]


def test_bounded_draw_photos() -> None:
    sid = str(uuid4())
    live = dict(source="live", sensorId=sid, offsetMs=0)
    scan = dict(source="scan", sensorId=sid, revision=1)
    valid = dict(stage="drawing", lease=uuid4(), estimateUsd=0.04, sourceSensorIds=[sid])
    for bad in [
        [],
        [live] * 129,
        [live | {"offsetMs": 1001}],
        [live | {"offsetMs": False}],
        [scan | {"revision": 0}],
        [scan | {"offsetMs": 1}],
        [live | {"name": "camera"}],
        [scan | {"sensorId": str(uuid4())}],
        [live | {"pose": CAMERA["pose"]}],
    ]:
        with pytest.raises(ValidationError):
            s.DrawProgress.model_validate(dict(**valid, photos=bad))
    with pytest.raises(ValidationError):
        s.DrawProgress.model_validate(dict(**valid, photos=[live], atlasFrames=2))
    with pytest.raises(ValidationError):
        s.DrawProgress.model_validate(dict(lease=uuid4(), stage="preparing", photos=[scan]))
    with pytest.raises(ValidationError):
        s.DrawFinish.model_validate(
            dict(
                lease=uuid4(),
                seconds=1,
                costUsd=0.04,
                modelVersion="test",
                picture="x",
                diagnostics=dict(step="finish", stepSeconds=dict(model=3601)),
            )
        )


@pytest.mark.parametrize(("group", "aligned"), [(True, False), (True, None), (False, False)])
def test_refuse_unknown_or_approximate_group_before_reservation(
    group: bool, aligned: bool | None
) -> None:
    db = MagicMock(spec=Session)
    db.execute.return_value.one.return_value = (None, aligned)
    db.scalar.return_value = None
    with pytest.raises(ConflictError, match="Not lined up"):
        draw.reserve(
            db,
            Settings(),
            uuid4(),
            s.DrawRequest.model_validate(payload(automatic=True)),
            uuid4() if group else None,
        )
    db.add.assert_not_called()
    # Reservation lock and frame check share one statement.
    sql = str(db.execute.call_args_list[0].args[0])
    assert "pg_advisory_xact_lock" in sql and "scene_scans" in sql


def test_draw_room_grant_only_marks_authorized_viewers(monkeypatch: pytest.MonkeyPatch) -> None:
    import secrets

    import jwt
    from starlette.requests import Request

    from app.api.v1 import scenes
    from app.schemas.scene import GrantRequest
    from app.services import live_wake
    from app.services.place_keys import PlaceGrant

    secret = secrets.token_hex(32)
    settings = Settings(
        draw_view="owner",
        livekit_url="ws://localhost",
        livekit_api_key="test",
        livekit_api_secret=secret,
    )
    db = MagicMock(spec=Session)
    founder = FOUNDER_ACCOUNT_ID
    place = Scene(id=uuid4(), owner_id=founder)
    db.get.return_value = place
    sensor = Sensor(id=uuid4(), scene_id=place.id)
    db.scalar.return_value = sensor
    monkeypatch.setattr(live_wake.WAKER, "nudge", MagicMock())
    owner = gate.Caller("customer", founder)
    key = PlaceGrant(uuid4(), founder, place.id, ("place:view",))

    def marked(caller: gate.Caller, grant: GrantRequest) -> bool:
        request = Request({"type": "http", "state": {"caller": caller}})
        token = scenes.room_grant(place.id, grant, db, settings, request).token
        claims = jwt.decode(token, secret, algorithms=["HS256"])
        assert claims["video"]["canUpdateOwnMetadata"] is False
        return bool(claims["attributes"].get("draw") == "1")

    viewer = GrantRequest(role="viewer")
    assert marked(owner, viewer)
    operator = gate.Caller("operator", founder)
    assert marked(operator, viewer)
    assert not marked(operator, GrantRequest(role="sensor", sensor_id=sensor.id))
    for caller in (
        gate.Caller("anonymous", None),
        gate.Caller("browser", founder),
        gate.Caller("place-key", founder, place_key=key),
        gate.Caller("customer", uuid4()),
        gate.Caller("service", founder, service="live"),
    ):
        assert not marked(caller, viewer)
    settings.draw_view = "off"
    assert not marked(owner, viewer)
    settings.draw_view = "owner"
    place.owner_id = uuid4()
    assert not marked(owner, viewer)


@pytest.mark.parametrize("replay", [True, False])
def test_deleted_source_hidden_on_replay_and_cancel(replay: bool) -> None:
    from app.api.v1 import draw as routes
    from app.services.errors import NotFoundError

    db = MagicMock(spec=Session)
    value = s.DrawRequest.model_validate(payload())
    source = uuid4()
    row = DrawView(
        id=uuid4(),
        scene_id=uuid4(),
        source_sensor_ids=[source],
        request=value.model_dump(mode="json"),
        camera=CAMERA,
        status="done",
        stage="done",
        created_at=utcnow(),
        deadline=utcnow(),
        reserved_micros=500_000,
        skipped=[],
    )
    db.scalar.return_value = row
    db.scalars.return_value = [source]
    with pytest.raises(NotFoundError):
        if replay:
            routes.request_draw(MagicMock(), row.scene_id, value, Settings(), db)
        else:
            routes.cancel_draw(row.scene_id, row.id, db)
    db.add.assert_not_called()


def test_unregistered_approximate_keyframe_blocks_draw_without_anchor(
    ready: str, locked: TestClient, db: Session
) -> None:
    from app.models.scene import Element

    place = UUID(ready.split("/")[-2])
    phone = Sensor(scene_id=place, kind="phone", name="Camera", simulated=False)
    db.add(phone)
    db.flush()
    scan = SceneScan(
        scene_id=place,
        sensor_id=phone.id,
        result="unregistered",
        placement="approximate",
        stopped_at=utcnow(),
    )
    db.add(scan)
    db.add(Element(scene_id=place, id=f"kf:{phone.id}:42", version=1, created_at=utcnow(), data={}))
    db.commit()
    for automatic in [False, True]:
        for params in [{}, {"sceneGroup": str(scan.id)}]:
            response = locked.post(
                ready, params=params, headers=OPERATOR, json=payload(automatic=automatic)
            )
            assert response.status_code == 409 and response.json()["code"] == "unplaced"
    assert db.scalar(select(DrawView)) is None
