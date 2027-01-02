"""Survey crew and sampling equipment, in local metres."""

from math import cos, sin

import numpy as np
from shared.crew import crew, supplies
from shared.fieldcrew import CrewModel, butterflies, helmet, meadowlark, shadows, vest
from shared.geometry import color


class Technician(CrewModel):
    def chart(self, vertices, c, mat, wrap=False, caps=False, size=None):
        v = np.asarray(vertices)
        # Gather the technician's hair under the nape band, turning the
        # ends back up into the knot as they leave the tie.
        if (
            self.name == "crew1face"
            and v.shape == (8, 5, 3)
            and v[..., 0].max() < -0.08
        ):
            v = v.copy()
            t = np.linspace(0, 1, len(v))[:, None]
            v[..., 0] += 0.033 * t + 0.049 * t * t - 0.031 * np.sin(t * 4.4)
            v[..., 2] += 0.262 * t - 0.082 * np.sin(t * 2.49)
        if self.name.startswith("crew0") and not self.name.endswith(("face", "boot")):
            # Omit the rolled cuffs. Keep a loose sleeve down to the blue tape.
            if self.name.endswith("fore") and v[..., 2].max() < 0.11:
                return
            brightness = np.clip(
                color(c).mean(axis=-1, keepdims=True) / 134, 0.65, 1.18
            )
            c = (0.52 + brightness * 0.48) * [214, 216, 207]
            if self.name.endswith("fore"):
                v = v.copy()
                v[..., :2] *= 1.32
                if v[..., 2].min() > 0.20:
                    c = color("437780")
        if self.name.startswith("wing"):
            v = v * 1.14
        if self.name in ("glove", "gloveR"):
            c = color(c).mean(axis=-1, keepdims=True) * [0.37, 0.79, 0.91]
        super().chart(v, c, mat, wrap, caps, size)


def bottle_hand(m):
    # A 76 mm sample bottle sits upright in the palm. Each finger starts
    # at the little-finger edge of the palm and curls under the thumb.
    m.part("gloveSample")
    m.tube(
        [
            [-0.098, -0.028, -0.011],
            [-0.067, -0.023, -0.006],
            [-0.044, -0.032, 0.002],
            [-0.018, -0.042, 0.005],
        ],
        [0.029, 0.032, 0.029, 0.019],
        [color(c) for c in ["387582", "34677d", "489098", "356478"]],
        13,
    )
    m.ball([-0.036, -0.034, 0], [0.021, 0.022, 0.036], "307387", 12, 9)
    for i in range(4):
        z = 0.029 - i * 0.019
        reach = 2.11 - 0.09 * (i - 1) ** 2
        fingers = []
        for j in range(7):
            angle = -2.19 + j * reach / 6
            r = 0.049 + 0.002 * cos(2 * j + i)
            fingers.append(
                [
                    r * cos(angle),
                    r * sin(angle),
                    z - 0.004 * sin(j * 0.7) + 0.002 * cos(i),
                ]
            )
        m.tube(
            fingers,
            [0.012, 0.011, 0.01, 0.009, 0.009, 0.008, 0.005],
            [
                color("478e9c") * (0.75 + 0.32 * sin(j * 1.26 + i * 0.46))
                for j in range(7)
            ],
            9,
        )
    m.tube(
        [
            [-0.063, -0.008, 0.015],
            [-0.048, 0.01, 0.028],
            [-0.034, 0.035, 0.029],
            [-0.011, 0.047, 0.026],
            [0.001, 0.045, 0.021],
        ],
        [0.021, 0.016, 0.014, 0.012, 0.008],
        "3e8192",
        11,
    )


def sorting_vest(m, i, profile):
    if i:
        m.part("sortingVest")
        vest(m, i, profile)
        m.part("crew1chest")


