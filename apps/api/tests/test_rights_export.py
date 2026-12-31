import hashlib
import io
import json
import subprocess
import sys
import tracemalloc
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4
from zipfile import ZipFile

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Capture, CaptureKind
from app.models.account import AuditEvent, Person
from app.models.base import utcnow
from app.models.privacy import DataExport
from app.models.scene import Revision, Scene, SceneEvent, ScenePreview, SceneScan, Sensor
from app.storage import S3Storage, get_storage
from tests.test_organizations import V, login
from tests.test_privacy import P, home
from tests.test_privacy import rights as rights
from tests.test_privacy import settings as settings
from tests.test_rights_records import submission


def test_export(rights: TestClient, db: Session, storage: S3Storage, settings: Settings) -> None:
    api = rights
    api.app.dependency_overrides[get_storage] = lambda: storage  # type: ignore[attr-defined]
    h = login(api, "visitor")
    other = login(api, "other")
    org = home(api, h)
    away = home(api, other)
    at = utcnow()
    old = Scene(owner_id=org, name="Source")
    place = Scene(owner_id=org, name="Destination")
    gone = Scene(owner_id=org, name="Hidden", deleted_at=at)
    foreign = Scene(owner_id=away, name="Other")
    db.add_all([old, place, gone, foreign])
    db.flush()
    sensors = [
        Sensor(scene_id=s.id, name="phone", kind="phone", simulated=False)
        for s in (old, place, old)
    ]
    db.add_all(sensors)
    db.flush()
    active = SceneScan(scene_id=old.id, sensor_id=sensors[2].id)
    hidden = SceneScan(scene_id=place.id, sensor_id=sensors[1].id, deleted_at=at)
    sensorless = SceneScan(scene_id=place.id, deleted_at=at)
    db.add_all([active, hidden, sensorless])
    db.flush()
    db.add(
        SceneEvent(
            time=at,
            scene_id=old.id,
            kind="departed",
            payload={"scan": {"id": str(hidden.id), "sensorId": str(sensors[0].id)}},
            version=4,
            element_refs=[],
        )
    )
    for i, device in enumerate(sensors, 1):
        db.add(
            Revision(
                scene_id=device.scene_id,
                version=i,
                op="put",
                element_id=f"kf:{device.id}:0",
                effective_at=at,
            )
        )
        db.add(
            ScenePreview(
                scene_id=device.scene_id, version=i, content=b"photo" if i == 3 else b"hidden"
            )
        )
    upload = Capture(owner_id=org, slug=f"hex-{hidden.id}", name="Hidden", kind=CaptureKind.VIDEO)
    db.add(upload)
    db.flush()
    for key in [
        f"captures/{upload.id}/source/file",
        f"captures/bundles/{hidden.id}/live/segment",
        f"places/{gone.id}/model",
        f"places/{foreign.id}/model",
        f"scenes/{old.id}/mcp/frames/1.jpg",
    ]:
        storage.put_object(key, b"hidden", "application/octet-stream")
    storage.put_object(
        f"captures/bundles/{active.id}/live/segment", b"raw", "application/octet-stream"
    )
    request = submission(db, storage)
    request.owner_id = org
    request.requested_by = db.scalars(
        select(Person.id).where(Person.email == "visitor@example.com")
    ).one()
    db.commit()
    assert api.post(
        P, headers=h, json={"type": "recording", "version": "1", "enabled": True}
    ).is_success
    assert api.post(P, headers=h, json={"type": "export"}).status_code == 204
    assert api.get(P, headers=h).json()["export"] == {"state": "Preparing", "parts": []}
    from app.services import data_export

    assert data_export.work(db, settings, [storage], part_size=1024)
    info = api.get(P, headers=h).json()["export"]
    assert info["state"] == "Ready" and len(info["parts"]) > 1
    assert api.get(P + "/export/" + str(uuid4()), headers=h).status_code == 404
    assert "export" not in api.get(P, headers=other).json()
    files: dict[str, bytearray] = {}
    for part in info["parts"]:
        route = P + "/export/" + part
        assert api.get(route, headers=other).status_code == 404
        assert not api.get(route).is_success
        response = api.get(route, headers=h)
        assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
        assert response.headers["content-disposition"].startswith("attachment")
        with ZipFile(io.BytesIO(response.content)) as z:
            manifest = json.loads(z.read("manifest.json"))
            assert manifest["omitted"]["places"] == 1 and manifest["omitted"]["scans"] == 2
            assert manifest["omitted"]["restoreUntil"]
            for f in manifest["files"]:
                data = z.read(f["path"])
                assert hashlib.sha256(data).hexdigest() == f["sha256"]
                assert f["offset"] == len(files.setdefault(f["source"], bytearray()))
                files[f["source"]].extend(data)
    assert {"profile.json", "consents.json", "activity.json"} <= files.keys()
    assert json.loads(files["profile.json"])["email"] == "visitor@example.com"
    assert json.loads(files["consents.json"])[0]["document"] == "Recording"
    assert (
        b"photo" in files.values()
        and b"raw" in files.values()
        and b"visitor recording" in files.values()
    )
    assert str(foreign.id) not in str(files) and str(gone.id) not in str(files)
    assert str(sensors[2].id) in str(
        json.loads(files[f"places/{old.id}/scans/{active.id}.json"])["sensors"]
    )
    assert str(sensorless.id) not in str(files)
    assert b"hidden" not in b"".join(files.values())
    assert str(sensors[0].id).encode() not in b"".join(files.values())
    job = db.scalars(select(DataExport)).one()
    assert job.expires_at and timedelta(days=6) < job.expires_at - utcnow() <= timedelta(days=7)
    job.expires_at = utcnow()
    db.commit()
    assert api.get(P + "/export/" + info["parts"][0], headers=h).status_code == 404
    assert "export" not in api.get(P, headers=h).json()
    assert data_export.work(db, settings, [storage])
    assert not storage.list_objects("exports/").objects
    assert not db.scalar(select(DataExport))
    assert {"export.requested", "export.ready", "export.downloaded", "export.expired"} <= set(
        db.scalars(select(AuditEvent.action).where(AuditEvent.account_id == org))
    )


