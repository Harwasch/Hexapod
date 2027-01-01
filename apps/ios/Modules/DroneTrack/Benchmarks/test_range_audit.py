import unittest

import numpy as np

from range_audit import intersections, score


class RangeAudit(unittest.TestCase):
    def test_bounded_sloping_ground(self):
        boxes = np.array([[[-2, -1, -2], [2, 0, 2]]])
        rays = np.array([[1, -1, 0], [0, -1, 3], [0, 0, 1]])
        t, ids = intersections(boxes, [0, 1, 0], rays, slope=.25)
        np.testing.assert_equal(t, [.8, np.inf, np.inf])
        np.testing.assert_equal(ids, [0, -1, -1])

    def test_parallel(self):
        boxes = np.array([[[0, 0, 2], [1, 1, 3]], [[-1, -1, 1], [-.5, 1, 2]]])
        t, ids = intersections(boxes, [0, 0, 0], np.array([[0, 0, 1], [0, 1, 0]]))
        np.testing.assert_equal(t, [2, np.inf])
        np.testing.assert_equal(ids, [0, -1])

    def test_foreground_and_pose(self):
        boxes = np.array([[[-2, -2, -4], [2, 2, -3]], [[.01, -1, -2], [1, 1, -1]]])
        camera = dict(position=[0, 0, 0], rotation=[0, 0, 0, 1])
        lens = dict(cx=.5, cy=.5, fx=.5, fy=.5)
        frame = dict(camera=camera, width=1, height=1, metres=[1], time=1,
                     bound=.1, relative=.1, lens=lens)
        row, = score(boxes, frame, camera)
        self.assertEqual(row[-1], "foreground")
        self.assertAlmostEqual(row[3], .3)
        row, = score(boxes, frame, dict(camera, position=[.02, 0, 0]))
        self.assertEqual(row[-1], "registration")
        frame["metres"] = [3]
        moved = dict(camera, position=[.005, 0, 0])
        frame["camera"] = moved
        row, = score(boxes, frame, moved)
        self.assertEqual(row[-1], "covered")
        moved["position"][0] = .015
        row, = score(boxes, frame, moved)
        self.assertEqual(row[-1], "background")
        frame["metres"] = [0]
        self.assertEqual(list(score(boxes, frame, camera)), [])
