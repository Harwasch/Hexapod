"""Covers and downscaled previews are built once per immutable version, and every read still
checks that the photo is visible before answering."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.api.v1 import places
from app.services import place_lod
from tests.test_query_counts import counting
from tests.test_scene_query_counts import ROOT, place


def built(monkeypatch: pytest.MonkeyPatch, module: Any, name: str) -> list[int]:
    calls: list[int] = []
    original = getattr(module, name)

    def counted(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(module, name, counted)
    return calls


def test_a_cover_is_encoded_once_and_hidden_with_its_visit(
    client: TestClient, db: Session, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene_id = place(client, db, "Covered", 1)
    cover = client.get(ROOT).json()[0]["thumbnailVersion"]
    url = f"{ROOT}/{scene_id}/thumbnail/{cover}"
    calls = built(monkeypatch, places, "thumbnail")
    first = client.get(url)
    assert first.status_code == 200 and first.headers["content-type"] == "image/jpeg"
    db.expunge_all()
    with counting(engine) as again:
        second = client.get(url)
    assert second.content == first.content
    assert calls == [1]
    # The stored keyframe is not read again for a cover already built.
    assert not any("scene_previews.content" in sql for sql in again), again
    scan = client.get(f"{ROOT}/{scene_id}/snapshot").json()["scans"][0]["id"]
    assert client.delete(f"{ROOT}/{scene_id}/scans/{scan}").status_code == 204
    assert client.get(url).status_code == 404


def test_a_downscaled_preview_is_built_once(
    client: TestClient, db: Session, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    scene_id = place(client, db, "Small", 1)
    cover = client.get(ROOT).json()[0]["thumbnailVersion"]
    url = f"{ROOT}/{scene_id}/previews/{cover}?max=32"
    calls = built(monkeypatch, place_lod, "small_keyframe")
    first = client.get(url)
    assert first.status_code == 200 and first.content.startswith(b"T2KF")
    db.expunge_all()
    with counting(engine) as again:
        assert client.get(url).content == first.content
    assert calls == [1]
    assert not any("scene_previews.content" in sql for sql in again), again


def test_json_is_compressed_and_preview_bytes_are_not(client: TestClient, db: Session) -> None:
    """A snapshot is tens of kilobytes of JSON that gzips about tenfold; a preview is a JPEG
    already, so compressing it would spend the API's one CPU for nothing."""
    scene_id = place(client, db, "Zipped", 6)
    gzip = {"Accept-Encoding": "gzip"}
    snapshot = client.get(f"{ROOT}/{scene_id}/snapshot", headers=gzip)
    assert snapshot.headers.get("content-encoding") == "gzip"
    assert "Accept-Encoding" in snapshot.headers["vary"]
    assert snapshot.json()["scene"]["id"] == scene_id
    # A few bytes are not worth a gzip header and trailer.
    small = client.get(f"{ROOT}/{scene_id}/agent/enabled", headers=gzip)
    assert small.json() == {"enabled": False, "consentAt": None, "consentSource": None}
    assert "content-encoding" not in small.headers
    cover = client.get(ROOT).json()[0]["thumbnailVersion"]
    for path in (f"previews/{cover}", f"thumbnail/{cover}"):
        response = client.get(f"{ROOT}/{scene_id}/{path}", headers=gzip)
        assert response.status_code == 200
        assert "content-encoding" not in response.headers, path