def test_large_file(tmp_path: Path) -> None:
    from app.services.data_export import Parts
    from app.storage import NullStorage
    from app.storage.base import ObjectBody

    class Source(NullStorage):
        def open_object(self, key: str) -> ObjectBody:
            return (tmp_path / key).open("rb")

    def peak(n: int) -> int:
        parts = []

        def save(key: UUID, path: Path) -> None:
            with ZipFile(path) as z:
                parts.append(len(z.namelist()))
                assert z.testzip() is None

        with (tmp_path / "recording.mov").open("wb") as fake:
            fake.truncate(n * 262144)
        tracemalloc.start()
        try:
            with Parts(4 * 1024**2, {}, save) as writer:
                writer.object(Source(), "recording.mov")
            assert len(parts) == n // 16
            return tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()

    small = peak(32)
    large = peak(512)
    assert large < small + 2 * 1024**2 and large < 8 * 1024**2


def test_killed_export(
    rights: TestClient, db: Session, storage: S3Storage, settings: Settings
) -> None:
    from app.services import data_export

    h = login(rights, "reader")
    assert rights.post(P, headers=h, json={"type": "export"}).is_success
    job = db.scalars(select(DataExport)).one()
    # An abrupt process exit releases the transaction. Simulate the part it left in R2.
    prefix = f"exports/{job.person_id}/{job.id}/"
    storage.put_object(prefix + "partial", b"partial", "application/zip")
    storage.create_multipart(prefix + "unfinished", "application/zip")
    killed = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import os
from sqlalchemy import create_engine,select
from sqlalchemy.orm import Session
from app.models.privacy import DataExport
from app.services import data_export
from app.config import Settings
from app.storage.null import NullStorage
from app.storage.base import ObjectPage
class Sink(NullStorage):
    def abort_under(self,prefix):
        return True
    def list_objects(self,*args,**kwargs):
        return ObjectPage(())
    def upload_file(self,*args,**kwargs):
        os._exit(71)
with Session(create_engine(os.environ["TEST_DATABASE_URL"])) as db:
    data_export.work(db,Settings(_env_file=None,organizations=True,data_export=True),[Sink()])
