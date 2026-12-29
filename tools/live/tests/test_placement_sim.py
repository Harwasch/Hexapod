import numpy as np

from sim.placement import cases, overlay


def test_public_split_and_overlay():
    held = cases(False)
    assert len(set(held)) == len(held) == 31
    assert not set(cases(True)).intersection(held)
    for scale in (1, 3):
        image = np.zeros((360 * scale, 640 * scale, 3), np.uint8)
        overlay(image, 0)
        assert image[: 40 * scale, : 240 * scale].any()
        assert image[320 * scale :, : 80 * scale].any()
        assert not image[40 * scale : 320 * scale].any()
