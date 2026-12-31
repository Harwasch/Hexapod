"""No synthetic depth behind a wall, or projection from an untrusted pose."""

import numpy as np
import pytest

from preview import registered

camera = [2, 0, 0, 0, 0, 0, 1]


def test_nearest_observed_surface_in_front():
    hits = np.array([[2, 0, -1], [2, 0, -4], [2, 0, 0], [2, 0, 1], [400, 400, -4]])
    depth = registered(camera, hits)
    assert depth.shape == (54, 96)
    assert np.count_nonzero(depth) == 1
    assert depth[27, 48] == 1
    assert np.array_equal(depth, registered(camera, hits[::-1]))


@pytest.mark.parametrize("bad", [0.0, 10.0, np.nan, np.inf])
def test_invalid_orientation(bad):
    with pytest.raises(ValueError):
        registered(camera[:-1] + [bad], np.array([[2, 0, -1]]))
