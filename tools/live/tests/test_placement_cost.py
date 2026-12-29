from unittest.mock import AsyncMock, MagicMock

import numpy as np


def fake_writer(count):
    rows = [
        {"version": i, "class": "keyframe", "layer": "photo", "evidenceRefs": ["phone"]}
        for i in range(count)
    ]
    writer = MagicMock(request=AsyncMock(return_value=rows), scene="scene")

    def response(path):
        ctx = MagicMock()
        ctx.__aenter__.return_value = MagicMock(
            read=AsyncMock(return_value=path.split("/")[-1].encode())
        )
        return ctx

    writer.http.get.side_effect = response
    return writer, rows


async def test_only_shortlisted_photos_are_prepared_and_features_survive_eviction(monkeypatch):
    from register import photos
    from register.automatic import View
    from register.surface import Patches

    writer, rows = fake_writer(42)
    indexed, prepared = [], []

    def unpack(row, data):
        assert row["version"] == int(data)
        return MagicMock(rgb=np.full((12, 12, 3), int(data), np.uint8))

    def describe(rgb):
        indexed.append(int(rgb[0, 0, 0]))
        return np.ones((2, 32), np.uint8)

    def reference(frame, *, robust_depth, cached):
        value = int(frame.rgb[0, 0, 0])
        prepared.append((value, robust_depth))
        if value == 39:
            return None
        patch = Patches(frame.rgb[:, :, 0], np.eye(2), np.eye(3), np.zeros(3), None)
        return View(np.eye(3), np.full((3, 128), value, np.float32), patch)

    monkeypatch.setattr(photos, "unpack", unpack)
    monkeypatch.setattr(photos, "describe", describe)
    monkeypatch.setattr(photos, "reference", reference)
    cache = photos.PhotoCache()
    for _ in range(4):
        await cache.scan(writer, {"phone"}, rank=True)
    assert indexed == list(range(42))
    assert prepared == []
    assert writer.http.get.call_count == 42
    for i in range(40):
        await cache.view(writer, i, True)
    assert len(cache.ready) <= 36
    assert await cache.view(writer, 39, True) is None
    restored = await cache.view(writer, 0, True)
    assert restored.patches.luma.shape == (12, 12)
    assert restored.descriptors.dtype == np.float32
    assert prepared == [(i, True) for i in range(40)]
    assert writer.http.get.call_count == 43
    rows.pop(0)
    rows.append(dict(rows[0], version=42))
    await cache.scan(writer, {"phone"}, rank=True)
    assert indexed == list(range(43))
    assert 0 not in cache.index
    assert (0, True) not in cache.ready
    await cache.scan(writer, set(), rank=True)
    assert not cache.ready and not cache.cold and not cache.index and not cache.pending


async def test_mixed_camera_types_share_sift_without_changing_either_depth_mask(monkeypatch):
    from buildup.geometry import Frame
    from register import automatic, photos

    rng = np.random.default_rng(44)
    frame = Frame(
        "phone",
        1,
        np.array([0, 0, 0, 0, 0, 0, 1.0]),
        np.array([0.8, 1.0, 0.5, 0.5]),
        np.full((120, 160), 2000, np.uint16),
        rng.integers(0, 256, (360, 640, 3), np.uint8),
    )
    frame.depth[55:65, :] = 0
    expected = [automatic.reference(frame, robust_depth=r) for r in (True, False)]
    writer, _ = fake_writer(1)
    monkeypatch.setattr(photos, "unpack", lambda *args: frame)
    cache = photos.PhotoCache()
    await cache.scan(writer, {"phone"}, rank=True)
    spy = MagicMock(wraps=automatic.sift)
    monkeypatch.setattr(automatic, "sift", spy)
    for robust, target in zip((True, False), expected, strict=True):
        result = await cache.view(writer, 0, robust)
        assert np.array_equal(result.descriptors, target.descriptors)
        assert np.array_equal(result.xyz, target.xyz)
        assert np.array_equal(result.patches.world, target.patches.world)
    assert spy.call_count == 1
