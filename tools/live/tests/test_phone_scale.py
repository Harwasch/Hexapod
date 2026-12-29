import numpy as np

from register.xfeat import WideXFeat, to_native


def test_phone_keypoints_use_pixel_centres_after_resizing():
    xy = np.array([[0, 1], [1, 2], [10, 4]], float)
    assert np.array_equal(to_native(xy, (960, 540), (480, 270)), xy * 2 + 0.5)


def test_reduce_only_high_resolution_phone_and_exclude_unsupported_depth():
    class Probe(WideXFeat):
        def __init__(self):
            pass

        def __call__(self, luma, mask):
            assert luma.shape == mask.shape
            y, x = np.nonzero(mask)
            return np.c_[x, y], np.zeros((len(x), 64))

    for size, n in [((540, 960), 2), ((480, 640), 1)]:
        mask = np.zeros(size, np.uint8)
        mask[4:8, 8:12] = 255
        xy, _ = Probe().phone(np.zeros(size, np.uint8), mask)
        assert len(xy) == 16 // n**2
        assert np.all(mask[xy[:, 1].astype(int), xy[:, 0].astype(int)])