def create():
    m = Technician()
    crew(m, helmet, sorting_vest)
    m.part("recovered")
    m.box([0, 0, 0], [0.046, 0.097, 0.028], "925240")
    m.box([0.009, -0.01, 0.029], [0.037, 0.076, 0.002], "ac9682")
    for s in (-1, 1):
        m.part("palm" + str(s))
        m.ball([-0.014, 0.016 * s, -0.005], [0.059, 0.025, 0.039], "85653f", 13, 8)
        for i in range(4):
            a = 0.03 - 0.019 * i
            m.tube(
                [
                    [a, 0.02 * s, -0.016],
                    [a, 0.009 * s, -0.035],
                    [a, -0.015 * s, -0.043],
                    [a, -0.044 * s, -0.039],
                ],
                0.0105,
                "ae9366",
                8,
            )
        m.tube(
            [
                [-0.04, 0.022 * s, 0.007],
                [-0.035, 0.003 * s, 0.033],
                [-0.024, -0.019 * s, 0.041],
                [-0.009, -0.035 * s, 0.038],
            ],
            0.014,
            "b89966",
            8,
        )
    m.part("crew1face")
    m.rod([-0.106, 0, 0.143], [-0.128, 0, 0.141], 0.032, "63625d", 14)
    m.box([-0.128, 0, 0.147], [0.007, 0.039, 0.009], "423c35")
    for side in (-1, 1):
        m.tube(
            [
                [-0.112, side * 0.035, 0.145],
                [-0.09, side * 0.067, 0.141],
                [-0.046, side * 0.084, 0.151],
                [0.001, side * 0.081, 0.161],
            ],
            0.008,
            "555653",
            7,
        )
    m.part("crew1chest")
    for side in (-1, 1):
        m.tube(
            [
                [-0.067, 0, 0.499],
                [-0.049, side * 0.068, 0.498],
                [0.023, side * 0.087, 0.485],
                [0.091, side * 0.047, 0.446],
            ],
            [0.02, 0.026, 0.025, 0.009],
            "526568",
            9,
        )
    m.part("crew0face")
    m.ball([-0.039, 0, 0.087], [0.086, 0.099, 0.117], "c5c5ba", 16, 13)
    for side in (-1, 1):
        m.tube(
            [
                [0.083, side * 0.042, 0.049],
                [0.016, side * 0.096, 0.068],
                [-0.081, side * 0.081, 0.096],
                [-0.114, 0, 0.093],
            ],
            0.006,
            "57584f",
            6,
        )
    m.ball([0.079, 0, 0.058], [0.059, 0.068, 0.048], "d1cdbc", 12, 9)
    for s in [-1, 1]:
        m.rod([0.093, 0.038 * s, 0.061], [0.118, 0.057 * s, 0.054], 0.021, "6d7676", 10)
    m.part("hose")
    m.rod([0, 0, 0], [0, 0, 1], 0.0075, "b1c2b2", 6)
    bottle_hand(m)
    m.part("flask")
    m.tube(
        [[0, 0, z] for z in [-0.103, -0.096, 0.035, 0.066, 0.084]],
        [0.032, 0.038, 0.038, 0.019, 0.017],
        "864a23",
        16,
    )
    m.rod([0, 0, -0.073], [0, 0, -0.036], 0.0386, "e4dccc", 16)
    m.rod([0, 0, 0.083], [0, 0, 0.094], 0.019, "cfb781", 16)
    m.part("wand")
    m.rod([-0.092, 0, 0], [0.127, 0, 0], 0.017, "475254", 12)
    m.rod([0.126, 0, 0], [0.191, 0, 0], 0.011, "b8b5a3", 10)
    m.part("probe")
    m.rod([-0.085, 0, 0], [0.17, 0, 0], 0.026, "b19a49", 12)
    m.rod([0.168, 0, 0], [0.53, 0, 0], 0.011, "838886", 9)
    m.rod([0.52, 0, 0], [0.605, 0, 0], 0.02, "494b49", 10)
    m.part("meter")
    m.rod([-0.079, 0, 0], [0.076, 0, 0], 0.021, "383833", 10)
    m.box([0.111, 0, 0.036], [0.077, 0.054, 0.034], "c3a34a")
    m.box([0.113, 0, 0.072], [0.047, 0.035, 0.003], "334548")
    supplies(m)
    butterflies(m)
    meadowlark(m)
    return shadows(m)
