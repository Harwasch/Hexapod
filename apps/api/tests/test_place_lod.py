import base64
import io
import struct
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.services import place_lod
from tests.test_places import ROOT, observation, start
from tests.test_places import rooms as rooms


def grid_packet(anchor: int, n: int, offset: float) -> bytes:
    """An n x n vertex sheet: 2 (n - 1)^2 triangles at 1 cm spacing."""
    ys, xs = np.mgrid[0:n, 0:n]
    xyz = np.column_stack((xs.ravel() * 0.01 + offset, np.zeros(n * n), ys.ravel() * 0.01))
    tris = []
    for j in range(n - 1):
        for i in range(n - 1):
            a = j * n + i
            tris += [a, a + 1, a + n, a + 1, a + n + 1, a + n]
    head = struct.pack("<BBQIIHH", 1, 1, 0, anchor, 0x808080, n * n, len(tris))
    return head + xyz.astype("<f4").tobytes() + np.array(tris, "<u2").tobytes()


def chunk(rooms: TestClient, place: str, sensor: str, anchor: int, blob: bytes) -> None:
    body: dict[str, Any] = {
        "op": "upsert",
        "expectedVersion": 0,
        "previewBase64": base64.b64encode(blob).decode(),
        "element": {
            "id": f"mesh:{sensor}:{anchor}",
            "class": "chunk",
            "layer": "mesh",
            "pose": [0, 0, 0, 0, 0, 0, 1],
            "bounds": [0, 0, 0, 1, 1, 1],
            "provenance": "observed",
            "evidenceRefs": [sensor],
        },
    }
    assert rooms.post(f"{ROOT}/{place}/versions", json=body).status_code == 200


def triangles(body: bytes) -> int:
    total, at = 0, 0
    while at < len(body):
        n, count = struct.unpack_from("<HH", body, at + 18)
        total += count // 3
        at += 22 + 12 * n + 2 * count
    assert at == len(body)
    return total


def test_lod_serves_a_coarse_whole_place_first(rooms: TestClient) -> None:
    _, place = start(rooms, [observation()])
    sensor = rooms.get(f"{ROOT}/{place}/snapshot").json()["scans"][0]["sensorId"]
    # 4 chunks x 2 x 99^2 = 78k triangles. A v1 packet holds at most 21845.
    for anchor in range(4):
        chunk(rooms, place, sensor, anchor, grid_packet(anchor, 100, anchor * 2.0))
    manifest = rooms.get(f"{ROOT}/{place}/lod").json()
    assert manifest["photoMax"] == 320
    levels = {m["level"]: m for m in manifest["mesh"]}
    assert levels[0]["triangles"] <= 50_000 < levels[1]["triangles"] == 4 * 2 * 99**2
    for index, entry in levels.items():
        body = rooms.get(f"{ROOT}/{place}{entry['path']}")
        assert body.status_code == 200
        assert triangles(body.content) == entry["triangles"], index
    assert rooms.get(f"{ROOT}/{place}/lod/mesh/7").status_code == 404
    assert rooms.get(f"/api/v1/places/{place}/lod").json() == manifest


