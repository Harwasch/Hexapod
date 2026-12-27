"""The runner splits frames exactly as the API does: by the stored keyframe bytes."""

import hashlib
import importlib.util
import io
import struct
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest
from PIL import Image

from agent import held_split
from agent.evidence import Window, decode, stored_digest
from agent.geometry import Frame
from agent.runner import observations

ROOT = Path(__file__).resolve().parents[3]
API = ROOT / "apps/api/app/services/held_split.py"


def api_rule():
    spec = importlib.util.spec_from_file_location("api_held_split", API)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def t2kf(color: tuple[int, int, int]) -> bytes:
    """The API test suite's keyframe fixture (apps/api/tests/modeling_fixtures.py `t2kf`)."""
    out = io.BytesIO()
    Image.new("RGB", (4, 3), color).save(out, "JPEG")
    header = struct.pack("<4sHH4f", b"T2KF", 2, 2, 1.0, 1.0, 0.5, 0.5)
    return header + struct.pack("<4H", 1000, 1100, 1200, 1300) + out.getvalue()


FIXTURES = [t2kf((i % 256, i // 256, 7)) for i in range(64)]


def test_api_and_runner_ship_the_same_rule():
    assert (ROOT / "tools/live/agent/held_split.py").read_bytes() == API.read_bytes()


def test_both_rules_agree_on_the_fixtures():
    api = api_rule()
    sides = [held_split.held(held_split.digest(blob)) for blob in FIXTURES]
    assert sides == [api.held(api.digest(blob)) for blob in FIXTURES]
    assert sides == [hashlib.sha256(blob).digest()[0] % 4 == 0 for blob in FIXTURES]
    assert 0 < sum(sides) < len(sides)


def frame(ref: str, value: int, digest: bytes | None) -> Frame:
    return Frame(
        ref,
        (0, 0, 1.6, 0, 0, 0, 1),
        (64, 64, 32, 32),
        np.full((64, 64, 3), value, np.uint8),
        np.full((32, 32), 2000, np.uint16),
        stored_digest=digest,
    )


def test_split_follows_the_stored_digest_not_the_pixels():
    held, train = b"\x04" + bytes(31), b"\x05" + bytes(31)
    frames = [frame(f"kf:{i}", i, held if i % 2 else train) for i in range(16)]
    split = Window.split(frames)
    assert {f.ref for f in split.held} == {f"kf:{i}" for i in range(1, 16, 2)}
    assert {f.ref for f in split.training} == {f"kf:{i}" for i in range(0, 16, 2)}
    # Without a digest (a saved folder, a synthetic test) pixels still decide.
    legacy = Window.split([replace(f, stored_digest=None) for f in frames])
    assert {f.ref for f in legacy.held} == {
        f.ref for f in frames if hashlib.sha256(f.image.tobytes()).digest()[0] % 4 == 0
    }


def test_a_preview_without_its_digest_is_refused():
    blob = FIXTURES[0]
    assert stored_digest({held_split.HEADER: hashlib.sha256(blob).hexdigest()}) == (
        hashlib.sha256(blob).digest()
    )
    for headers in ({}, {held_split.HEADER: "zz"}, {held_split.HEADER: "ab"}):
        with pytest.raises(ValueError):
            stored_digest(headers)


@pytest.mark.parametrize("header", [True, False])
async def test_observations_split_on_the_api_header(header):
    rows = [
        {
            "id": f"kf:{i}",
            "layer": "photo",
            "class": "keyframe",
            "version": i + 1,
            "pose": [0, 0, 1.6, 0, 0, 0, 1],
            "evidenceRefs": [f"kf:{i}"],
        }
        for i in range(8)
    ]
    out = io.BytesIO()
    Image.new("RGB", (16, 8), (90, 80, 70)).save(out, "JPEG")
    grid = struct.pack("<4sHH4f", b"T2KF", 8, 4, 1.0, 1.0, 0.5, 0.5)
    blob = grid + struct.pack("<32H", *[1500] * 32) + out.getvalue()
    # The API's digest is of the stored bytes; give every other frame a held-out one.
    digests = [(b"\x00" if i % 2 else b"\x01") + bytes(31) for i in range(8)]

    def get(url):
        version = int(url.rsplit("/", 1)[1])
        response = MagicMock()
        response.headers = {held_split.HEADER: digests[version - 1].hex()} if header else {}
        response.read = AsyncMock(return_value=blob)
        response.raise_for_status = MagicMock()
        context = MagicMock()
        context.__aenter__ = AsyncMock(return_value=response)
        context.__aexit__ = AsyncMock(return_value=False)
        return context

    room = MagicMock(url="http://api/scenes/x", http=MagicMock(get=get))
    snapshot = {"elements": rows, "sensors": []}
    if not header:
        with pytest.raises(ValueError):
            await observations(room, snapshot)
        return
    decoded = decode(rows[0], blob)
    assert decoded.stored_digest is None
    views = await observations(room, snapshot)
    # Identical pixels are used once; the one kept is on its stored digest's side.
    kept = views.held + views.training
    assert len(kept) == 1 and kept[0].stored_digest == digests[0]
    assert views.training == kept
