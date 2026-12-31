import numpy as np

from sim.placement import cases, overlay


def test_public_split_and_overlay():
    held = cases()
    assert len(set(held)) == len(held) == 31
    for scale in (1, 3):
        image = np.zeros((360 * scale, 640 * scale, 3), np.uint8)
        overlay(image, 0)
        assert image[: 40 * scale, : 240 * scale].any()
        assert image[320 * scale :, : 80 * scale].any()
        assert not image[40 * scale : 320 * scale].any()


def test_fresh_rooms_and_negative_controls_do_not_reuse_development_images():
    from sim.placement import final_cases

    final = final_cases()
    assert len(set(final)) == len(final) == 24
    assert len([name for name in final if "!" in name]) == 4
    assert all(name.split("!")[-1] not in cases() for name in final)
