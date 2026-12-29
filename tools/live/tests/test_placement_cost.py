from unittest.mock import AsyncMock, MagicMock

import numpy as np


def fake_writer(count):
    rows = [
        {
            "version": i,
            "class": "keyframe",
            "layer": "photo",
            "provenance": "observed",
            "evidenceRefs": ["phone"],
        }
        for i in range(count)
    ]
    writer = MagicMock(request=AsyncMock(), elements=AsyncMock(return_value=rows), scene="scene")

    def response(path):
        ctx = MagicMock()
        ctx.__aenter__.return_value = MagicMock(
            read=AsyncMock(return_value=path.split("/")[-1].encode())
        )
        return ctx

    writer.http.get.side_effect = response
    return writer, rows


async def test_placement_keeps_phone_photos_and_skips_estimated_browser_frames(monkeypatch):
    from register import photos, worker

    writer, rows = fake_writer(92)
    for i, row in enumerate(rows):
        sensor = "phone" if i < 61 else "removed"
        suffix = "start0" if i in (0, 61) else f"p{i:08d}"
        row.update(id=f"kf:{sensor}:{suffix}", evidenceRefs=[sensor, f"scan-{sensor}"])
    rows.append(dict(rows[0], id="kf:fixed:1", version=92, evidenceRefs=["fixed"]))
    rows.append(
        dict(
            rows[0],
            id="kf:browser:2",
            version=93,
            provenance="inferred",
            evidenceRefs=["browser", "estimated:true"],
        )
    )
    roster = [
        {"kind": "phone", "id": "phone"},
        {"kind": "browser", "id": "browser"},
        {"kind": "tapo", "id": "fixed"},
    ]
    monkeypatch.setattr(photos, "unpack", lambda row, data: MagicMock(rgb=data))
    monkeypatch.setattr(photos, "describe", lambda rgb: np.ones((1, 32), np.uint8))
    place = worker.Placement()
    for _ in range(8):
        await place.tick(writer, roster)
    assert set(place.photos.index) == set(range(92))
    assert writer.http.get.call_count == 92


async def test_placement_requires_observed_provenance_and_no_estimate_marker():
    from register.photos import PhotoCache

    writer, rows = fake_writer(4)
    rows[1]["provenance"] = "inferred"
    rows[2]["evidenceRefs"].extend(["scan", "estimated:true"])
    del rows[3]["provenance"]
    cache = PhotoCache()
    await cache.scan(writer, excluded=set(), rank=False)
    assert set(cache.rows) == {0}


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
        await cache.scan(writer, excluded=set(), rank=True)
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
    await cache.scan(writer, excluded=set(), rank=True)
    assert indexed == list(range(43))
    assert 0 not in cache.index
    assert (0, True) not in cache.ready
    await cache.scan(writer, excluded={"phone"}, rank=True)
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
    await cache.scan(writer, excluded=set(), rank=True)
    spy = MagicMock(wraps=automatic.sift)
    monkeypatch.setattr(automatic, "sift", spy)
    for robust, target in zip((True, False), expected, strict=True):
        result = await cache.view(writer, 0, robust)
        assert np.array_equal(result.descriptors, target.descriptors)
        assert np.array_equal(result.xyz, target.xyz)
        assert np.array_equal(result.patches.world, target.patches.world)
    assert spy.call_count == 1


