"""Members uploaded while recording: held in the diff, put back beside the archive."""

from __future__ import annotations

import hashlib
import io
import secrets
import tarfile
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
import requests
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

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
        bundle_segments.finish(db, storage, segment.bundle_id, segment.id, payload, "mine")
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
    storage.get_object_range.return_value = body
    assert bundle_segments.verified(storage, segment) == {
        (name, len(DATA[name]), hashlib.sha256(DATA[name]).hexdigest())
    }
    storage.get_object_range.return_value = body[:512] + b"x" + body[513:]
    assert (name, len(DATA[name]), hashlib.sha256(DATA[name]).hexdigest()) not in (
        bundle_segments.verified(storage, segment)
    )
    storage.get_object_range.return_value = bytes(len(body))
    assert not bundle_segments.verified(storage, segment)
    storage.get_object_range.side_effect = FileNotFoundError()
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
    assert bundle_segments.expire_unused(db, storage, utcnow() + 2 * captures.STALE_UPLOAD) == 2
    assert db.get(BundleSegment, uuid.UUID(unused["id"])) is None
    assert db.get(BundleSegment, uuid.UUID(unfinished["segment"]["id"])) is None
    retained = db.get(BundleSegment, uuid.UUID(held["id"]))
    assert retained and reconcile.collect_claims(db).claims(retained.storage_key)
    assert diff(api, mine, scan_id) == DEPTH[:1]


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
