import numpy as np

from vision.depth_filter import DepthFilter


def test_reprojection_respects_motion_and_gaps() -> None:
    f = DepthFilter()
    a = np.eye(4)
    b = a.copy()
    b[2, 3] = 0.2
    k = np.array([0.7, 1.2, 0.5, 0.5])
    z = np.full((60, 80), 2.0, np.float32)
    f.clean(a, k, z)
    current = z + 0.24
    # Agreement with the earlier wall must leave this frame's own depths unaltered.
    assert np.array_equal(f.clean(b, k, current), current)
    # Seen through two older views: unsupported foreground is not a new sheet.
    assert f.clean(b, k, z - 0.5)[30, 40] == 0
    b[0, 3] = 20
    assert f.clean(b, k, z - 0.5)[30, 40] == 1.5


def test_reject_depth_edges_without_spreading_invalid_pixels() -> None:
    a = np.ones((60, 80), np.float32)
    a[:, 40:] = 3
    a[5, 5] = np.nan
    d = DepthFilter().clean(np.eye(4), np.array([0.7, 1.2, 0.5, 0.5]), a)
    assert not d[:, 39:41].any()
    assert d[5, 5] == 0 and d[30, 35] == 1 and d[30, 45] == 3


def test_only_rejects_and_never_fills_from_history() -> None:
    f = DepthFilter()
    pose = np.eye(4)
    k = np.array([1.2, 0.7, 0.5, 0.5])
    previous = np.full((80, 60), 2, np.float32)
    f.clean(pose, k, previous)
    f.clean(pose, k, previous)
    current = previous.copy()
    current[:35] = 1.2
    current[50:60] = 2.03
    current[70, 30] = 0
    before = current.copy()
    result = f.clean(pose, k, current)
    assert np.array_equal(current, before)
    assert np.all((result == 0) | (result == before))
    assert not result[:35].any()
    assert result[55, 30] == before[55, 30]
    assert result[70, 30] == 0
