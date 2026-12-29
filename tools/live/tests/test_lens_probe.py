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


def test_fixed_lens_derivative_and_focal_limits() -> None:
    from sim.lens_probe import Optics
    from sim.tum_audit import CROP, D

    points = np.array([[0.5, 0.3, 2.0], [-0.7, 0.5, 2.0]])
    p = np.zeros(11)
    fixed = Optics(CROP, D, "fixed")
    _, jac = fixed.linearize(points, p, CROP)
    assert not jac[:, 6:].any()
    band = Optics(CROP, D, "band")
    uv, jac = band.linearize(points, p, CROP)
    p[6] = 1e-6
    np.testing.assert_allclose(
        jac[:, 6], ((band.project(points, p, CROP) - uv) / 1e-6).ravel(), rtol=1e-5
    )
    assert not jac[:, 7:].any()
    assert band.inside(np.log(1.02)) and not band.inside(np.log(0.96))


def test_wall_reproduces_strong_but_clipped_coarse_consensus() -> None:
    from sim.lens_probe import wall_trial

    result = wall_trial("free")
    assert result["gate"] == "refineLens"
    assert all(36 <= n <= 46 for n in result["coarse"][:3])
    assert 55 <= result["coarse"][3] <= 70
    assert result["clips"] == 8
    assert not result["accepted"]


def test_held_wall_does_not_turn_clipping_into_a_false_placement() -> None:
    from sim.lens_probe import wall_trial

    for mode in ("range", "fixed", "band"):
        result = wall_trial(mode)
        assert not result["accepted"]
        assert result["pool"]
        if mode == "fixed":
            assert result["fx"] == 287
            assert result["pool"][0][1] > 4
            assert result["pool"][0][2] < 0.0025
        if mode == "band":
            assert 287 * 0.97 <= result["fx"] <= 287 * 1.03


def test_nominal_control_changes_pose_without_changing_local_points() -> None:
    from register.automatic import View
    from sim.tum_audit import calibrated

    old = np.array([0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0])
    pose = np.array([1.0, 2.0, 3.0, 1.0, 0.0, 0.0, 0.0])
    xyz = np.array([[0.1, 0.0, 3.0]])
    view = View(xyz, np.empty((1, 0)))
    updated = calibrated(view, old, pose, nominal=True)
    np.testing.assert_allclose(updated.xyz, xyz + pose[:3])
