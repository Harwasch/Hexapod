"""Metres, Z up. Rectangular charts, including for the tapered and wrapped surfaces."""

from collections import defaultdict
from math import cos, sin, tau
from random import Random

import numpy as np

K = 5 / 13
X, Y = 13, 4.6 / K
WATER = -0.44
UP = np.array([0.0, 0.0, 1.0])


def xy(a, r=1, h=0):
    return np.array([cos(a) * r, sin(a) * r, h])


def unit(v):
    return v / max(np.linalg.norm(v), 1e-10)


def color(c):
    if isinstance(c, str):
        return np.array(list(bytes.fromhex(c)), float)
    return np.array(c, float)


class Model:
    def __init__(self):
        self.verts, self.colors, self.charts = [], [], []
        self.parts = defaultdict(list)
        self.r = Random(97281)
        self.name = "shell"
        self.sites = []
        self.distant = {}

    def part(self, name):
        self.name = name

    def site(self, p, kind):
        self.sites.append((self.name, kind, list(p)))

    def chart(self, vertices, c, mat, wrap=False, caps=False, size=None):
        """Vertices are rows from base to tip. One island per surface, even on blades."""
        v = np.array(vertices)
        rows, cols, _ = v.shape
        start = len(self.verts)
        self.verts.extend(v.reshape(-1, 3))
        rgb = color(c)
        if rgb.ndim == 2:
            rgb = rgb[:, None, :]
        self.colors.extend(np.broadcast_to(rgb, v.shape).reshape(-1, 3))
        faces = self.parts[self.name]
        for j in range(rows - 1):
            for i in range(cols if wrap else cols - 1):
                a = start + j * cols + i
                b = start + j * cols + (i + 1) % cols
                faces.extend(((a, b, a + cols), (a + cols, b, b + cols)))
        if caps:
            end = start + (rows - 1) * cols
            for i in range(1, cols - 1 if wrap else cols - 2):
                faces.extend(
                    ((start, start + i + 1, start + i), (end, end + i, end + i + 1))
                )
        self.charts.append((start, rows, cols, mat, size))

    def tube(
        self,
        pts,
        radii,
        c,
        n=6,
        mat="wood",
        caps=True,
        axis=None,
        size=None,
        seam=False,
    ):
        pts = np.asarray(pts, float)
        rr = np.broadcast_to(radii, len(pts))
        rings = []
        vec = None if axis is None else np.array(axis)
        for j, p in enumerate(pts):
            t = unit(pts[min(j + 1, len(pts) - 1)] - pts[max(0, j - 1)])
            if vec is None:
                vec = np.array([1, 0, 0]) if abs(t[0]) < 0.8 else UP
            b = unit(np.cross(t, vec))
            vec = np.cross(b, t)
            rings.append(
                [
                    p + rr[j] * (cos(i * tau / n) * vec + sin(i * tau / n) * b)
                    for i in range(n)
                ]
            )
        if seam:
            # A full-width scan must end where it began. Separate the two
            # UVs on the seam, leaving the same closed cylinder in space.
            rings = [ring + ring[:1] for ring in rings]
        self.chart(rings, c, mat, not seam, caps, size)

    def rod(self, p, q, r, c, n=6, **kw):
        self.tube([p, q], r, c, n, **kw)

    def box(self, p, radius, c, a=0, mat="paint"):
        dx, dy, dz = radius
        u, v = xy(a, dx), xy(a + tau / 4, dy)
        self.chart(
            [
                [
                    p + s * u + t * v + z * UP
                    for s, t in ((1, 1), (-1, 1), (-1, -1), (1, -1))
                ]
                for z in (-dz, dz)
            ],
            c,
            mat,
            True,
            True,
        )

    def ball(self, p, rad, c, n=8, m=5, a=0, mat="paint", rough=0):
        u, v, w = xy(a, rad[0]), xy(a + tau / 4, rad[1]), rad[2] * UP
        rings = []
        for t in np.linspace(-1.47, 1.47, m):
            rings.append(
                [
                    p
                    + (w * sin(t) + (cos(b) * u + sin(b) * v) * cos(t))
                    * (1 + self.r.uniform(-rough, rough) if rough else 1)
                    for b in np.arange(n) * tau / n
                ]
            )
        self.chart(rings, c, mat, True, True)

    def leaf(self, p, tip, w, c, bend, axis, mat="leaf", steps=3):
        """A twisted ribbon with a narrow attachment and real pointed outlines."""
        q = color(c)
        tip, bend = np.array(tip), np.array(bend)
        rings, rgb = [], []
        for i in range(steps):
            s = i / (steps - 1)
            o = p + tip * s + bend * (4 * s * (1 - s))
            v = (
                w
                * (sin(s * 2.8 + 0.32) if i < steps - 1 else 0.035)
                * (axis + s * 0.23 * UP)
            )
            rings.append((o - v, o + v))
            rgb.append(q * (0.69 + 0.54 * s))
        self.chart(rings, rgb, mat)

    def spray(self, p, tips, widths, hues, mat="leaf"):
        """Diamond leaves or blades. Distinct tips and bases, one narrow chart for a leafy shoot."""
        first = len(self.verts)
        for i, (base, tip, w, c) in enumerate(zip(p, tips, widths, hues)):
            j = len(self.verts)
            shoulder = base + 0.38 * tip + UP * 0.024
            self.verts.extend([base, shoulder - w, shoulder + w, base + tip])
            self.colors.extend([0.57 * c, 0.99 * c, c, 1.16 * c])
            self.parts[self.name].extend(((j, j + 1, j + 2), (j + 2, j + 1, j + 3)))
        self.charts.append((first, 2 * len(tips), 2, mat, (5, 5 + len(tips))))