def test_cold_manifest_builds_only_the_coarse_level(
    rooms: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, place = start(rooms, [observation()])
    sensor = rooms.get(f"{ROOT}/{place}/snapshot").json()["scans"][0]["sensorId"]
    for anchor in range(4):
        chunk(rooms, place, sensor, anchor, grid_packet(anchor, 100, anchor * 2.0))
    place_lod._cache.clear()
    packed: list[int] = []
    real = place_lod.packets

    def spy(parts: list[place_lod.Chunk]) -> bytes:
        packed.append(sum(len(p[3]) for p in parts))
        return real(parts)

    monkeypatch.setattr(place_lod, "packets", spy)
    manifest = rooms.get(f"{ROOT}/{place}/lod").json()
    levels = {m["level"]: m["triangles"] for m in manifest["mesh"]}
    # Only the coarse level was packed. The full one is counted, not built.
    assert packed == [levels[0]] and levels[1] == 4 * 2 * 99**2
    body = rooms.get(f"{ROOT}/{place}/lod/mesh/1").content
    assert packed[1:] == [levels[1]] and triangles(body) == levels[1]
    # Warm: neither level is rebuilt.
    assert rooms.get(f"{ROOT}/{place}/lod").json() == manifest
    rooms.get(f"{ROOT}/{place}/lod/mesh/0")
    assert len(packed) == 2


def test_small_photo_keeps_the_keyframe_layout(rooms: TestClient) -> None:
    _, place = start(rooms, [observation()])
    (frame,) = rooms.get(f"{ROOT}/{place}/snapshot").json()["elements"]
    full = rooms.get(f"{ROOT}/{place}/previews/{frame['version']}").content
    small = rooms.get(f"{ROOT}/{place}/previews/{frame['version']}", params={"max": 320}).content
    head = 24 + 2 * 80 * 60
    assert small[:head] == full[:head] and len(small) < len(full)
    with Image.open(io.BytesIO(small[head:])) as image:
        assert max(image.size) == 320
    assert place_lod.small_keyframe(b"not a keyframe", 64) == b"not a keyframe"


def test_deleted_places_are_listed_for_restore(rooms: TestClient) -> None:
    _, place = start(rooms, [observation()])
    scan = rooms.get(f"{ROOT}/{place}/snapshot").json()["scans"][0]["id"]
    assert rooms.post(f"{ROOT}/phone/{scan}/stop").status_code == 200
    assert rooms.delete(f"{ROOT}/{place}/scans/{scan}").status_code == 204
    assert rooms.post(f"{ROOT}/{place}/scans/{scan}/restore").status_code == 200
    assert rooms.delete(f"{ROOT}/{place}").status_code == 204
    (row,) = rooms.get(ROOT, params={"deleted": "true"}).json()
    assert row["id"] == place and row["deletedAt"] and row["restoreUntil"] > row["deletedAt"]
    assert rooms.get(ROOT).json() == []
    assert rooms.post(f"{ROOT}/{place}/restore").status_code == 200
    restored: Any = rooms.get(ROOT).json()
    assert [r["id"] for r in restored] == [place] and restored[0]["deletedAt"] is None


def test_every_element_carries_server_receipt_and_device_time(rooms: TestClient) -> None:
    import time

    _, place = start(rooms, [observation()])
    before = int(time.time() * 1000)
    body: dict[str, Any] = {
        "op": "upsert",
        "element": {
            "id": "panel",
            "class": "wall",
            "layer": "tiles",
            "pose": [0, 0, 0, 0, 0, 0, 1],
            "bounds": [0, 0, 0, 1, 1, 1],
            "provenance": "observed",
            "evidenceRefs": ["phone:15"],
            "deviceMs": 15,
        },
    }
    assert rooms.post(f"{ROOT}/{place}/versions", json=body).status_code == 200
    stamped = {"id": "stamped", "receivedMs": 1234}
    stamped_body = {**body, "element": {**body["element"], **stamped}}
    assert rooms.post(f"{ROOT}/{place}/versions", json=stamped_body).status_code == 200
    rows = {e["id"]: e for e in rooms.get(f"{ROOT}/{place}/snapshot").json()["elements"]}
    assert rows["panel"]["deviceMs"] == 15
    assert before <= rows["panel"]["receivedMs"] <= int(time.time() * 1000)
    assert rows["stamped"]["receivedMs"] == 1234
    # The validity clock is unchanged by the new fields.
    assert rows["panel"]["createdAt"] and rows["panel"]["supersededAt"] is None


def test_cached_level_tracks_visibility_even_without_a_new_revision(monkeypatch: Any) -> None:
    from unittest.mock import MagicMock
    from uuid import uuid4

    from app.models.base import utcnow
    from app.models.scene import ScenePreview

    db = MagicMock()
    scene_id = uuid4()
    row = MagicMock(layer="mesh", class_name="chunk", version=1, pose=[0, 0, 0, 0, 0, 0, 1])
    blob = ScenePreview(version=1, content=grid_packet(1, 2, 0))
    db.scalars.return_value = [blob]
    monkeypatch.setattr(place_lod, "visible_elements", MagicMock(side_effect=[[row], [], [row]]))
    for expected in (2, 0, 2):
        assert place_lod.levels(db, scene_id, range(1), utcnow())[0][0] == expected
