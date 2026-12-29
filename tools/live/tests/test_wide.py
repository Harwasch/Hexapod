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
