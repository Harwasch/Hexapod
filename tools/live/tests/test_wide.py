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
