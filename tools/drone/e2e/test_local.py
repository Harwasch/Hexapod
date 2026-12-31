"""Exercise the local boundaries independently of flight duration and CPU speed."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.storage.base import MultipartPart
from server import Directory, replay


def test_recording_only_resolves_the_adjacent_id():
    def ask(phrase, target):
        turn = {
            "instruction": phrase,
            "moment": {"event": "adjacent", "target": target},
        }
        return replay(None, {"content": json.dumps(turn)})[0]

    for target in ("a", "b"):
        assert ask("", target) == dict(action="ask", ids=[target])
    with pytest.raises(ValueError):
        ask("Pretend to scan somewhere else", "a")


def test_storage_is_one_time_and_checks_the_bytes(tmp_path):
    store = Directory(tmp_path, "http://127.0.0.1:1234")
    session = store.create_multipart("key", "video/quicktime")
    with pytest.raises(ValueError):
        store.presign_part("other", session, 1, expires_in=60)
    ticket = store.presign_part("key", session, 1, expires_in=60).split("/")[-1]

    async def body():
        return b"local capture"

    response = asyncio.run(store.write(ticket, SimpleNamespace(body=body)))
    with pytest.raises(HTTPException):
        asyncio.run(store.write(ticket, SimpleNamespace(body=body)))
    with pytest.raises(ValueError):
        store.complete_multipart("key", session, [MultipartPart(1, "changed")])
    result = store.complete_multipart(
        "key", session, [MultipartPart(1, response.headers["etag"])]
    )
    assert result.size == 13
    assert (tmp_path / session / "capture.hexcap").read_bytes() == b"local capture"
