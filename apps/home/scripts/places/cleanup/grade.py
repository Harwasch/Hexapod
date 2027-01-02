"""Survey coordinates in metres. Keep the sampling apron and path at datum."""

import numpy as np
from shared.geometry import X, Y
from shared.ground import sample, slab, smooth

NURSERY = [
    (2.06, 7.46, 2.49, 0.627),
    (9.33, 9.88, 2.38, 0.417),
    (1.76, 2.45, 1.87, 0.493),
]
WELL = (8.42, 5.86)
PIER = 0.906
BAY = 2.842
LINE = 10.47
y, x = np.mgrid[0:Y:49j, 0:X:53j]


def path(u, v):
    # The mown approach winds in from the street and fans out by the well.
    mid = 5.36 + 0.38 * np.sin(0.91 * u - 1.2)
    branch = 9.76 + 0.71 * np.sin(0.91 * v - 0.36)
    return np.minimum(abs(v - mid), abs(u - branch) + np.maximum(0, v - 4.63))


edge = (
    smooth((y - 0.83) * 1.32)
    * smooth((abs(y - 5.35) - 1.83) * 0.77)
    * smooth((path(x, y) - 1.12) * 0.82)
)
hummock = (
    0.051
    + 0.028 * np.sin(2.73 * x + y)
    + 0.033 * np.sin(1.32 * y - 1.37 * x)
    + 0.015 * np.sin(6 * x + 3 * y)
)
bed = edge * (
    hummock + 0.33 * smooth((y - 6.75) * 0.48) * (0.76 + 0.35 * np.sin(x * 1.28))
)
bed *= 1 - smooth((2.55 - abs(x - 5.18)) * 1.82) * smooth((y - 8.3) * 0.81)


def ground(x, y):
    return sample(bed, x, y)


def foot(x, y):
    return np.array([x, y, float(ground(x, y))])


def terrain(m, date):
    green = date in ("dec", "sim")
    z = bed if green else np.zeros_like(bed)
    list(slab(m, x, y, z))
    m.part("stones")
    r = m.r.uniform
    for j in range(235):
        u, v = r(0.09, 12.91), r(0.09, Y - 0.09)
        if green:
            if path(u, v) < 1.45:
                continue
            p = foot(u, v)
        else:
            if 1.2 < v < 11.5 and 0.5 < u < 12.36:
                continue
            p = np.array([u, v, 0.0])
        m.site(p, "stone")
        a = r(0.016, 0.074)
        m.ball(
            p,
            [a, 0.78 * a, 0.52 * a],
            m.r.choice(["949082", "b1a693", "756855"]),
            5,
            3,
            r(0, 6.28),
            mat="stone",
            rough=0.21,
        )
