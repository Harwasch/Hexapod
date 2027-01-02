import numpy as np

from tower_audit import cadence


def test_10hz_from_flight_segment_and_no_duplicate_after_gap():
    assert cadence(np.arange(761) / 30).tolist() == list(range(0, 761, 3))
    assert cadence(np.array([1.0, 1.11, 1.3])).tolist() == [0, 1, 2]
