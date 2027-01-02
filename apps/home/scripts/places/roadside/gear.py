"""Road crew. Palm sockets are the origin of each tool."""

from math import cos, sin, tau

import numpy as np
from scipy.interpolate import CubicSpline
from shared.crew import crew, supplies
from shared.fieldcrew import CrewModel, butterflies, helmet, meadowlark, shadows, vest
from shared.geometry import color, xy


def grabber(m):
    m.part("grabber")
    # Squeeze trigger tucks back under the first two fingers.
    m.tube([[0.08, 0, 0], [0.057, 0, -0.034], [0.01, 0, -0.039]], 0.007, "b9873e", 7)
    m.rod([-0.079, 0, 0], [0.098, 0, 0], 0.021, "35383a", 10)
    m.rod([0.034, 0, 0.027], [0.83, 0, 0.027], 0.014, "b6bbb8", 9)
    m.rod([0.046, 0, 0.029], [0.146, 0, 0.029], 0.023, "c39840", 8)
    for s in [-1, 1]:
        m.tube(
            [
                [0.774, 0, 0.027],
                [0.834, 0, 0.027 + 0.045 * s],
                [0.902, 0, 0.027 + 0.048 * s],
                [0.94, 0, 0.027 + 0.019 * s],
            ],
            0.014,
            "545b59",
            6,
        )
        m.rod(
            [0.908, 0, 0.027 + 0.039 * s],
            [0.941, 0, 0.027 + 0.017 * s],
            0.019,
            "2b2d2c",
            7,
        )
    for i in range(2):
        liner(m, i)


def liner(m, i):
    m.part("liner" + str(i))
    m.tube([[-0.067, 0, 0], [0.076, 0, 0]], 0.018, "42494a", 9)
    m.tube(
        [[0, 0, 0], [0, 0, -0.057], [0, 0, -0.107]], [0.017, 0.046, 0.026], "676d62", 8
    )
    rows = []
    hues = []
    tint = color(["465953", "3c4749"][i])
    profile = [
        (-0.08, 0.028),
        (-0.13, 0.049),
        (-0.18, 0.088),
        (-0.29, 0.147),
        (-0.46, 0.179),
        (-0.55, 0.153),
        (-0.61, 0.094),
        (-0.63, 0.067),
    ]
    drape = CubicSpline(range(len(profile)), profile, bc_type="natural")
    for j, (z, w) in enumerate(drape(np.linspace(0, len(profile) - 1, 24))):
        row = []
        col = []
        for a in np.arange(30) * tau / 30:
            fold = (
                0.088 * sin(6 * a + z * 7)
                + 0.065 * cos(12 * a - z * 4)
                + 0.076 * sin(9 * a + z * 17)
            )
            crumple = (
                0.911 + fold + 0.105 * sin(2 * a - 3 * z) + 0.048 * cos(19 * a + 23 * z)
            ) * w
            row.append(
                xy(
                    a,
                    crumple * (0.79 if i else 0.855),
                    z * (0.86 if i else 0.942)
                    + 0.227 * w * sin(3 * a + z * 6)
                    + 0.092 * w * cos(11 * a + z * 21),
                )
                + xy(1.55, -0.186 * z)
                + xy(0, 0.025 * sin(z * 11.3))
                + xy(3.4, 0.016 * sin(13 * z + j * 0.31))
            )
            col.append(
                tint
                * (
                    0.92
                    + fold * 0.97
                    + 0.126 * cos(4 * a + j * 0.211)
                    + 0.137 * sin(11 * a - j * 0.47)
                )
            )
        rows.append(row)
        hues.append(col)
    m.chart(rows, hues, "cloth", True, True)
    m.rod([0, 0, -0.062], [0, 0, -0.084], 0.033, "aba28c", 11)


def create():
    m = CrewModel()
    crew(m, helmet, vest)
    grabber(m)
    supplies(m)
    butterflies(m)
    meadowlark(m)
    return shadows(m)
