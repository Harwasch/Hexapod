import cv2
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from register.mesh import axes
from sim.tum_audit import at, lift_registered, project_rgb


def test_rgb_time_interpolates_camera_to_world_and_skips_tracking_holes() -> None:
    quats = Rotation.from_euler("z", [[0], [30], [60]], degrees=True).as_quat()
    gt = np.c_[[0, 0.01, 0.12], [1, 1.01, 2], np.zeros((3, 2)), quats]
    pose = at(gt, 0.005)
    assert pose is not None
    np.testing.assert_allclose(pose[:3], [1.005, 0, 0])
    np.testing.assert_allclose(
        axes(pose), Rotation.from_euler("z", 15, degrees=True).as_matrix(), atol=1e-12
    )
    assert at(gt, 0.07) is None
    assert at(gt, -0.01) is None


def test_registered_depth_stays_axial_and_crop_preserves_distortion() -> None:
    pose = np.array([1.0, 2.0, 3.0, 1.0, 0.0, 0.0, 0.0])
    xyz = np.array([[0.0, 0.0, 2.0], [0.6, 0.3, 1.5]])
    uv = cv2.projectPoints(
        xyz,
        np.zeros(3),
        np.zeros(3),
        np.array([[517.3, 0, 318.6], [0, 516.5, 255.3], [0, 0, 1]]),
        np.array([0.2624, -0.9531, -0.0054, 0.0026, 1.1633]),
    )[0][:, 0]
    world = lift_registered(uv, xyz[:, 2], pose)
    np.testing.assert_allclose(world, xyz + pose[:3], atol=1e-6)
    np.testing.assert_allclose(project_rgb(world, pose), uv - [0, 60], atol=1e-4)
