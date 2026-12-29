"""Members uploaded while recording: held in the diff, put back beside the archive."""

from __future__ import annotations

import asyncio
import hashlib
import io
import secrets
import tarfile
import uuid
from collections.abc import Coroutine, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, Mock

import pytest
import requests
from fastapi import BackgroundTasks
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import _db
from app.config import get_settings
from app.main import create_app
from app.models import Capture, Job
from app.services import bundle_segments
from app.storage import S3Storage, get_storage
from app.worker.config import WorkerConfig
from app.worker.runner import JobSupervisor
from tests.test_places import HERE, ROOT, observation

DEPTH = [f"depth_{i:08d}.f16" for i in range(8)]
DATA = {name: bytes([i]) * (700 + i) for i, name in enumerate(DEPTH)}


@pytest.fixture
def api(db: Session, storage: S3Storage, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    from tests.test_phone_app_access import settings

    config = get_settings()
    monkeypatch.setattr(config, "livekit_url", "ws://localhost")
    monkeypatch.setattr(config, "livekit_api_secret", secrets.token_hex(32))
    monkeypatch.setattr(config, "livekit_api_key", secrets.token_hex(8))
    for field in ("api_write_token", "api_phone_key_hash"):
        monkeypatch.setattr(config, field, getattr(settings(), field))
    app = create_app()
    app.dependency_overrides[_db] = lambda: db
    app.dependency_overrides[get_storage] = lambda: storage
    with TestClient(app) as client:
        yield client


def phone() -> dict[str, str]:
    from tests.test_phone_app_access import PHONE

    return {**PHONE, "X-Hex-Phone-Instance": str(uuid.uuid4())}


def scan(api: TestClient, headers: dict[str, str]) -> str:
    scan_id = str(uuid.uuid4())
    body = {"name": "Room", "scanId": scan_id, "location": HERE, "keyframes": [observation()]}
    assert api.post(ROOT + "/phone", json=body, headers=headers).status_code == 201
    return scan_id


def ustar(names: list[str]) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        for name in names:
            entry = tarfile.TarInfo(name)
            entry.size = len(DATA[name])
            archive.addfile(entry, io.BytesIO(DATA[name]))
    data = out.getvalue()
    # Python pads to a 10 KiB record; the phone writes only the two end blocks.
    return data[: bundle_segments.ustar_size_of([len(DATA[n]) for n in names])]


def upload(
    api: TestClient, headers: dict[str, str], scan_id: str, names: list[str], *, finish: bool = True
) -> dict[str, Any]:
    body = ustar(names)
    segment = str(uuid.uuid4())
    url = f"/api/v1/captures/bundles/{scan_id}/segments/{segment}"
    members = [{"path": n, "bytes": len(DATA[n])} for n in names]
    reply = api.put(url, json={"members": members, "bytes": len(body)}, headers=headers)
    assert reply.status_code == 200, reply.text
    assert reply.json()["segment"]["videoPieces"] is True
    part = reply.json()["upload"]["parts"][0]
    put = requests.put(part["url"], data=body, timeout=30)
    assert put.status_code == 200
    if not finish:
        started: dict[str, Any] = reply.json()
        return started
    done = api.post(
        url + "/complete",
        json={"parts": [{"partNumber": 1, "etag": put.headers["ETag"]}]},
        headers=headers,
    )
    assert done.status_code == 200, done.text
    finished: dict[str, Any] = done.json()
    assert finished["status"] == "complete"
    return finished


def diff(api: TestClient, headers: dict[str, str], scan_id: str) -> list[str]:
    files: list[dict[str, Any]] = [
        {"path": n, "bytes": len(DATA[n]), "sha256": hashlib.sha256(DATA[n]).hexdigest()}
        for n in DEPTH
    ]
    files.append({"path": "rgb.mov", "bytes": 9})
    reply = api.post(
        f"/api/v1/captures/bundles/{scan_id}/diff",
        json={"scanId": scan_id, "files": files},
        headers=headers,
    )
    assert reply.status_code == 200
    return sorted(m["path"] for m in reply.json()["have"])


def test_half_the_depth_arrived_live_so_only_the_rest_uploads(
    api: TestClient, db: Session, storage: S3Storage, tmp_path: Path
) -> None:
    mine = phone()
    scan_id = scan(api, mine)
    assert diff(api, mine, scan_id) == []
    upload(api, mine, scan_id, DEPTH[:2])
    upload(api, mine, scan_id, DEPTH[2:4])
    # Registered but never completed: not held, so it travels in the archive.
    upload(api, mine, scan_id, DEPTH[4:5], finish=False)
    assert diff(api, mine, scan_id) == DEPTH[:4]
    # Another installation, and another scan id in the body, hold nothing.
    assert diff(api, phone(), scan_id) == []
    other = api.post(
        f"/api/v1/captures/bundles/{scan_id}/diff",
        json={"scanId": str(uuid.uuid4()), "files": [{"path": DEPTH[0], "bytes": 700}]},
        headers=mine,
    )
    assert other.json()["have"] == []

    # After Stop the same bundle id becomes the capture. The worker fetches the
    # segments beside the archive, where the normalizer reads them back.
    capture = api.put(
        f"/api/v1/captures/bundles/{scan_id}", json={"name": "Room", "kind": "video"}, headers=mine
    ).json()
    row = db.get(Capture, uuid.UUID(capture["id"]))
    assert row is not None
    held = bundle_segments.members_for(db, row)
    assert len(held) == 2
    supervisor = JobSupervisor(Mock(), storage, WorkerConfig(workdir_root=tmp_path))
    supervisor._seed(db, Job(id=uuid.uuid4(), capture_id=row.id), ("upload",), tmp_path / "run")
    live = sorted((tmp_path / "run").rglob("*.hexseg"))
    assert [p.parent.name for p in live] == [bundle_segments.LIVE_DIR] * 2
    restored: dict[str, bytes] = {}
    for path in live:
        with tarfile.open(path) as archive:
            for member in archive:
                source = archive.extractfile(member)
                assert source is not None
                restored[member.name] = source.read()
    assert restored == {n: DATA[n] for n in DEPTH[:4]}


def test_segments_need_the_installations_own_live_scan(api: TestClient) -> None:
    mine = phone()
    scan_id = scan(api, mine)
    members = [{"path": DEPTH[0], "bytes": 700}]
    size = bundle_segments.ustar_size_of([700])
    unknown = f"/api/v1/captures/bundles/{uuid.uuid4()}/segments/{uuid.uuid4()}"
    assert (
        api.put(unknown, json={"members": members, "bytes": size}, headers=mine).status_code == 404
    )
    url = f"/api/v1/captures/bundles/{scan_id}/segments/{uuid.uuid4()}"
    body = {"members": members, "bytes": size}
    assert api.put(url, json=body, headers=phone()).status_code == 404
    bad = {"members": members, "bytes": size + 512}
    assert api.put(url, json=bad, headers=mine).status_code == 422
    twice = {"members": members * 2, "bytes": bundle_segments.ustar_size_of([700, 700])}
    assert api.put(url, json=twice, headers=mine).status_code == 422
    unsafe = {"members": [{"path": "../x", "bytes": 1}], "bytes": 1536}
    assert api.put(url, json=unsafe, headers=mine).status_code == 422
    # A lost reply is recovered with the same id, never a second upload.
    first = api.put(url, json=body, headers=mine).json()
    again = api.put(url, json=body, headers=mine).json()
    assert first["segment"]["id"] == again["segment"]["id"]
    assert first["upload"]["uploadId"] == again["upload"]["uploadId"]
    changed = {"members": [{"path": DEPTH[1], "bytes": 700}], "bytes": size}
    assert api.put(url, json=changed, headers=mine).status_code == 409


def test_a_short_segment_is_never_vouched_for(api: TestClient) -> None:
    mine = phone()
    scan_id = scan(api, mine)
    url = f"/api/v1/captures/bundles/{scan_id}/segments/{uuid.uuid4()}"
    members = [{"path": DEPTH[0], "bytes": 700}]
    size = bundle_segments.ustar_size_of([700])
    part = api.put(url, json={"members": members, "bytes": size}, headers=mine).json()
    put = requests.put(part["upload"]["parts"][0]["url"], data=b"short", timeout=30)
    done = api.post(
        url + "/complete",
        json={"parts": [{"partNumber": 1, "etag": put.headers["ETag"]}]},
        headers=mine,
    )
    assert done.status_code == 422
    assert diff(api, mine, scan_id) == []


def test_completion_rechecks_the_scan_even_for_a_matching_segment() -> None:
    from app.models import BundleSegment, UploadStatus
    from app.schemas.capture import CaptureFileComplete
    from app.services.errors import NotFoundError

    db = Mock(spec=Session)
    segment = BundleSegment(
        id=uuid.uuid4(),
        bundle_id=uuid.uuid4(),
        device_hash="mine",
        status=UploadStatus.IN_PROGRESS,
        upload_id="open",
    )
    db.get.side_effect = lambda model, *_args, **_kw: segment if model is BundleSegment else None
    storage = Mock()
    payload = CaptureFileComplete.model_validate({"parts": [{"partNumber": 1, "etag": "etag"}]})
    with pytest.raises(NotFoundError):
        bundle_segments.finish(
            db,
            storage,
            segment.bundle_id,
            segment.id,
            payload,
            "mine",
            background=BackgroundTasks(),
        )
    storage.complete_multipart.assert_not_called()


def test_segment_routes_reject_a_foreign_archive_even_on_an_owned_scan(
    api: TestClient, db: Session
) -> None:
    from app.models import CaptureDevice

    mine = phone()
    scan_id = scan(api, mine)
    base = f"/api/v1/captures/bundles/{scan_id}"
    first = upload(api, mine, scan_id, DEPTH[:1])
    capture = api.put(base, json={"name": "Room", "kind": "video"}, headers=mine).json()
    binding = db.get(CaptureDevice, uuid.UUID(capture["id"]))
    assert binding is not None
    binding.device_hash = "a" * 64
    db.commit()
    url = base + "/segments/" + first["id"]
    assert (
        api.put(
            url, json={"members": first["members"], "bytes": first["bytes"]}, headers=mine
        ).status_code
        == 404
    )
    done = {"parts": [{"partNumber": 1, "etag": "etag"}]}
    assert api.post(url + "/complete", json=done, headers=mine).status_code == 404
    assert diff(api, mine, scan_id) == []


def test_have_requires_matching_object_bytes_and_archived_names() -> None:
    from app.models import BundleSegment

    name = DEPTH[0]
    body = ustar([name])
    storage = Mock()
    segment = BundleSegment(
        bytes=len(body), members=[{"path": name, "bytes": len(DATA[name])}], storage_key="key"
    )
    storage.open_object.return_value = io.BytesIO(body)
    assert bundle_segments.verified(storage, segment) == {
        (name, len(DATA[name]), hashlib.sha256(DATA[name]).hexdigest())
    }
    storage.open_object.return_value = io.BytesIO(body[:512] + b"x" + body[513:])
    assert (name, len(DATA[name]), hashlib.sha256(DATA[name]).hexdigest()) not in (
        bundle_segments.verified(storage, segment)
    )
    for broken in [bytes(len(body)), body[:-1], body + b"x", body[:-1] + b"x"]:
        stream = io.BytesIO(broken)
        storage.open_object.return_value = stream
        assert not bundle_segments.verified(storage, segment)
        assert stream.closed
    storage.open_object.side_effect = FileNotFoundError()
    assert not bundle_segments.verified(storage, segment)


def test_unpromised_segments_are_swept_but_diff_dependencies_survive(
    api: TestClient, db: Session, storage: S3Storage
) -> None:
    from app.models import BundleSegment
    from app.models.base import utcnow
    from app.services import captures, reconcile

    mine = phone()
    scan_id = scan(api, mine)
    held = upload(api, mine, scan_id, DEPTH[:1])
    assert diff(api, mine, scan_id) == DEPTH[:1]
    unused = upload(api, mine, scan_id, DEPTH[1:2])
    unfinished = upload(api, mine, scan_id, DEPTH[2:3], finish=False)
    # Its archive is known, so what the diff never offered is not needed.
    admitted = api.put(
        f"/api/v1/captures/bundles/{scan_id}", json={"name": "Room", "kind": "video"}, headers=mine
    )
    assert admitted.is_success
    assert bundle_segments.expire_unused(db, storage, utcnow() + 2 * captures.STALE_UPLOAD) == 2
    assert db.get(BundleSegment, uuid.UUID(unused["id"])) is None
    assert db.get(BundleSegment, uuid.UUID(unfinished["segment"]["id"])) is None
    retained = db.get(BundleSegment, uuid.UUID(held["id"]))
    assert retained and reconcile.collect_claims(db).claims(retained.storage_key)
    assert diff(api, mine, scan_id) == DEPTH[:1]


@pytest.mark.parametrize("gone", ["scan", "place"])
def test_segments_of_a_scan_the_phone_failed_to_save_wait_for_its_repair(
    api: TestClient, db: Session, storage: S3Storage, gone: str
) -> None:
    from app.models import BundleSegment
    from app.models.base import utcnow
    from app.models.scene import Scene, SceneScan
    from app.services import captures

    mine = phone()
    scan_id = scan(api, mine)
    kept = uuid.UUID(upload(api, mine, scan_id, DEPTH[:2])["id"])
    unfinished = uuid.UUID(upload(api, mine, scan_id, DEPTH[2:3], finish=False)["segment"]["id"])
    tomorrow = utcnow() + 2 * captures.STALE_UPLOAD
    # Nothing vouches for a segment that never finished; the finished one is the only copy.
    assert bundle_segments.expire_unused(db, storage, tomorrow) == 1
    assert db.get(BundleSegment, unfinished) is None
    assert db.get(BundleSegment, kept) is not None
    # The repaired scan still sends only the rest, days later.
    assert diff(api, mine, scan_id) == DEPTH[:2]
    segment = db.get(BundleSegment, kept)
    assert segment is not None
    segment.promised = False
    row = db.get(SceneScan, uuid.UUID(scan_id))
    assert row is not None
    owner = row if gone == "scan" else db.get(Scene, row.scene_id)
    assert owner is not None
    owner.deleted_at = utcnow()
    db.commit()
    assert bundle_segments.expire_unused(db, storage, tomorrow) == 1
    assert db.get(BundleSegment, kept) is None


def test_segments_of_a_scan_never_repaired_are_swept_in_the_end(
    api: TestClient, db: Session, storage: S3Storage
) -> None:
    from datetime import timedelta

    from app.models import BundleSegment
    from app.models.base import utcnow

    mine = phone()
    kept = uuid.UUID(upload(api, mine, scan(api, mine), DEPTH[:1])["id"])
    limit = utcnow() + bundle_segments.KEEP_WITHOUT_CAPTURE
    assert bundle_segments.expire_unused(db, storage, limit - timedelta(hours=1)) == 0
    assert bundle_segments.expire_unused(db, storage, limit + timedelta(hours=1)) == 1
    assert db.get(BundleSegment, kept) is None


def test_worker_ignores_segments_never_offered_by_diff() -> None:
    from app.models import BundleSegment

    db = Mock(spec=Session)
    db.get.return_value = None
    db.scalars.return_value = [BundleSegment(id=uuid.uuid4(), storage_key="unused")]
    capture = Capture(id=uuid.uuid4(), slug=f"hex-{uuid.uuid4()}")
    assert bundle_segments.members_for(db, capture) == []


def test_missing_segment_does_not_block_full_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.models import CaptureFile, UploadStatus

    db = Mock(spec=Session)
    storage = Mock()
    capture = Capture(
        id=uuid.uuid4(),
        files=[
            CaptureFile(
                filename="capture.hexcap", storage_key="archive", status=UploadStatus.COMPLETE
            )
        ],
    )
    db.get.return_value = capture
    monkeypatch.setattr(bundle_segments, "members_for", lambda *_: [(uuid.uuid4(), "missing")])

    def download(key: str, target: Path) -> int:
        if key == "missing":
            raise FileNotFoundError()
        return target.write_bytes(b"full")

    storage.download_file.side_effect = download
    storage.head_object.return_value = None
    supervisor = JobSupervisor(Mock(), storage, WorkerConfig(workdir_root=tmp_path))
    supervisor._seed(db, Job(id=uuid.uuid4(), capture_id=capture.id), ("upload",), tmp_path / "run")
    assert next(tmp_path.rglob("capture.hexcap")).read_bytes() == b"full"


def test_worker_replaces_cached_short_input_on_another_machine(tmp_path: Path) -> None:
    from app.models import CaptureFile, UploadStatus

    db = Mock(spec=Session)
    storage = Mock()
    file = CaptureFile(
        filename="capture.hexcap", storage_key="archive", status=UploadStatus.COMPLETE, bytes=5
    )
    capture = Capture(id=uuid.uuid4(), files=[file])
    db.get.return_value = capture
    job = Job(id=uuid.uuid4(), capture_id=capture.id)
    supervisor = JobSupervisor(Mock(), storage, WorkerConfig(workdir_root=tmp_path))
    storage.download_file.side_effect = lambda key, path: path.write_bytes(b"short")
    supervisor._seed(db, job, ("upload",), tmp_path / "run")
    # A different worker rejected the short upload. This volume still has its copy.
    capture.metadata_ = {bundle_segments.FULL_ARCHIVE: {"rejectedBytes": file.bytes}}
    file.bytes = len(b"complete")
    storage.download_file.side_effect = lambda key, path: path.write_bytes(b"complete")
    supervisor._seed(db, job, ("upload",), tmp_path / "run")
    assert next(tmp_path.rglob("capture.hexcap")).read_bytes() == b"complete"
    supervisor._seed(db, job, ("upload",), tmp_path / "run")
    assert storage.download_file.call_count == 2


@pytest.mark.parametrize("owner", [True, False])
def test_only_claim_holder_commits_failure_and_rejection_together(
    tmp_path: Path, owner: bool
) -> None:
    from app.models import BundleSegment, CaptureFile, RunStatus, UploadStatus
    from app.models.scene import SceneScan

    db = Mock(spec=Session)
    bundle = uuid.uuid4()
    file = CaptureFile(status=UploadStatus.COMPLETE, bytes=5)
    capture = Capture(id=uuid.uuid4(), slug=f"hex-{bundle}", files=[file])
    segment = BundleSegment(promised=True)
    config = WorkerConfig(workdir_root=tmp_path, tidy_finished_runs=False)
    job = Job(
        id=uuid.uuid4(),
        capture_id=capture.id,
        status=RunStatus.IN_PROGRESS,
        claimed_by=config.worker_id if owner else "other",
    )
    db.get.return_value = capture
    db.in_transaction.return_value = False
    db.scalars.side_effect = [Mock(**{"all.return_value": []}), [segment]]
    failures = []

    def commit() -> None:
        if job.status is RunStatus.ERROR:
            failures.append((file.status, segment.promised, capture.metadata_))

    db.commit.side_effect = commit
    supervisor = JobSupervisor(Mock(), Mock(), config)
    outcome = supervisor._dead_letter(db, job, "missing", archive_incomplete=True)
    if owner:
        assert outcome == "error"
        db.get.assert_any_call(SceneScan, bundle, with_for_update=True)
        assert failures == [(UploadStatus.ERROR, False, {"fullArchive": {"rejectedBytes": 5}})]
    else:
        assert outcome == "lost" and segment.promised and file.status is UploadStatus.COMPLETE
        assert not failures


def test_segment_cleanup_index_and_downgrade_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    from importlib.util import module_from_spec, spec_from_file_location

    from app.models import BundleSegment

    assert "unused_bundle_segments" in {
        idx.name for idx in BundleSegment.metadata.tables["bundle_segments"].indexes
    }
    spec = spec_from_file_location("segments", "alembic/versions/0045_bundle_segments.py")
    assert spec and spec.loader
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    monkeypatch.delenv("HEX_ALLOW_LOSSY_DOWNGRADE", raising=False)
    operations = Mock()
    monkeypatch.setattr(migration, "op", operations)
    operations.get_bind.return_value.scalar.return_value = True
    with pytest.raises(RuntimeError, match="live segment references"):
        migration.downgrade()
    operations.execute.assert_not_called()


def store_archive(api: TestClient, headers: dict[str, str], cid: str, body: bytes) -> Any:
    base = f"/api/v1/captures/{cid}"
    offer = {"filename": "capture.hexcap", "contentType": "application/x-hex-capture"}
    file = api.put(base + "/bundle-upload", json={**offer, "bytes": len(body)}, headers=headers)
    if file.status_code != 200:
        return file
    files = f"{base}/files/{file.json()['id']}"
    window = api.post(files + "/parts", json={"firstPartNumber": 1}, headers=headers).json()
    put = requests.put(window["parts"][0]["url"], data=body, timeout=30)
    assert put.status_code == 200
    parts = [{"partNumber": 1, "etag": put.headers["ETag"]}]
    done = api.post(files + "/complete", json={"parts": parts}, headers=headers)
    assert done.status_code == 200, done.text
    return done


def test_lost_promised_segment_asks_the_phone_for_a_full_archive(
    api: TestClient,
    db: Session,
    storage: S3Storage,
    sessions: sessionmaker[Session],
    tmp_path: Path,
) -> None:
    from app.models import BundleSegment, CaptureFile
    from app.models.enums import UploadStatus
    from tests.test_worker import config
    from tests.test_worker_stops import claimed

    mine = phone()
    scan_id = scan(api, mine)
    upload(api, mine, scan_id, DEPTH[:4])
    assert diff(api, mine, scan_id) == DEPTH[:4]
    begin = {"name": "Room", "kind": "video"}
    cid = api.put(f"/api/v1/captures/bundles/{scan_id}", json=begin, headers=mine).json()["id"]
    short, full = b"short", b"the full archive"
    assert store_archive(api, mine, cid, short).status_code == 200
    process = f"/api/v1/captures/{cid}/process-bundle"
    queued = api.post(process, headers=mine)
    assert queued.status_code == 202, queued.text

    # Storage lost a promised segment: normalize cannot complete the archive.
    job = db.get(Job, uuid.UUID(queued.json()["id"]))
    assert job is not None
    planned = job.recipe, job.recipe_version, job.params
    job.recipe, job.recipe_version, job.params = "t-archive-incomplete", "1", {}
    db.commit()
    claimed(sessions, job)
    assert JobSupervisor(sessions, storage, config(tmp_path)).run(job.id) == "error"
    db.expire_all()
    failed = db.get(Job, job.id)
    assert failed is not None and "full archive" in (failed.error or "")
    failed.recipe, failed.recipe_version, failed.params = planned
    db.commit()
    db.expire_all()
    capture = db.get(Capture, uuid.UUID(cid))
    assert capture is not None
    assert capture.metadata_[bundle_segments.FULL_ARCHIVE] == {"rejectedBytes": len(short)}
    assert capture.files[0].status is UploadStatus.ERROR
    assert not any(s.promised for s in db.query(BundleSegment).all())
    assert bundle_segments.members_for(db, capture) == []

    # The diff never vouches again, and the short archive is a clear terminal answer.
    assert diff(api, mine, scan_id) == []
    for refused in (api.post(process, headers=mine), store_archive(api, mine, cid, short)):
        assert refused.status_code == 409
        assert refused.json()["code"] == bundle_segments.ARCHIVE_INCOMPLETE
    # The phone rebuilds without omissions and re-uploads under the same bundle id.
    again = api.put(f"/api/v1/captures/bundles/{scan_id}", json=begin, headers=mine)
    assert again.json()["id"] == cid
    stored = store_archive(api, mine, cid, full)
    assert stored.json()["bytes"] == len(full) and stored.json()["status"] == "complete"
    db.expire_all()
    assert db.query(CaptureFile).filter_by(capture_id=uuid.UUID(cid)).count() == 1
    rerun = api.post(process, headers=mine)
    assert rerun.status_code == 202, rerun.text
    assert rerun.json()["id"] == str(job.id) and rerun.json()["status"] == "not-started"
    assert bundle_segments.members_for(db, capture) == []


@pytest.mark.parametrize(
    ("error_type", "error", "expected"),
    [
        ("ArchiveIncompleteError", "archive_incomplete: 1 promised members", True),
        ("RemoteStageError", "failed on 'modal': ArchiveIncompleteError: archive_incomplete", True),
        ("ValueError", "archive_incomplete: spoofed in a message", False),
        ("RemoteStageError", "failed on 'modal': ValueError: inventoried file missing", False),
    ],
)
def test_only_the_normalizers_own_error_asks_for_a_full_archive(
    error_type: str, error: str, expected: bool
) -> None:
    assert bundle_segments.archive_incomplete(error_type, error) is expected


def test_registration_advertises_movie_pieces(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.schemas.scene import SegmentCreate, SegmentMember
    from app.services import upload_diff

    monkeypatch.setattr(bundle_segments, "expire_unused", Mock())
    monkeypatch.setattr(upload_diff, "owns_segments", Mock(return_value=True))
    db, storage = Mock(spec=Session), Mock()
    db.get.return_value = None
    db.scalar.return_value = 0
    storage.create_multipart.return_value = "open"
    storage.presign_part.return_value = "https://example.invalid/part"
    body = SegmentCreate(members=[SegmentMember(path=DEPTH[0], bytes=42)], bytes=2048)
    reply = bundle_segments.register(
        db, storage, uuid.uuid4(), uuid.uuid4(), body, "mine", phone=True
    )
    assert reply.model_dump(by_alias=True)["segment"]["videoPieces"] is True


def run_background(job: Coroutine[Any, Any, None]) -> None:
    async def wait() -> None:
        # A sandbox may disable the socketpair asyncio uses for worker wakeups.
        # Keep the loop ticking and bound the wait for an actual deadlock.
        async with asyncio.timeout(10):
            task = asyncio.create_task(job)
            while not task.done():
                await asyncio.sleep(0.01)
            await task

    asyncio.run(wait())


def test_diff_advertises_pieces_and_matches_only_finished_bytes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.models import BundleSegment, UploadStatus
    from app.schemas import scene
    from app.schemas.capture import CaptureFileComplete
    from app.services import upload_diff

    scan_id = uuid.uuid4()
    name = "rgb.mov.part_00000001"
    movie = bytes(4 << 20)
    monkeypatch.setitem(DATA, name, movie)
    body = ustar([name])
    segment = BundleSegment(
        id=uuid.uuid4(),
        bundle_id=scan_id,
        device_hash="mine",
        bytes=len(body),
        status=UploadStatus.IN_PROGRESS,
        upload_id="open",
        storage_key="key",
        members=[{"path": name, "bytes": len(movie)}],
    )
    db, storage = Mock(spec=Session), Mock()
    db.get.return_value = segment
    storage.complete_multipart.return_value.size = len(body)
    reads: list[int] = []

    class CountingBody(io.BytesIO):
        def read(self, size: int | None = -1) -> bytes:
            assert size is not None and 0 < size <= 256 * 1024
            reads.append(size)
            return super().read(min(4093, size))

    storage.open_object.side_effect = lambda key: CountingBody(body)
    monkeypatch.setattr(upload_diff, "owns_segments", Mock(return_value=True))
    monkeypatch.setattr(upload_diff, "received", Mock(return_value=scene.LiveReceived()))
    monkeypatch.setattr(bundle_segments, "complete", Mock(return_value=[segment]))
    payload = CaptureFileComplete.model_validate({"parts": [{"partNumber": 1, "etag": "e"}]})
    background = BackgroundTasks()
    factory = MagicMock()
    worker_db = factory.return_value.__enter__.return_value
    worker_db.get.return_value = segment
    monkeypatch.setattr(bundle_segments, "sessionmaker", Mock(return_value=factory))
    done = bundle_segments.finish(
        db, storage, scan_id, segment.id, payload, "mine", background=background
    )
    assert done.status == "complete"
    storage.get_object_range.assert_not_called()
    storage.open_object.assert_not_called()
    assert "sha256" not in segment.members[0]

    # Stop races the background task. The diff can verify and pin this object itself.
    exact = scene.BundleMember(
        path=name, bytes=len(movie), sha256=hashlib.sha256(movie).hexdigest()
    )
    assert upload_diff.held(db, storage, scan_id, [exact], "mine", phone=True) == [exact]
    assert len(reads) > 16
    reads.clear()
    run_background(background())
    assert len(reads) > 16
    worker_db.commit.assert_called_once()
    assert segment.members[0]["sha256"] == exact.sha256
    assert segment.promised
    reads.clear()
    segment.promised = False
    for member, matches in [
        (scene.BundleMember(path="rgb.mov", bytes=len(movie)), False),
        (scene.BundleMember(path=name, bytes=len(movie), sha256="a" * 64), False),
        (
            scene.BundleMember(
                path=name, bytes=len(movie), sha256=hashlib.sha256(movie).hexdigest()
            ),
            True,
        ),
    ]:
        query = scene.BundleDiffQuery(scan_id=scan_id, files=[member])
        reply = upload_diff.diff(db, storage, scan_id, query, "mine", phone=True)
        assert reply.model_dump(by_alias=True)["videoPieces"] is True
        assert reply.have == ([member] if matches else [])
        assert bool(segment.promised) == matches
    assert not reads
    storage.get_object_range.assert_not_called()


@pytest.mark.parametrize(
    ("name", "size"),
    [("rgb.mov.part_00000000", 1024), ("rgb.mov.part_1", 4 << 20)],
)
def test_only_full_fixed_width_movie_pieces_can_register_live(
    monkeypatch: pytest.MonkeyPatch, name: str, size: int
) -> None:
    from app.schemas.scene import SegmentCreate, SegmentMember
    from app.services import upload_diff
    from app.services.errors import InvalidInputError

    monkeypatch.setattr(bundle_segments, "expire_unused", Mock())
    monkeypatch.setattr(upload_diff, "owns_segments", Mock(return_value=True))
    body = SegmentCreate(
        members=[SegmentMember(path=name, bytes=size)],
        bytes=bundle_segments.ustar_size_of([size]),
    )
    with pytest.raises(InvalidInputError, match="movie pieces"):
        bundle_segments.register(
            Mock(), Mock(), uuid.uuid4(), uuid.uuid4(), body, "mine", phone=True
        )


def test_stream_verifies_several_members_from_one_storage_object(storage: S3Storage) -> None:
    from app.models import BundleSegment

    body = ustar(DEPTH)
    storage.put_object("key", body, bundle_segments.CONTENT_TYPE)
    segment = BundleSegment(
        bytes=len(body),
        storage_key="key",
        members=[{"path": name, "bytes": len(DATA[name])} for name in DEPTH],
    )
    assert bundle_segments.verified(storage, segment) == {
        (name, len(data), hashlib.sha256(data).hexdigest()) for name, data in DATA.items()
    }


def test_background_hashes_share_two_workers(monkeypatch: pytest.MonkeyPatch) -> None:
    import threading

    lock = threading.Lock()
    together = threading.Event()
    busy = peak = completed = 0

    def work(*args: object) -> None:
        nonlocal busy, peak, completed
        with lock:
            busy += 1
            peak = max(peak, busy)
            if busy == 2:
                together.set()
        assert together.wait(5)
        with lock:
            busy -= 1
            completed += 1

    monkeypatch.setattr(bundle_segments, "_cache_hashes", work)

    async def burst() -> None:
        await asyncio.gather(
            *(bundle_segments.cache_hashes(Mock(), Mock(), uuid.uuid4()) for _ in range(6))
        )

    run_background(burst())
    assert peak == 2
    assert completed == 6
