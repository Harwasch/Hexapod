"""A second index range for a whole-block view.

Use the same positions, light and silhouettes at every scale. At this distance a
blade is often narrower than a pixel. Keep the spread of the spray while reducing
the number of overlapping blades, petals and facets of round stems.
"""

from itertools import pairwise

import numpy as np


def distant(m):
    owner = np.full(len(m.verts), -1)
    groups = []
    for name, faces in m.parts.items():
        if name in ("flowers", "meadow", "margin", "stones", "crown01", "crown02"):
            owner[np.array(faces)] = len(groups)
            groups.append(name)
    result = {name: [] for name in groups}
    for i, n, k, mat, size in m.charts:
        part = owner[i]
        if part < 0:
            continue
        name = groups[part]
        f = result[name]
        if mat == "twig":
            # One bend in each spray is imperceptible in the distance.
            f.extend([(i, i + 1, i + 4), (i + 4, i + 1, i + 5)])
        elif k == 2 and size and size[0] == 5:
            # Independent lozenges of a grass tuft or a lupine whorl.
            stride = 2 if name == "flowers" else 4
            for a in range(i, i + n * 2, 4 * stride):
                f.extend([(a, a + 1, a + 2), (a + 2, a + 1, a + 3)])
        elif k == 2:
            if (i // (n * k)) % 3 == 1:
                f.extend([(i, i + 2, i + 3), (i + 2, i + 3, i + n * 2 - 1)])
        elif k == 3 and n == 3 and mat == "leaf":
            f.extend([(i, i + 3, i + 4), (i + 4, i + 6, i + 8)])
        elif mat == "stone" or (n == 3 and k == 5):
            if mat != "stone" or i % 4 != 1:
                f.extend(
                    [
                        (i + 5, i + 6, i + 10),
                        (i + 6, i + 8, i + 10),
                        (i + 8, i + 5, i + 10),
                    ]
                )
        elif k == 3 and n == 2:
            f.extend([(i, i + 1, i + 3), (i + 3, i + 1, i + 4)])
        else:
            # Keep the long silhouette of the branches but halve their facets.
            cols = [0, k // 3, 2 * k // 3, 0]
            for j in range(n - 1):
                for a, b in pairwise(cols):
                    x, y = i + j * k + a, i + j * k + b
                    f.extend([(x, y, x + k), (x + k, y, y + k)])
    return result
