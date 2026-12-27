"""A sharp photo and its depth, uploaded while recording, become a keyframe of the place."""

from __future__ import annotations

import hashlib
import io
import json
import struct
import zlib
from typing import Any
from uuid import UUID

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.orm import Session

from app.models.scene import SceneScan
from app.services import keyframes, live_photos
from app.services.relocalize import View
from tests import test_bundle_segments as segments
from tests.test_bundle_segments import api, phone, scan, upload
from tests.test_places import ROOT

__all__ = ["api"]
W, H = 1920, 1440


@pytest.fixture(autouse=True)
def _on(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    told: list[dict[str, Any]] = []
    monkeypatch.setenv("HEX_PHONE_PHOTOS", "1")
    monkeypatch.setattr(live_photos, "announce", lambda _s, _p, deltas: told.extend(deltas))
    return told


def planes(index: int, metres: float = 2.0) -> dict[str, bytes]:
    """256 x 192 LiDAR planes as the phone packs them, with one untrusted corner."""
    z = np.full((192, 256), metres, "<f4")
    trust = np.full((192, 256), 2, np.uint8)
    trust[:96, :128] = 0

    def pack(kind: int, shuffle: int, raw: bytes) -> bytes:
        body = zlib.compressobj(wbits=-15)
        head = struct.pack("<4sBBBBHH", b"HXDP", 1, kind, shuffle, 0, 256, 192)
        return head + body.compress(raw) + body.flush()

    shuffled = np.frombuffer(z.tobytes(), np.uint8).reshape(-1, 4).T.tobytes()
    return {
        f"depth_{index:08d}.f32z": pack(1, 1, shuffled),
        f"depth_{index:08d}.u8z": pack(2, 0, trust.tobytes()),
    }


def photo(index: int, **change: Any) -> dict[str, bytes]:
    out = io.BytesIO()
    noise = np.random.default_rng(index).integers(0, 255, (H // 8, W // 8, 3), np.uint8)
    Image.fromarray(noise).resize((W, H)).save(out, "JPEG", quality=90)
    jpeg = out.getvalue()
    frame = {
        "index": index,
        "timestamp": 1.5,
        # One metre along x, turned a quarter about the vertical. Row major.
        "transform": [0, 0, 1, 1, 0, 1, 0, 0, -1, 0, 0, 0, 0, 0, 0, 1],
        "intrinsics": [1440, 0, 960, 0, 1440, 720, 0, 0, 1],
        "imageWidth": W,
        "imageHeight": H,
        "trackingState": "normal",
        "depth": {
            "file": f"depth_{index:08d}.f32z",
            "confidence": f"depth_{index:08d}.u8z",
            "width": 256,
            "height": 192,
        },
    }
    meta = {"frame": {**frame, **change}, "sha256": hashlib.sha256(jpeg).hexdigest()}
    stem = f"photo_{index:08d}"
    return {stem + ".jpg": jpeg, stem + ".json": json.dumps(meta).encode()}


def send(
    client: TestClient, headers: dict[str, str], scan_id: str, files: dict[str, bytes]
) -> None:
    segments.DATA.update(files)
    try:
        upload(client, headers, scan_id, list(files))
    finally:
        for name in files:
            del segments.DATA[name]


def shown(client: TestClient, db: Session, scan_id: str) -> tuple[str, list[dict[str, Any]]]:
    row = db.get(SceneScan, UUID(scan_id))
    assert row is not None
    snapshot = client.get(f"{ROOT}/{row.scene_id}/snapshot", headers=segments_admin()).json()
    prefix = f"kf:{row.sensor_id}:p"
    return str(row.scene_id), [e for e in snapshot["elements"] if e["id"].startswith(prefix)]


def segments_admin() -> dict[str, str]:
    from tests.test_phone_app_access import ADMIN

    return dict(ADMIN)


@pytest.mark.parametrize("photo_first", [True, False])
def test_photo_and_depth_make_one_sharp_keyframe(
    api: TestClient, db: Session, _on: list[dict[str, Any]], photo_first: bool
) -> None:
    me = phone()
    scan_id = scan(api, me)
    row = db.get(SceneScan, UUID(scan_id))
    assert row is not None
    row.pose = [10.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0]
    db.commit()
    halves = [photo(3), {**planes(2), **planes(3)}]
    for part in halves if photo_first else halves[::-1]:
        assert not shown(api, db, scan_id)[1]
        send(api, me, scan_id, part)
    place, (element,) = shown(api, db, scan_id)
    assert element["class"] == "keyframe" and element["layer"] == "photo"
    # In the place, not in the scan's own frame.
    assert element["pose"][:3] == pytest.approx([11, 0, 0])
    data = api.get(
        f"{ROOT}/{place}/previews/{element['version']}", headers=segments_admin()
    ).content
    w, h = struct.unpack_from("<HH", data, 4)
    assert (w, h) == (160, 120)
    assert struct.unpack_from("<4f", data, 8) == pytest.approx((0.75, 1, 0.5, 0.5))
    grid = np.frombuffer(data, "<u2", w * h, 24).reshape(h, w)
    assert not grid[:60, :80].any() and (grid[60:] == 2000).all()
    jpeg = data[24 + 2 * w * h :]
    assert Image.open(io.BytesIO(jpeg)).size == (1600, 1200) and keyframes.marked(jpeg)
    # The camera looks along its own -Z, which this pose turns to the place's -X.
    view = View.read(element["pose"], data)
    assert view.surface[:, 0] == pytest.approx(np.full(len(view.surface), 9.0), abs=1e-3)
    assert [d["version"] for d in _on] == [element["version"]]
    assert _on[0]["element"]["id"] == element["id"] and _on[0]["element"]["class"] == "keyframe"
    # A second depth segment naming the frame again adds nothing.
    send(api, me, scan_id, planes(3))
    assert len(shown(api, db, scan_id)[1]) == 1 and len(_on) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"trackingState": "limited:excessiveMotion"},
        {"imageWidth": 640},
        {"transform": [0.0] * 16},
        {"intrinsics": [1, 0, 960, 0, 1440, 720, 0, 0, 1]},
    ],
)
def test_a_photo_that_does_not_fit_its_frame_is_left_out(
    api: TestClient, db: Session, change: dict[str, Any]
) -> None:
    me = phone()
    scan_id = scan(api, me)
    send(api, me, scan_id, planes(3))
    send(api, me, scan_id, photo(3, **change))
    assert not shown(api, db, scan_id)[1]


def test_nothing_is_published_while_the_place_is_undecided(api: TestClient, db: Session) -> None:
    me = phone()
    scan_id = scan(api, me)
    row = db.get(SceneScan, UUID(scan_id))
    assert row is not None
    row.result = "pending"
    db.commit()
    send(api, me, scan_id, planes(3))
    send(api, me, scan_id, photo(3))
    assert not shown(api, db, scan_id)[1]
