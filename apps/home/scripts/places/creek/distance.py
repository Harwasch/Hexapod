"""Index ranges for the wide orbit. Positions, light and scan UVs stay put."""

import numpy as np
from scipy.spatial import cKDTree
from shared.geometry import WATER, X, Y
from valley import ground


def willow(m, vertices, name):
    # Only thin shoots buried in other sprays. A stride through all branches
    # would also take leaves off the silhouette and open up the crown.
    tri = np.asarray(m.parts[name])
    first, last = tri.min(), tri.max()
    shoots = np.array(
        [i for i, _, _, mat, _ in m.charts if mat == "twig" and first <= i <= last]
    )
    centers = (vertices[shoots + 2] + vertices[shoots + 3]) / 2
    density = cKDTree(centers).query_ball_point(centers, 0.35, return_length=True)
    # Test one in three shoots, keeping the bend and UVs on the rest. Use
    # separate indices so the near view keeps the original blending order.
    crowded = shoots[::3][density[::3] >= 24]
    omit = np.zeros(len(vertices), bool)
    omit[crowded[:, None] + np.arange(6)] = True
    return tri[~omit[tri[:, 0]]]


def distant(m):
    v = np.asarray(m.verts)
    x, y, z = v.T
    # Preserve the exposed ends of the roots and gravel at the section.
    inside = (x > 0) & (x < X) & (y > 0) & (y < Y)
    buried = inside & (z < np.maximum(ground(x, y), WATER) - 0.005)
    ranges = {
        name: ~buried[np.asarray(m.parts[name])].all(axis=1)
        for name in ("roots", "stones")
    }

    # For opaque grass the long view can reuse a prefix of the full indices.
    # A lozenge smaller than 12 cm² covers about two pixels at 40 px/m even
    # face on. Retain the larger blades, all petals and every seed head.
    omit = np.zeros(len(v), bool)
    for i, n, k, mat, size in m.charts:
        if mat != "leaf":
            continue
        if k == 2 and size:
            a, b, c, d = v[i : i + n * k].reshape(-1, 4, 3).transpose(1, 0, 2)
            area = np.linalg.norm(np.cross(d - a, c - b), axis=1) * 0.5
            omit[i : i + n * k] = np.repeat(area < 0.0012, 4)
        elif k == 2 and n == 4:
            # Leave out the tiny closing triangle at the tip of each sedge.
            omit[i + 6] = True
        elif k == 3 and n == 2:
            # Two sides span the width of a triangular rush in projection.
            omit[i + 2] = omit[i + 5] = True
    for name in ("sedges", "fringe"):
        tri = np.asarray(m.parts[name])
        ranges[name] = ~(omit[tri[:, 0]] | buried[tri].all(axis=1))
    for name in ("keep_01", "keep_03"):
        ranges[name] = willow(m, v, name)
    return ranges
