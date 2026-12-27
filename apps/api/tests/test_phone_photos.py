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


def segment(key: str = "photo", index: int = 12) -> BundleSegment:
    return BundleSegment(
        id=uuid.uuid4(),
        storage_key=key,
        promised=False,
        members=[{"path": f"photo_{index:08d}." + ext, "bytes": 30} for ext in ("jpg", "json")],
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


@pytest.mark.parametrize(
    "count,pin", [(1, False), (119, False), (120, True), (350, True), (351, False)]
)
def test_diff_pins_optional_objects_without_reading_or_omitting_them(
    monkeypatch: pytest.MonkeyPatch,
    count: int,
    pin: bool,
) -> None:
    monkeypatch.setenv("HEX_PHONE_PHOTOS", "1")
    photos = [segment(str(i), i) for i in range(count)]
    monkeypatch.setattr(upload_diff, "owns_segments", Mock(return_value=True))
    monkeypatch.setattr(bundle_segments, "complete", Mock(return_value=photos))
    db, storage = Mock(), Mock()
    files = [BundleMember(path="depth_00000012.u8", bytes=30, sha256="a" * 64)]
    assert upload_diff.held(db, storage, uuid.uuid4(), files, "mine", phone=True) == []
    assert all(photo.promised == pin for photo in photos)
    storage.get_object_range.assert_not_called()
    assert db.commit.call_count == int(pin)


def test_diff_off_leaves_even_a_complete_photo_set_unpromised(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("HEX_PHONE_PHOTOS", raising=False)
    photos = [segment(str(i), i) for i in range(120)]
    monkeypatch.setattr(upload_diff, "owns_segments", Mock(return_value=True))
    monkeypatch.setattr(bundle_segments, "complete", Mock(return_value=photos))
    db, storage = Mock(), Mock()
    files = [BundleMember(path="depth_00000012.u8", bytes=30, sha256="a" * 64)]
    assert upload_diff.held(db, storage, uuid.uuid4(), files, "mine", phone=True) == []
    assert not any(photo.promised for photo in photos)
    db.commit.assert_not_called()
    assert not storage.mock_calls


@pytest.mark.parametrize(
    "enabled,recipe,count,expected",
    [
        (False, "photo-mesh", 120, False),
        (True, "photo-mesh", 119, False),
        (True, "photo-mesh", 120, True),
        (True, "photo-mesh", 351, False),
        (True, "photo-reconstruct", 120, False),
    ],
)
def test_only_mesh_fetches_optional_segments(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    enabled: bool,
    recipe: str,
    count: int,
    expected: bool,
) -> None:
    monkeypatch.setenv("HEX_PHONE_PHOTOS", "1" if enabled else "0")
    scan = uuid.uuid4()
    capture = Capture(id=uuid.uuid4(), slug=f"hex-{scan}")
    db = Mock()
    db.get.side_effect = lambda model, key: (
        capture if model is Capture else CaptureDevice(device_hash="mine")
    )
    photos = [segment(str(i), i) for i in range(count - 1)] + [segment("lost", count)]
    # Include an older promise and rows from a timed-out diff.
    photos[0].promised = True
    depth = BundleSegment(
        id=uuid.uuid4(),
        storage_key="depth",
        promised=True,
        members=[{"path": "depth_00000012.u8", "bytes": 30}],
    )
    complete = Mock(return_value=[depth, *photos])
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
    downloaded = {p.read_text() for p in tmp_path.rglob("*.hexphoto")}
    assert downloaded == ({str(i) for i in range(count - 1)} if expected else set())
    assert storage.download_file.call_count == 1 + (count if expected else 0)
    storage.head_object.assert_not_called()
