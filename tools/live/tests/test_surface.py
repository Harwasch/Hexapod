import cv2
import numpy as np

from buildup.geometry import Frame
from register.adjust import linearize, project
from register.automatic import lens, locate, reference
from register.mesh import axes
from register.surface import Patches, tangents
from sim.holdout import capture, layout, mounts
from sim.room import look
from sim.tapo import baseline, scan_frames


def test_tangent_uses_pixel_centres_and_does_not_average_across_silhouette():
    y, x = np.mgrid[:9, :14]
    z = np.rint(1000 / (0.3 + x * 0.004 - y * 0.002))
    z[:, 7:] = 1000
    pose = np.array(look((0.4, 2.1, 2.5)))
    frame = Frame(
        "phone", 0, pose, np.array([0.8, 1, 0.5, 0.5]), z, np.zeros((90, 140, 3), np.uint8)
    )
    points = np.array([[66, 44], [74, 44]])
    xyz = tangents(frame, points)
    rays = (xyz - pose[:3]) @ axes(pose)
    assert np.allclose(rays[1, :, 2], 1)
    pixel = points[0] + np.array([[0, 0], [1, 0], [0, 1]])
    u, v = ((pixel + 0.5) / 10 - 0.5).T
    assert np.allclose(rays[0, :, 2], 1 / (0.3 + u * 0.004 - v * 0.002), atol=0.001)


def test_patch_match_ignores_gain_offset_and_excludes_markers_on_either_side():
    luma = np.random.default_rng(36).integers(10, 155, (100, 100), np.uint8)
    image = cv2.convertScaleAbs(np.roll(luma, 2, axis=0), alpha=1.25, beta=16)
    xy = np.array([[50, 50]])
    projected = xy + np.array([[[0, 0], [1, 0], [0, 1]]])
    patches = Patches(luma, xy, np.ones((1, 3, 3)), np.zeros(3), None)
    _, uv = patches.align(projected, image, None)
    assert np.allclose(uv, [[50, 52]], atol=0.1)
    mask = np.full_like(luma, 255)
    mask[50, 50] = 0
    assert not len(patches.align(projected, image, mask)[0])
    patches.allowed = mask
    assert not len(patches.align(projected, image, None)[0])


def test_joint_camera_jacobian():
    xyz = np.random.default_rng(387).normal(size=(12, 3))
    k = lens(420, 480, (640, 360))
    p = np.array([0.05, 0.1, -0.12, 1, -1, 6, -0.03, -0.11, 0.02, 9, -4])
    _, jacobian = linearize(xyz, p, k)
    eps = 1e-6
    for col, delta in enumerate(np.eye(len(p)) * eps):
        numeric = (project(xyz, p + delta, k) - project(xyz, p - delta, k)) / (2 * eps)
        np.testing.assert_allclose(jacobian[:, col], numeric.ravel(), atol=1e-5)


def test_sparse_false_pose_on_low_texture_does_not_escape_the_worker():
    # Development case with few usable depth patches and a convincing but
    # incorrect sparse estimate. A converged accurate solve is also acceptable.
    from sim.holdout import score

    room = 4002
    scene = baseline(room, boxes=layout(room))
    for face in scene.texture[: 5 * 256].reshape(5, 256, 256, 3):
        face[:] = face.mean(axis=(0, 1))
    mount = next(m for m in mounts(room) if m.focal == 700 and m.side == -1)
    refs = [v for f in scan_frames(scene, seed=room + 1) if (v := reference(f))]
    image, endpoints = capture(scene, mount, False)
    result = locate(refs, image, temporal=endpoints)
    assert (
        result["registration"] == "lost" and result["reason"] and not result["quality"]
    ) or score(mount, result).within(2, 0.5)
