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


def test_board_upload_and_receipt_share_the_spin_origin():
    from preview import place_area, place_pose, receipt_for_survey

    origin = [20, 32.5]
    pose = [21, 1.9, 32, 0, 0, 0, 1]
    area = {"id": "barn", "outline": [[21, 32], [20, 32], [20, 31.7]]}
    picture = place_pose(pose, origin)
    assert picture == [1, 1.9, -0.5, 0, 0, 0, 1]
    shown = place_area(area, origin)
    assert shown["outline"][0] == [picture[0], picture[2]]
    receipt = {"shown": shown, "leg": 1}
    assert receipt_for_survey(receipt, area, origin) == {"shown": area, "leg": 1}
    with pytest.raises(ValueError):
        receipt_for_survey(receipt, area, [0, 0])
    shown["outline"][0][0] += 1e-12
    with pytest.raises(ValueError):
        receipt_for_survey(receipt, area, origin)
