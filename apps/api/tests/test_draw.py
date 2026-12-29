import base64
import io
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
from app.models.scene import Calibration, Sensor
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
    body = payload()
    assert (
        s.DrawRequest.model_validate(body).model_dump(by_alias=True, mode="json", exclude_none=True)
        == body
    )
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
    app.dependency_overrides[_db] = lambda: db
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
        settings.draw_models = ("atlas", "worldverse")
        for cap, models in ((0, []), (50, ["atlas"]), (67, ["atlas", "worldverse"]), (201, [])):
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
    start = s.DrawProgress(lease=row.lease, stage="drawing", estimate_usd=0.4)
    with pytest.raises(ConflictError):
        draw.progress(db, settings, row, start, None)
    draw.progress(db, settings, row, prepare, None)
    row.created_at = now - timedelta(days=1)
    with pytest.raises(ConflictError, match="expired"):
        draw.progress(db, settings, row, start, None)
    row.created_at = now
    with pytest.raises(ConflictError):
        draw.progress(db, settings, row, start.model_copy(update={"estimate_usd": 0.51}), None)
    draw.progress(db, settings, row, start, None)
    with pytest.raises(ConflictError):
        draw.progress(db, settings, row, start, None)
    finish = s.DrawFinish(
        lease=row.lease, picture=encoded(), seconds=1, cost_usd=0.0820001, model_version="v1"
    )
    draw.finish(row, finish, storage)
    assert draw.job(row).cost_usd == 0.082001
    assert storage.get_object(draw.key(row, "picture")) == base64.b64decode(finish.picture)
    with pytest.raises(ConflictError):
        draw.finish(row, finish, storage)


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
    start = lease | dict(stage="drawing", estimateUsd=0.25)
    assert locked.post(url + "/progress", headers=WORKER, json=start).status_code == 200
    assert locked.post(url + "/progress", headers=WORKER, json=start).status_code == 409
    finish = lease | dict(picture=encoded(), modelVersion="v1", seconds=2, costUsd=0.1)
    assert locked.post(url + "/finish", headers=WORKER, json=finish).status_code == 422
    finish["realPhoto"] = encoded("JPEG")
    result = locked.post(url + "/finish", headers=WORKER, json=finish).json()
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
    ids = [UUID(ready.split("/")[-2]), other.id] * 2
    barrier = Barrier(4)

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

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(submit, ids)) == 2
    assert draw.remaining(db, settings, utcnow()) == 0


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
        assert result["costUsd"] == (0 if billed is False else 0.5)
        assert locked.post(url + "/fail", headers=WORKER, json=fail).status_code == 409
    assert locked.post(ready, headers=OPERATOR, json=payload()).status_code == 409


def test_hidden_phone_uses_tracked_pose_and_exact_lens_version() -> None:
    db = MagicMock(spec=Session)
    db.scalar.return_value = Calibration(data=CAL, version=3)
    camera = Sensor(id=uuid4(), kind="phone")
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
                    json=lease | {"stage": "drawing", "estimateUsd": 0.1},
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
    assert claim.job.instant == int(row.started_at.timestamp() * 1000) + 4000
    lease = s.DrawLease(lease=claim.lease)
    with pytest.raises(ConflictError):
        draw_heartbeat(row.scene_id, row.id, s.DrawLease(lease=uuid4()), db)
    draw_heartbeat(row.scene_id, row.id, lease, db)
    result = cancel_draw(row.scene_id, row.id, db)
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
    start = dict(stage="drawing", estimateUsd=0.1)
    url, lease = jobs[0]
    assert locked.post(url + "/progress", headers=WORKER, json=lease | start).status_code == 200
    assert draw.remaining(db, get_settings(), now) == 0
    now = midnight
    assert draw.remaining(db, get_settings(), now) == draw.USD
    finish = lease | dict(picture=encoded(), modelVersion="v1", seconds=2, costUsd=0.1)
    assert locked.post(url + "/finish", headers=WORKER, json=finish).status_code == 200
    url, lease = jobs[1]
    assert locked.post(url + "/progress", headers=WORKER, json=lease | start).status_code == 409
    assert draw.remaining(db, get_settings(), now) == draw.USD


@pytest.mark.parametrize("code", ["timeout", "provider_error"])
def test_worldverse_uncertain_cost_keeps_reservation(code: s.DrawCode) -> None:
    row = DrawView(request={"model": "worldverse"}, reserved_micros=900_000)
    draw.fail(row, s.DrawFail(lease=uuid4(), error_code=code, billed=True, cost_usd=0.1))
    assert row.cost_micros == 900_000