""",
        ],
        check=False,
    )
    assert killed.returncode == 71
    db.expire_all()
    assert job.state == "Preparing" and not job.parts
    assert job.lease_until and job.lease_until > utcnow()
    assert not data_export.work(db, settings, [storage])
    job.lease_until = utcnow() - timedelta(seconds=1)
    db.commit()
    assert data_export.work(db, settings, [storage])
    assert not storage._client.list_multipart_uploads(Bucket=storage.bucket).get("Uploads")
    assert not storage.head_object(prefix + "partial")
    assert len(storage.list_objects(prefix).objects) == 1
    assert rights.get(P, headers=h).json()["export"]["state"] == "Ready"


def test_export_rechecks_authority(
    rights: TestClient, db: Session, storage: S3Storage, settings: Settings
) -> None:
    from app.models.account import Account, Membership
    from app.services import data_export

    api = rights
    h = login(api, "export")
    org = home(api, h)
    assert api.post(P, headers=h, json={"type": "export"}).is_success
    settings.data_export = False
    assert not data_export.work(db, settings, [storage])
    settings.data_export = True
    account = db.get_one(Account, org)
    account.kind = "team"
    db.commit()
    assert data_export.work(db, settings, [storage])
    assert db.scalars(select(DataExport)).one().state == "Failed"
    assert not storage.list_objects("exports/").objects
    account.kind = "personal"
    db.commit()
    assert api.post(P, headers=h, json={"type": "export"}).is_success
    assert data_export.work(db, settings, [storage])
    job = db.scalars(select(DataExport)).one()
    member = db.get_one(Membership, (org, job.person_id))
    member.role = "viewer"
    db.commit()
    assert api.get(P + "/export/" + str(job.parts[0]), headers=h).status_code == 404


def test_routes(rights: TestClient, settings: Settings, db: Session) -> None:
    from app.api import gate
    from app.services import retention_schedule
    from tests.test_scan_lockdown import routes

    operations = {(m, p) for m, p, _ in routes(rights)}
    assert len(operations) == 506
    phone_import = ("POST", V + "/guest-scans/import")
    assert phone_import in operations and gate.ROLE_TABLE[phone_import] == "editor"
    expected = {(m, p) for m, p in operations if p.startswith(P)}
    assert expected == set(gate.PRIVACY_ROUTES) | {
        ("POST", P + "/records"),
        ("GET", P + "/capabilities"),
    }
    assert set(gate.PRIVACY_ROUTES.values()) == {"viewer"}
    assert retention_schedule.start_privacy(settings, lambda: db) is None


def test_export_scope(
    rights: TestClient, db: Session, storage: S3Storage, settings: Settings
) -> None:
    from app.models import ScanRequest
    from app.services import data_export

    h = login(rights, "model")
    org = home(rights, h)
    person = db.scalars(select(Person).where(Person.email == "model@example.com")).one()
    foreign = home(rights, login(rights, "foreign"))
    other = db.scalars(select(Person).where(Person.email == "foreign@example.com")).one()
    place = Scene(owner_id=org, name="Studio")
    model = Scene(owner_id=org, name="Garden")
    db.add_all([place, model])
    db.flush()
    key = f"places/{model.id}/previews/1"
    storage.put_object(key, b"model", "model/gltf-binary")
    db.add(
        Revision(
            scene_id=model.id, version=1, op="put", element_id="agent:wall", effective_at=utcnow()
        )
    )
    db.add(ScenePreview(scene_id=model.id, version=1, content=b"", object_key=key))
    db.add(Capture(owner_id=foreign, slug=uuid4().hex, name="Excluded", kind=CaptureKind.VIDEO))
    for owner, actor in [(org, other.id), (foreign, person.id)]:
        db.add(
            ScanRequest(
                owner_id=owner, requested_by=actor, email="model@example.com", name="Excluded"
            )
        )
    db.commit()
    assert rights.post(P, headers=h, json={"type": "export"}).is_success
    assert rights.post(P, headers=h, json={"type": "export"}).is_success
    assert data_export.work(db, settings, [storage])
    job = db.scalars(select(DataExport)).one()
    with ZipFile(
        io.BytesIO(storage.get_object(data_export.prefix(job) + str(job.parts[0]) + ".zip"))
    ) as z:
        assert z.read(f"places/{model.id}/evidence/1.glb") == b"model"
        assert b"Excluded" not in b"".join(z.read(n) for n in z.namelist())
    original = job.parts
    assert rights.post(P, headers=h, json={"type": "export"}).is_success
    db.refresh(job)
    assert job.parts == original
    job.state = "Failed"
    db.commit()
    assert rights.get(P + "/export/" + str(original[0]), headers=h).status_code == 404
    assert rights.post(P, headers=h, json={"type": "export"}).is_success
    job.account_id = foreign
    db.commit()
    assert data_export.work(db, settings, [storage])
    assert job.state == "Failed" and not storage.list_objects("exports/").objects


def test_archive_paths() -> None:
    import pytest

    from app.services.data_export import Parts

    with pytest.raises(ValueError):
        Parts(0, {}, lambda *args: None)
    with Parts(1024, {}, lambda *args: None) as writer:
        for name in ["/etc/file", "a/../file", "a\\b", "a:b", "a\x00b", "a//b"]:
            with pytest.raises(ValueError):
                writer.write(name, [b"bad"])
        for i in range(1025):
            writer.write(str(i), [])
        assert len(writer.parts) == 1


def test_export_requester_binding(rights: TestClient, db: Session) -> None:
    import pytest

    from app.services import data_export
    from app.services.errors import NotFoundError

    h = login(rights, "new")
    org = home(rights, h)
    actor = db.scalars(select(Person).where(Person.email == "new@example.com")).one()
    login(rights, "previous")
    previous = db.scalars(select(Person).where(Person.email == "previous@example.com")).one()
    part = uuid4()
    # Changing the organization's principal must never transfer the previous person's download.
    db.add(
        DataExport(
            account_id=org,
            person_id=previous.id,
            parts=[part],
            state="Ready",
            expires_at=utcnow() + timedelta(days=1),
        )
    )
    db.commit()
    with pytest.raises(NotFoundError):
        data_export.download(db, actor.id, part)


def test_hidden_sources(
    rights: TestClient, db: Session, storage: S3Storage, settings: Settings
) -> None:
    from app.services import browser_scan, data_export

    h = login(rights, "sources")
    org = home(rights, h)
    place = Scene(owner_id=org, name="Studio")
    db.add(place)
    db.flush()
    camera = Sensor(scene_id=place.id, name="browser", kind="browser", simulated=False)
    db.add(camera)
    db.flush()
    hidden_id = uuid4()
    raw = Capture(
        owner_id=org, slug=f"hex-{hidden_id}", name="Shared input", kind=CaptureKind.VIDEO
    )
    browser = Capture(
        owner_id=org,
        slug=uuid4().hex,
        name="Source",
        kind=CaptureKind.VIDEO,
        metadata_={
            "origin": browser_scan.ORIGIN,
            "sceneId": str(place.id),
            "sensorId": str(camera.id),
        },
    )
    gone = Scene(owner_id=org, name="Gone", deleted_at=utcnow())
    db.add(gone)
    db.flush()
    linked = Capture(owner_id=org, slug=uuid4().hex, name="Linked", kind=CaptureKind.VIDEO)
    old = Capture(
        owner_id=org,
        slug=uuid4().hex,
        name="Orphan",
        kind=CaptureKind.VIDEO,
        metadata_={"origin": browser_scan.ORIGIN, "sceneId": str(gone.id)},
    )
    db.add_all([raw, browser, linked, old])
    db.flush()
    db.add_all(
        [
            SceneScan(scene_id=place.id, capture_id=raw.id),
            SceneScan(
                id=hidden_id,
                scene_id=place.id,
                sensor_id=camera.id,
                capture_id=linked.id,
                deleted_at=utcnow(),
            ),
        ]
    )
    db.commit()
    for capture in (raw, browser, linked, old):
        storage.put_object(f"captures/{capture.id}/source/raw", b"sensitive", "video/mp4")
    assert rights.post(P, headers=h, json={"type": "export"}).is_success
    assert data_export.work(db, settings, [storage])
    job = db.scalars(select(DataExport)).one()
    assert job.state == "Ready"
    with ZipFile(
        io.BytesIO(storage.get_object(data_export.prefix(job) + str(job.parts[0]) + ".zip"))
    ) as z:
        for capture in (raw, browser, linked, old):
            assert all(str(capture.id) not in name for name in z.namelist())


def test_inconsistent_preview(
    rights: TestClient, db: Session, storage: S3Storage, settings: Settings
) -> None:
    from app.services import data_export

    h = login(rights, "source")
    place = Scene(name="Mine", owner_id=home(rights, h))
    db.add(place)
    db.flush()
    key = f"places/{uuid4()}/previews/1"
    storage.put_object(key, b"other person", "image/jpeg")
    db.add(
        Revision(
            scene_id=place.id, version=1, op="put", element_id="agent:wall", effective_at=utcnow()
        )
    )
    db.add(ScenePreview(scene_id=place.id, version=1, content=b"", object_key=key))
    db.commit()
    assert rights.post(P, headers=h, json={"type": "export"}).is_success
    assert data_export.work(db, settings, [storage], part_size=128)
    job = db.scalars(select(DataExport)).one()
    assert job.state == "Failed" and not job.parts and not storage.list_objects("exports/").objects


def test_build_outputs(
    rights: TestClient, db: Session, settings: Settings, storage: S3Storage
) -> None:
    from app.models import Job
    from app.services import data_export
    from app.worker.outputs import artifact_key, log_key

    h = login(rights, "built")
    capture = Capture(
        owner_id=home(rights, h), name="Build", slug=uuid4().hex, kind=CaptureKind.VIDEO
    )
    db.add(capture)
    db.flush()
    run = Job(capture_id=capture.id, recipe="example", recipe_version="1")
    db.add(run)
    db.commit()
    key = artifact_key(run.id, "publish", "model.glb")
    storage.put_object(key, b"finished model", "model/gltf-binary")
    for file in [log_key(run.id, "publish"), artifact_key(run.id, "build", "transfer/in/data")]:
        storage.put_object(file, b"internal", "text/plain")
    assert rights.post(P, headers=h, json={"type": "export"}).is_success
    assert data_export.work(db, settings, [storage])
    job = db.scalars(select(DataExport)).one()
    with ZipFile(
        io.BytesIO(storage.get_object(data_export.prefix(job) + str(job.parts[0]) + ".zip"))
    ) as z:
        assert z.read(key) == b"finished model"
        assert b"internal" not in b"".join(z.read(name) for name in z.namelist())


def test_changed_home_cleanup(
    rights: TestClient, db: Session, settings: Settings, storage: S3Storage
) -> None:
    import pytest

    from app.models.account import Account
    from app.services import data_export
    from app.services.errors import NotFoundError

    h = login(rights, "former")
    org = home(rights, h)
    assert rights.post(P, headers=h, json={"type": "export"}).is_success
    assert data_export.work(db, settings, [storage])
    job = db.scalars(select(DataExport)).one()
    requester, part = job.person_id, job.parts[0]
    # A founder link can replace an otherwise empty personal organization.
    db.delete(db.get_one(Account, org))
    db.commit()
    db.expire_all()
    assert data_export.status(db, requester) is None
    with pytest.raises(NotFoundError):
        data_export.download(db, requester, part)
    queued = db.scalars(select(DataExport)).one()
    queued.expires_at = utcnow()
    db.commit()
    assert data_export.work(db, settings, [storage])
    assert not storage.list_objects("exports/").objects


def test_single_worker(
    rights: TestClient, db: Session, settings: Settings, storage: S3Storage
) -> None:
    from sqlalchemy import text

    from app.services import data_export

    h = login(rights, "working")
    assert rights.post(P, headers=h, json={"type": "export"}).is_success
    with Session(db.get_bind()) as competitor:
        db.scalars(select(DataExport).with_for_update()).one()
        competitor.execute(text("SET LOCAL lock_timeout='1s'"))
        assert not data_export.work(competitor, settings, [storage])
        assert not storage.list_objects("exports/").objects
    db.rollback()
    assert data_export.work(db, settings, [storage])
