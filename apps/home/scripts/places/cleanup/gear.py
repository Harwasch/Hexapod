"""Survey crew and sampling equipment, in local metres."""

import numpy as np
from shared.crew import crew, supplies
from shared.fieldcrew import CrewModel, butterflies, helmet, meadowlark, shadows
from shared.geometry import color


class Technician(CrewModel):
    def chart(self, vertices, c, mat, wrap=False, caps=False, size=None):
        v = np.asarray(vertices)
        if self.name.startswith("crew0") and not self.name.endswith(("face", "boot")):
            # Hooded disposable suit, tape at cuffs.
            c = color(c)
            c = np.maximum(0.45, c.mean(axis=-1, keepdims=True) / 111) * [182, 181, 161]
            if self.name.endswith("fore"):
                v = v.copy()
                v[..., :2] *= 1.21
        if self.name in ("glove", "gloveR"):
            c = color(c).mean(axis=-1, keepdims=True) * [0.37, 0.79, 0.91]
        super().chart(v, c, mat, wrap, caps, size)


def create():
    m = Technician()
    crew(m, helmet)
    m.part("crew0face")
    m.ball([0.079, 0, 0.058], [0.059, 0.068, 0.048], "d1cdbc", 12, 9)
    for s in [-1, 1]:
        m.rod([0.093, 0.038 * s, 0.061], [0.118, 0.057 * s, 0.054], 0.021, "6d7676", 10)
    m.part("hose")
    m.rod([0, 0, 0], [0, 0, 1], 0.0075, "b1c2b2", 6)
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
