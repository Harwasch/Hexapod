from math import tau

import numpy as np

from .geometry import UP, color, xy


def vessel(m, p, rad, h, c):
    """Open top with rolled lip, lined inner wall and two closed bottom faces."""
    rim = [0.82, 1, 1.03, 1.03, 0.94, 0.92, 0.74]
    z = [0, 0.92, 0.935, 1, 1, 0.95, 0.06]
    m.chart(
        [
            [p + xy(a, scale * rad, t * h) for a in np.arange(24) * tau / 24]
            for t, scale in zip(z, rim)
        ],
        np.array([color(c) * t for t in [0.74, 1, 0.77, 1.23, 0.94, 0.65, 0.39]]),
        "basket" if m.name == "basket" else "paint",
        True,
        True,
        (52, 46),
    )


def rubbish(m, p, i):
    a = i * 2.4
    if i % 3 == 0:
        m.tube(
            [p + xy(a, t, 0.048) for t in (-0.132, -0.03, 0.05, 0.08, 0.114)],
            [0.04, 0.048, 0.042, 0.018, 0.017],
            "95afa9",
            7,
            mat="paint",
        )
        m.rod(p + xy(a, 0.114, 0.048), p + xy(a, 0.13, 0.048), 0.019, "305a79")
    elif i % 3 == 1:
        m.tube(
            [p + xy(a, t, 0.038) for t in (-0.063, -0.055, 0.056, 0.06)],
            [0.032, 0.038, 0.038, 0.031],
            list(map(color, ["bfc1bf", "bc5636", "965332", "c8bba3"])),
            8,
            mat="paint",
        )
    else:
        m.rod(p, p + 0.123 * UP, [0.036, 0.055], "e7dcca", 8, mat="paint")
        m.rod(p + 0.122 * UP, p + 0.136 * UP, 0.057, "805143", 8, mat="paint")
