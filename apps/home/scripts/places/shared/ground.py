import numpy as np

from .geometry import X, Y


def smooth(t):
    a = np.clip(t, 0.0, 1.0)
    return a * a * (3 - 2 * a)


def sample(bed, x, y):
    """Sample the actual two triangles, including on the steepest banks."""
    NY, NX = bed.shape[0] - 1, bed.shape[1] - 1
    i, j = np.clip(x * NX / X, 0, NX - 0.00001), np.clip(y * NY / Y, 0, NY - 0.00001)
    a, b = np.floor(i).astype(int), np.floor(j).astype(int)
    u, v = i - a, j - b
    z00, z10, z01, z11 = bed[b, a], bed[b, a + 1], bed[b + 1, a], bed[b + 1, a + 1]
    return (
        z00
        + (z10 - z00) * u
        + (z01 - z00) * v
        + np.maximum(u + v - 1, 0) * (z00 + z11 - z01 - z10)
    )


def slab(m, gx, gy, bed):
    m.part("rug")
    m.chart(np.stack([gx, gy, bed], axis=-1), "bb9569", "land")
    # The four raw edges of the soil section.
    m.part("section")
    for p in (
        np.c_[gx[0], gy[0], bed[0]],
        np.c_[gx[:, -1], gy[:, -1], bed[:, -1]],
        np.c_[gx[-1], gy[-1], bed[-1]][::-1],
        np.c_[gx[:, 0], gy[:, 0], bed[:, 0]][::-1],
    ):
        bottom = p.copy()
        bottom[:, 2] = -1.24
        m.chart([bottom, p], "62442e", "cut")
        yield p
