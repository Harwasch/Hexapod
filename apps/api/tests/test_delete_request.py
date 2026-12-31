"""Deleting one scan request and its video leaves every other request alone."""

from __future__ import annotations

import contextlib
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.scan_request import ScanRequest
from app.scripts import delete_request as script
from app.storage import S3Storage


def ask(db: Session, storage: S3Storage) -> ScanRequest:
    row = ScanRequest(name="Ada", email="ada@example.com", notes="", parcel_ids=[])
    db.add(row)
    db.flush()
    row.video_key = f"scan-requests/{row.id}/video.mp4"
    storage.put_object(row.video_key, b"video", "video/mp4")
    db.commit()
    return row


def test_only_the_named_request_goes(
    db: Session,
    storage: S3Storage,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(script, "get_storage", lambda: storage)
    monkeypatch.setattr(script, "get_session_factory", lambda: lambda: contextlib.nullcontext(db))
    monkeypatch.setattr("logging.disable", lambda: None)
    mine, other = ask(db, storage), ask(db, storage)
    key, kept = mine.id, other.id

    def left() -> set[object]:
        return set(db.scalars(select(ScanRequest.id)))

    script.main(["--request", str(key)])
    assert capsys.readouterr().out == f"would delete 1 request and 1 files\n{script.DONE}\n"
    assert left() == {key, kept} and len(script.files(storage, key)) == 1

    # A file that will not go keeps the request, so the same run can be repeated.
    with monkeypatch.context() as patch:
        patch.setattr(storage, "delete_object", lambda _: None)
        with pytest.raises(SystemExit):
            script.main(["--request", str(key), "--apply"])
    assert capsys.readouterr().out == "failed, a file is still there\n"
    assert left() == {key, kept}

    script.main(["--request", str(key), "--apply"])
    assert f"deleted 1 request and 1 files\n{script.DONE}" in capsys.readouterr().out
    assert left() == {kept}
    assert not script.files(storage, key) and len(script.files(storage, kept)) == 1


def test_an_unknown_or_unfinished_request_is_refused(db: Session, storage: S3Storage) -> None:
    with pytest.raises(ValueError, match="no such request"):
        script.remove(db, storage, uuid4(), apply=True)
    row = ask(db, storage)
    row.video_upload_id = "open"
    db.commit()
    with pytest.raises(ValueError, match="still being sent"):
        script.remove(db, storage, row.id, apply=True)
    assert len(script.files(storage, row.id)) == 1
