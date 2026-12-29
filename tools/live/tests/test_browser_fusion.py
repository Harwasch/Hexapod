import numpy as np

from vision.fusion import Fusion


def test_reprojection_respects_motion_and_gaps() -> None:
    f = Fusion()
    a = np.eye(4)
    b = a.copy()
    b[2, 3] = 0.2
    k = np.array([0.7, 1.2, 0.5, 0.5])
    z = np.full((60, 80), 2.0, np.float32)
    f.add(a, k, z)
    result = f.add(b, k, z + 0.24)
    # Same wall now 20 cm farther, not simply the mean of two depth images.
    assert 2.19 < result[30, 40] < 2.24
    # Seen through two older views: unsupported foreground is not a new sheet.
    assert f.add(b, k, z - 0.5)[30, 40] == 0
    b[0, 3] = 20
    assert f.add(b, k, z - 0.5)[30, 40] == 1.5


def test_reject_depth_edges_without_spreading_invalid_pixels() -> None:
    a = np.ones((60, 80), np.float32)
    a[:, 40:] = 3
    a[5, 5] = np.nan
    d = Fusion().add(np.eye(4), np.array([0.7, 1.2, 0.5, 0.5]), a)
    assert not d[:, 39:41].any()
    assert d[5, 5] == 0 and d[30, 35] == 1 and d[30, 45] == 3
