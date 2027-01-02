"""Surface in metres. The pavement drops into a maintenance bench, then a vegetated backslope."""

import numpy as np
from shared.geometry import X, Y
from shared.ground import sample, smooth

INLET = (10.74, 5.51)
ROAD = 3.88
y, x = np.mgrid[0:Y:61j, 0:X:66j]
rough = (
    0.043 * np.sin(x * 4 + y * 3)
    + 0.02 * np.cos(x * 6 - y * 8)
    + 0.061 * np.sin(x * 2 - y * 1.5)
)
rise = np.maximum(0, y - 6.68 + 0.21 * np.sin(x * 0.81))
bank = (
    0.17 * rise
    + (0.95 + 0.28 * np.cos(0.87 * x)) * smooth((rise - 1.02) / 3.42)
    + rough * smooth(0.7 * rise)
)
u, v = x - INLET[0], y - INLET[1]
# Earth retained against the culvert headwall. Cut the swale down to its grate.
bank += 0.76 * smooth((y - 7.53) * 1.6) * smooth((1.56 - abs(u)) * 1.47)
bank *= 1 - smooth((1.4 - abs(u)) * 0.91) * smooth((8.05 - y) * 4)
dip = smooth((1.89 - np.hypot(u, v * 0.79)) * 0.86) * smooth((y - 3.83) * 1.6)
bed = bank - 0.28 * dip


def ground(x, y):
    return sample(bed, x, y)


def foot(x, y):
    return np.array([x, y, float(ground(x, y))])
