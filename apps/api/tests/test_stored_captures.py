"""The answer a phone deletes its raw recording on."""

import io
import json
import tarfile
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import BundleSegment, Capture, Job, JobStep
from app.models.enums import RunStatus
from app.services import stored_captures
from app.storage import S3Storage
from tests.test_bundle_segments import DATA, DEPTH, diff, phone, scan, store_archive, upload
from tests.test_bundle_segments import api as api

LOG = b"{}\n" * 40
FILES = {**DATA, "frames.jsonl": LOG}


def archive(files: dict[str, bytes], *, omit: list[str] | None = None) -> bytes:
    """What the phone uploads: its index first, then the members it still has to send."""
    listed = [{"path": n, "bytes": len(b)} for n, b in files.items()]
    index = json.dumps({"frameLog": "frames.jsonl", "files": listed}).encode()
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name, body in {"manifest.json": index, **files}.items():
            if name in (omit or []):
                continue
            entry = tarfile.TarInfo(name)
            entry.size = len(body)
            tar.addfile(entry, io.BytesIO(body))
        end = tar.offset
    # Python pads to a 10 KiB record; the phone writes only the two end blocks.
    return out.getvalue()[: end + 1024]


BODY = archive(FILES, omit=DEPTH[:4])


def ask(api: TestClient, headers: dict[str, str], *captures: str) -> dict[str, int]:
    reply = api.post(
        "/api/v1/places/phone/stored", json={"captureIds": list(captures)}, headers=headers
    )
    assert reply.status_code == 200, reply.text
    return {row["captureId"]: row["bytes"] for row in reply.json()["captures"]}


def begin(api: TestClient, headers: dict[str, str], scan_id: str) -> str:
    url = f"/api/v1/captures/bundles/{scan_id}"
    made = api.put(url, json={"name": "Room", "kind": "video"}, headers=headers)
    return str(made.json()["id"])


@pytest.fixture
def mine() -> dict[str, str]:
    return phone()


@pytest.fixture
def stored(api: TestClient, mine: dict[str, str]) -> str:
    """A scan whose archive left out the four members that arrived live."""
    scan_id = scan(api, mine)
    upload(api, mine, scan_id, DEPTH[:4])
    assert diff(api, mine, scan_id) == DEPTH[:4]
    capture = begin(api, mine, scan_id)
    assert ask(api, mine, capture) == {}
    assert store_archive(api, mine, capture, BODY).status_code == 200
    return capture


def test_a_scan_is_confirmed_once_every_byte_is_stored(
    api: TestClient, mine: dict[str, str], stored: str
) -> None:
    assert ask(api, mine, stored, str(uuid.uuid4())) == {stored: len(BODY)}
    assert ask(api, mine) == {}


def test_a_registered_upload_is_not_a_stored_scan(api: TestClient, mine: dict[str, str]) -> None:
    capture = begin(api, mine, scan(api, mine))
    offer = {"filename": "capture.hexcap", "contentType": "application/x-hex-capture", "bytes": 9}
    assert (
        api.put(f"/api/v1/captures/{capture}/bundle-upload", json=offer, headers=mine).status_code
        == 200
    )
    assert ask(api, mine, capture) == {}


@pytest.mark.parametrize("lost", ["archive", "segment"])
def test_a_scan_storage_lost_part_of_is_not_confirmed(
    api: TestClient, db: Session, storage: S3Storage, mine: dict[str, str], stored: str, lost: str
) -> None:
    capture = db.get(Capture, uuid.UUID(stored))
    assert capture is not None
    held = db.query(BundleSegment).filter_by(promised=True).one()
    storage.delete_object(capture.files[0].storage_key if lost == "archive" else held.storage_key)
    assert ask(api, mine, stored) == {}


def test_a_changed_object_is_not_confirmed(
    api: TestClient, db: Session, storage: S3Storage, mine: dict[str, str], stored: str
) -> None:
    capture = db.get(Capture, uuid.UUID(stored))
    assert capture is not None
    storage.put_object(capture.files[0].storage_key, b"x", "application/octet-stream")
    assert ask(api, mine, stored) == {}


