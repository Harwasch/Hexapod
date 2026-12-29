import numpy as np

from buildup.geometry import Frame
from sim.real_pairs import agreement, overlap, visible


def test_overlap_counts_observed_surface_only_and_separates_obstructions():
    k = np.array([525 / 640, 525 / 480, 0.5, 0.5])
    pose = np.array([0, 0, 0, 0, 0, 0, 1.0])
    rgb = np.zeros((480, 640, 3), np.uint8)
    depth = np.full((120, 160), 2000, np.uint16)
    frame = Frame("scan", 1, pose, k, depth, rgb)
    xyz = visible(pose, depth)
    full, errors = overlap([frame], xyz)
    assert full == 1 and np.max(errors) == 0
    depth[:, :80] = 1000
    assert overlap([frame], xyz)[0] == 0.5
    depth[:, 80:] = 0
    assert overlap([frame], xyz)[0] == 0
    pose2 = pose.copy()
    pose2[2] = -4
    assert overlap([Frame("scan", 2, pose2, k, depth, rgb)], xyz)[0] == 0


def test_correspondence_check_requires_positive_depth_and_known_projection():
    pose = np.array([0, 0, 0, 0, 0, 0, 1.0])
    world = np.array([[0, 0, -1], [0, 0, 1], [0, 0, -1], [0, 0, -1]])
    query = np.array([[319.5, 179.5], [319.5, 179.5], [323, 180], [0, 0]])
    assert agreement(world, query, pose) == (1, 2, 0)
