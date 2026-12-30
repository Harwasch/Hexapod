import numpy as np

from register.automatic import camera_mask, significant


def test_chance_test_needs_many_distinct_image_and_scene_locations():
    rng = np.random.default_rng(440)
    xy = rng.uniform([0, 0], [640, 360], (250, 2))
    xyz = rng.normal(size=(250, 3))
    keep = np.arange(250) < 38
    assert significant(xyz, xy, keep, 640 * 360)
    assert not significant(xyz, xy, np.arange(250) < 12, 640 * 360)
    assert not significant(xyz, xy * 0, keep, 640 * 360)
    assert not significant(xyz * 0, xy, keep, 640 * 360)


def test_tapo_mask_covers_both_graphics_at_preview_and_native_size():
    for height, width in ((360, 640), (1296, 2304)):
        image = np.zeros((height, width), np.uint8)
        assert camera_mask(image, False) is None
        mask = camera_mask(image, True)
        assert not mask[: height // 10, : width // 3].any()
        assert not mask[-height // 10 :, : width // 7].any()
        assert mask[height // 2, width // 2] == 255


def test_retrieval_can_find_a_photo_between_the_uniform_samples():
    from register.retrieval import describe, shortlist

    rng = np.random.default_rng(48)
    photos = {i: describe(rng.integers(0, 255, (360, 640), np.uint8)) for i in range(24)}
    query = rng.integers(0, 255, (360, 640), np.uint8)
    photos[7] = describe(query)
    assert 7 not in np.linspace(0, 23, 12, dtype=int)
    chosen = shortlist(photos, query)
    assert len(chosen) == 12 and chosen[0] == 7
    assert shortlist({}, query) == []


def test_pool_requires_distinct_camera_points_and_multiple_photos():
    from register.automatic import pooled

    rng = np.random.default_rng(1)
    group = (rng.normal(size=(10, 3)), rng.uniform([0, 0], [640, 360], (10, 2)))
    assert pooled([group, group]) is None
    more = (rng.normal(size=(11, 3)), rng.uniform([0, 0], [640, 360], (11, 2)))
    merged = pooled([group, more, more])
    assert merged and len(merged[0]) == 21


def test_learned_graph_and_external_tensors_must_both_be_verified(tmp_path):
    import pytest

    from register.xfeat import verified

    for name in ("xfeat_backbone.onnx", "xfeat_backbone.onnx.data"):
        (tmp_path / name).write_bytes(b"untrusted")
    with pytest.raises(ValueError):
        verified(tmp_path)


def test_learned_matching_requires_reciprocal_cosine_support():
    from register.xfeat import mutual

    assert mutual(np.eye(3), np.array([[1, 0.0, 0.0], [0.9, 0.4, 0.0], [0, 0, 0.7]])) == {0: 0}


def test_depth_support_excludes_thin_islands_warped_borders_and_holes():
    from register.surface import reliable

    z = np.full((60, 80), 3000, np.uint16)
    z[:, 28:31] = 0
    z[:, 29] = 3000
    z[32, 38] = 0
    z[:, -4:] = np.linspace(3100, 3900, 4)
    valid = reliable(z)
    assert valid[18, 18]
    assert not valid[:, 29].any()
    assert not valid[32, 39]
    assert not valid[:, -4:].any()


def test_wall_views_cover_high_corners_and_never_supply_patch_confirmation():
    from register.wall import mounts, renders
    from sim.tapo import baseline, scan_frames

    frames = scan_frames(baseline())
    poses = mounts(frames)
    assert len(poses) == 8
    assert all(2 <= p[1] <= 3 for p in poses)
    refs = renders(frames)
    assert refs and all(v.patches is None and np.isfinite(v.xyz).all() for v in refs)


def test_plausible_final_fit_requires_distinct_phone_support_and_monotone_lens():
    from register.automatic import corroborated, lens

    k = lens(275, 275, (640, 360))
    p = np.zeros(11)
    mask = np.ones(90, dtype=bool)
    group = np.repeat(np.arange(3), 30)
    centres = np.eye(3)
    assert corroborated(group, mask, centres, k, p, (640, 360))
    assert not corroborated(group, mask, centres * 0, k, p, (640, 360))
    assert not corroborated(group, group == 0, centres, k, p, (640, 360))
    p[7] = -0.35
    assert not corroborated(group, mask, centres, k, p, (640, 360))


async def test_worker_indexes_photos_from_removed_phones_but_excludes_fixed_cameras(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    from link import ms
    from register import worker
    from sim.tapo import baseline, scan_frames

    scene = baseline()
    frames = scan_frames(scene)
    rows = [
        {
            "class": "keyframe",
            "layer": "photo",
            "provenance": "observed",
            "evidenceRefs": ["phone"],
            "pose": f.pose,
            "version": i,
        }
        for i, f in enumerate(frames * 3)
    ]
    rows.append(dict(rows[0], version=100, evidenceRefs=["removed-phone"]))
    rows.append(dict(rows[0], version=101, evidenceRefs=["tap"]))
    rows.append(dict(rows[0], version=102, evidenceRefs=["wall"]))
    writer = MagicMock(request=AsyncMock(), elements=AsyncMock(return_value=rows))
    writer.scene = "local"
    blobs = [f.patch() for f in frames]

    def response(path):
        blob = blobs[int(path.split("/")[-1]) % 5]
        ctx = MagicMock()
        ctx.__aenter__.return_value = MagicMock(read=AsyncMock(return_value=blob))
        return ctx

    writer.http.get.side_effect = response
    seen = []

    def solve(views, *args, **kwargs):
        seen.append((len(views), kwargs["strategy"]))
        return {"registration": "lost", "method": "T2/radial", "reason": "Uncertain geometry"}

    monkeypatch.setattr(worker, "locate", solve)
    place = worker.Placement()
    roster = [
        {"id": "tap", "kind": "tapo"},
        {"id": "phone", "kind": "phone"},
        {"id": "wall", "kind": "RTSP", "calibration": {"method": "mesh/manual"}},
    ]
    await place.tick(writer, roster)
    place.offer("tap", frames[2].rgb, ms())
    await place.tick(writer, roster)
    assert set(place.photos.index) == {*range(15), 100}
    assert seen[0][0] == 12 and seen[0][1].tapo
    await place.tick(writer, roster[:1])
    assert set(place.photos.index) == {*range(15), 100}
    assert writer.http.get.call_count == 16
    rows.clear()
    await place.tick(writer, roster)
    assert not place.photos.index and not place.photos.ready


def test_temporal_rgb_endpoints_use_same_mask_as_luma():
    from register.automatic import Strategy, View, locate

    rng = np.random.default_rng(874)
    image = rng.integers(0, 255, (360, 640, 3), np.uint8)
    refs = [View(np.zeros((12, 3)), np.ones((12, 128), np.float32))]
    assert (
        locate(refs, image, temporal=(image,), strategy=Strategy(tapo=True))["registration"]
        == "lost"
    )


def test_worker_refuses_weak_position_precision_even_with_many_matches(monkeypatch):
    from register import adjust
    from register.automatic import lens

    rng = np.random.default_rng(11)
    xyz = rng.uniform([-2, -1, 2], [2, 1, 6], (100, 3))
    k = lens(275, 275, (640, 360))
    p = np.zeros(11)
    args = xyz, adjust.project(xyz, p, k), np.arange(len(xyz)) % 2, np.zeros((2, 3)), k, p, 10.0
    monkeypatch.setattr(np.linalg, "eigvalsh", lambda _: np.array([0, 0, 0.012**2]))
    assert adjust.bundle(*args) is not None
    assert adjust.bundle(*args, strict=True) is None
