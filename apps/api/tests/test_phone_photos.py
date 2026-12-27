"""Socket-free tests for optional, installation-scoped live photos."""

import uuid
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import Response

from app.api.v1 import captures
from app.models import BundleSegment, Capture, CaptureDevice, Job
from app.schemas.scene import BundleMember, SegmentCreate
from app.services import bundle_segments, upload_diff
from app.services.errors import InvalidInputError
from app.worker.config import WorkerConfig
from app.worker.runner import JobSupervisor


def segment(key: str = "photo") -> BundleSegment:
    return BundleSegment(
        id=uuid.uuid4(),
        storage_key=key,
        promised=False,
        members=[{"path": "photo_00000012." + ext, "bytes": 30} for ext in ("jpg", "json")],
    )


@pytest.mark.parametrize("enabled", [True, False])
def test_negotiate_on_normal_segment(monkeypatch: pytest.MonkeyPatch, enabled: bool) -> None:
    monkeypatch.delenv("HEX_PHONE_PHOTOS", raising=False)
    if enabled:
        monkeypatch.setenv("HEX_PHONE_PHOTOS", "1")
    monkeypatch.setattr(bundle_segments, "register", Mock())
    request = Mock(headers={})
    response = Response()
    captures.begin_segment(uuid.uuid4(), uuid.uuid4(), Mock(), Mock(), Mock(), request, response)
    assert response.headers.get("X-Hex-Phone-Photos") == ("1" if enabled else None)


def test_off_refuses_photos_and_on_rejects_mixed_segments(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(upload_diff, "owns_segments", Mock(return_value=True))
    monkeypatch.setattr(bundle_segments, "expire_unused", Mock())
    monkeypatch.delenv("HEX_PHONE_PHOTOS", raising=False)
    body = SegmentCreate.model_validate({"members": segment().members, "bytes": 3072})
    with pytest.raises(InvalidInputError, match="photo"):
        bundle_segments.register(
            Mock(), Mock(), uuid.uuid4(), uuid.uuid4(), body, "mine", phone=True
        )
    monkeypatch.setenv("HEX_PHONE_PHOTOS", "1")
    body.members[1].path = "depth_00000012.u8"
    with pytest.raises(InvalidInputError, match="photo"):
        bundle_segments.register(
            Mock(), Mock(), uuid.uuid4(), uuid.uuid4(), body, "mine", phone=True
        )


def test_diff_pins_optional_objects_without_reading_or_omitting_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HEX_PHONE_PHOTOS", "1")
    photo = segment()
    monkeypatch.setattr(upload_diff, "owns_segments", Mock(return_value=True))
    monkeypatch.setattr(bundle_segments, "complete", Mock(return_value=[photo]))
    db, storage = Mock(), Mock()
    files = [BundleMember(path="depth_00000012.u8", bytes=30, sha256="a" * 64)]
    assert upload_diff.held(db, storage, uuid.uuid4(), files, "mine", phone=True) == []
    assert photo.promised
    storage.get_object_range.assert_not_called()
    db.commit.assert_called_once()


@pytest.mark.parametrize(
    "enabled,recipe,expected",
    [(False, "photo-mesh", False), (True, "photo-mesh", True), (True, "photo-reconstruct", False)],
)
def test_only_mesh_fetches_optional_segments(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enabled: bool, recipe: str, expected: bool
) -> None:
    monkeypatch.setenv("HEX_PHONE_PHOTOS", "1" if enabled else "0")
    scan = uuid.uuid4()
    capture = Capture(id=uuid.uuid4(), slug=f"hex-{scan}")
    db = Mock()
    db.get.side_effect = lambda model, key: (
        capture if model is Capture else CaptureDevice(device_hash="mine")
    )
    photo = segment()
    photo.promised = True
    depth = BundleSegment(
        id=uuid.uuid4(),
        storage_key="depth",
        promised=True,
        members=[{"path": "depth_00000012.u8", "bytes": 30}],
    )
    complete = Mock(return_value=[depth, photo, segment("lost")])
    monkeypatch.setattr(bundle_segments, "complete", complete)
    storage = Mock()

    def download(key: str, path: Path) -> None:
        if key == "lost":
            raise OSError("optional object unavailable")
        path.write_text(key)

    storage.download_file.side_effect = download
    job = Job(id=uuid.uuid4(), capture_id=capture.id, recipe=recipe)
    JobSupervisor(Mock(), storage, WorkerConfig(workdir_root=tmp_path))._seed(
        db, job, ("upload",), tmp_path
    )
    complete.assert_called_with(db, scan, "mine")
    assert [p.read_text() for p in tmp_path.rglob("*.hexseg")] == ["depth"]
    assert [p.read_text() for p in tmp_path.rglob("*.hexphoto")] == (["photo"] if expected else [])
    assert storage.download_file.call_count == (3 if expected else 1)
    storage.head_object.assert_not_called()