async def test_failures_back_off_independently_and_success_clears_history(monkeypatch):
    import asyncio

    from link import ms
    from register import worker

    clock = [0.0]
    monkeypatch.setattr(asyncio.get_running_loop(), "time", lambda: clock[0])
    writer, _ = fake_writer(0)
    place = worker.Placement()
    roster = [{"kind": "tapo", "id": sid} for sid in ("first", "second")]
    await place.tick(writer, roster)
    calls = []
    stable = np.zeros((180, 320), np.uint8)
    began = ms()

    def solve(refs, image, *args, **kwargs):
        calls.append((clock[0], int(image[100, 100])))
        success = image[100, 100] or clock[0] == 180
        return {
            "registration": "registered" if success else "lost",
            "method": "T2/radial",
            "reason": None if success else "Uncertain geometry",
        }

    monkeypatch.setattr(worker, "locate", solve)

    for i, now in enumerate((0, 4, 59, 60, 64, 179, 180, 181, 184, 241)):
        clock[0] = float(now)
        for j, sensor in enumerate(roster):
            place.offer(sensor["id"], stable + j, began + i)
        await place.tick(writer, roster)
    assert [t for t, v in calls if not v] == [0, 60, 180, 181, 241]
    assert len([t for t, v in calls if v]) == 10
    assert place.attempts.qsize() == len(calls)
    for n in range(9):
        clock[0] += 1000
        place.offer("first", stable, began + 11 + n)
        await place.tick(writer, roster)
    assert place.retry["first"].delay == 900
    place.leave("first")
    assert "first" not in place.retry


async def test_only_new_scan_or_changed_view_wakes_failed_camera(monkeypatch):
    from link import ms
    from register import photos, worker

    place = worker.Placement()
    roster = [{"id": "tap", "kind": "tapo"}, {"id": "phone", "kind": "phone"}]
    writer, rows = fake_writer(1)
    monkeypatch.setattr(photos, "unpack", MagicMock(side_effect=ValueError))
    await place.tick(writer, roster)
    still = np.zeros((180, 320), np.uint8)
    t = ms()
    place.offer("tap", still, t)
    await place.tick(writer, roster)
    # A transport gap resets the burst, but the view did not change.
    place.offer("tap", still, t + 1500)
    await place.tick(writer, roster)
    assert place.attempts.qsize() == 1
    rows[0]["version"] += 1
    await place.tick(writer, roster)
    assert place.attempts.qsize() == 2
    rows.append(dict(rows[0], version=3, layer="mesh"))
    place.offer("tap", still, t + 1510)
    await place.tick(writer, roster)
    assert place.attempts.qsize() == 2
    place.offer("tap", still + 150, t + 1520)
    await place.tick(writer, roster)
    assert place.attempts.qsize() == 3
    assert place.retry["tap"].delay == 60
    rows.clear()
    place.offer("tap", still + 150, t + 1530)
    await place.tick(writer, roster)
    assert place.attempts.qsize() == 4
    await place.tick(writer, [])
    assert not place.retry


async def test_owner_request_and_forced_mount_wake_stuck_camera_once():
    from link import ms
    from register.worker import Placement

    place = Placement()
    writer, _ = fake_writer(0)
    camera = {"id": "fixed", "kind": "tapo"}
    await place.tick(writer, [camera])
    still = np.zeros((180, 320), np.uint8)
    now = ms()
    place.offer("fixed", still, now)
    await place.tick(writer, [camera])
    assert place.attempts.qsize() == 1
    camera["calibration"] = {"version": 2, "method": "T2/retry", "registration": "lost"}
    place.offer("fixed", still, now + 10)
    await place.tick(writer, [camera])
    assert place.attempts.qsize() == 2
    assert writer.request.call_args.args[0].endswith("expectedVersion=2")
    camera["calibration"] = dict(writer.request.call_args.args[1], version=3)
    place.offer("fixed", still, now + 20)
    await place.tick(writer, [camera])
    assert place.attempts.qsize() == 2
    place.budget("fixed", False)
    place.budget("fixed", True)
    await place.tick(writer, [camera])
    place.offer("fixed", still, now + 30)
    await place.tick(writer, [camera])
    assert place.attempts.qsize() == 3
    camera["calibration"] = {"version": 4, "method": "manual", "registration": "registered"}
    place.offer("fixed", still, now + 40)
    await place.tick(writer, [camera])
    assert place.attempts.qsize() == 3