def test_an_archive_no_build_could_open_stays_on_the_phone(
    api: TestClient, db: Session, mine: dict[str, str], stored: str
) -> None:
    assert api.post(f"/api/v1/captures/{stored}/process-bundle", headers=mine).status_code == 202
    job = db.query(Job).filter_by(capture_id=uuid.UUID(stored)).one()
    step = db.query(JobStep).filter_by(job_id=job.id, ordinal=0).one_or_none()
    if step is None:
        step = JobStep(job_id=job.id, stage_id="normalize", ordinal=0, impl="t")
        db.add(step)
    assert ask(api, mine, stored) == {stored: len(BODY)}
    step.status = RunStatus.ERROR
    db.commit()
    assert ask(api, mine, stored) == {}
    step.status = RunStatus.COMPLETE
    db.commit()
    assert ask(api, mine, stored) == {stored: len(BODY)}


def test_only_the_scans_own_phone_is_told(
    api: TestClient, mine: dict[str, str], stored: str
) -> None:
    assert ask(api, phone(), stored) == {}
    nameless = {k: v for k, v in mine.items() if k != "X-Hex-Phone-Instance"}
    assert ask(api, nameless, stored) == {}


def test_a_deleted_scan_is_not_confirmed(
    api: TestClient, mine: dict[str, str], stored: str
) -> None:
    from tests.test_phone_app_access import ADMIN

    rows = api.post("/api/v1/places/phone/history", json={}, headers=mine).json()["scans"]
    assert api.delete(f"/api/v1/places/{rows[0]['placeId']}", headers=ADMIN).status_code == 204
    assert ask(api, mine, stored) == {}


@pytest.mark.parametrize(
    "body",
    [
        b"not an archive at all" * 100,
        # Leaves out a member no segment holds.
        archive(FILES, omit=DEPTH[:5]),
        BODY[:-512],
        # The right length, with the members' bytes gone.
        BODY[:4096] + bytes(len(BODY) - 4096),
        BODY[:-1024] + b"x" * 1024,
    ],
    ids=["garbage", "missing-member", "cut-short", "blank", "no-end"],
)
def test_an_archive_that_does_not_open_stays_on_the_phone(
    api: TestClient, db: Session, mine: dict[str, str], body: bytes
) -> None:
    scan_id = scan(api, mine)
    upload(api, mine, scan_id, DEPTH[:4])
    assert diff(api, mine, scan_id) == DEPTH[:4]
    capture = begin(api, mine, scan_id)
    assert store_archive(api, mine, capture, body).status_code == 200
    assert ask(api, mine, capture) == {}


def test_a_movie_sent_live_in_pieces_is_followed(api: TestClient, mine: dict[str, str]) -> None:
    movie = bytes(stored_captures.PIECE + 700)
    sent = {
        "rgb.mov.part_00000000": movie[: stored_captures.PIECE],
        "rgb.mov.part_00000001": movie[stored_captures.PIECE :],
    }
    whole = {"frames.jsonl": LOG, "rgb.mov": movie}
    with tarfile.open(fileobj=io.BytesIO(archive(whole))) as tar:
        index = tar.extractfile("manifest.json")
        assert index is not None
        listed = index.read()
    split = io.BytesIO()
    with tarfile.open(fileobj=split, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        members = {"manifest.json": listed, "frames.jsonl": LOG, **sent}
        for name, body in members.items():
            entry = tarfile.TarInfo(name)
            entry.size = len(body)
            tar.addfile(entry, io.BytesIO(body))
        end = tar.offset
    for body in (archive(whole), split.getvalue()[: end + 1024]):
        capture = begin(api, mine, scan(api, mine))
        assert store_archive(api, mine, capture, body).status_code == 200
        assert ask(api, mine, capture) == {capture: len(body)}
