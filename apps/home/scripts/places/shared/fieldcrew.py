"""Workwear, simplified cast, contact shadows and meadow wildlife."""

from math import cos, sin, tau

import numpy as np

from .crew import loft
from .geometry import Model, color, xy


def helmet(m, i):
    # Safety glasses and the temples tucked under the hard hat.
    for sign in (-1, 1):
        m.tube(
            [
                [0.101, 0.007 * sign, 0.111],
                [0.1, 0.051 * sign, 0.114],
                [0.074, 0.073 * sign, 0.118],
                [0, 0.082 * sign, 0.112],
                [-0.033, 0.076 * sign, 0.087],
            ],
            0.004,
            "353736",
            6,
        )
        m.ball(
            [0.092, 0.038 * sign, 0.102],
            [0.011, 0.037, 0.019],
            "404849",
            12,
            6,
            a=-0.28 * sign,
        )
        m.rod(
            [0.103, 0.016 * sign, 0.113], [0.1, 0.051 * sign, 0.11], 0.002, "89918b", 5
        )
    c = color(["e9b948", "eeeada"][i])
    loft(
        m,
        [
            (0.139, 0.017, 0, 0.152, 0.115),
            (0.145, 0.02, 0, 0.153, 0.116),
            (0.153, 0, 0, 0.121, 0.11),
            (0.177, 0, 0, 0.12, 0.105),
            (0.214, -0.004, 0, 0.099, 0.094),
            (0.245, -0.007, 0, 0.061, 0.06),
            (0.251, -0.01, 0, 0.029, 0.035),
        ],
        c,
        25,
    )
    for j in [-1, 1]:
        m.tube(
            [
                [
                    0.109 * cos(t) - 0.005,
                    0.023 * j,
                    0.155 + 0.096 * sin(t),
                ]
                for t in np.linspace(0.42, 2.7, 10)
            ],
            0.0046,
            c * 1.015,
            6,
        )
    loft(m, [(0.155, 0, 0, 0.122, 0.11), (0.172, 0, 0, 0.122, 0.109)], c * 0.90, 24)


def vest(m, i, profile):
    lime = color(["d3d646", "e2ce43"][i])
    rows, hues = [], []
    for h in [
        0.069,
        0.088,
        0.172,
        0.18,
        0.219,
        0.226,
        0.293,
        0.301,
        0.346,
        0.354,
        0.397,
        0.45,
        0.471,
        0.477,
    ]:
        x, _, u, v = [
            np.interp(h, np.array(profile)[:, 0], col)
            for col in np.array(profile).T[1:]
        ]
        row, colors = [], []
        for t in np.arange(40) * tau / 40:
            w = sin(4 * t + h * 31 + i) * 0.008 + 0.006 * sin(8 * t - h * 42)
            a = x + (u + 0.017 + w) * cos(t)
            b = (v + 0.016 + w) * sin(t)
            z = h + 0.009 * sin(2 * t + 0.51) + 0.003 * sin(12 * t)
            row.append([a, b, z])
            silver = (
                0.18 <= h <= 0.219
                or 0.301 <= h <= 0.346
                or (0.064 < abs(b) < 0.125 and h > 0.22)
            )
            tint = color("d2d6c9") if silver else lime
            if a > 0.1 and abs(b) < 0.021:
                tint = color("51574d")
            colors.append(tint * (0.96 + w * 7 - 0.16 * (h == 0.069)))
        rows.append(row)
        hues.append(colors)
    m.chart(rows, hues, "cloth", True)


def meadowlark(m):
    """Body frame is on the post. The head pivots just behind the throat."""
    m.part("lark")
    for s in (-1, 1):
        p = np.array([0, s * 0.016, 0.005])
        m.rod(p, [-0.014, s * 0.019, 0.061], 0.003, "a07d51", 6)
        for angle in (-0.38, 0.24, 3.14):
            m.rod(p, p + xy(angle, 0.021, -0.004), [0.0026, 0.0012], "ae946f", 5)
    m.ball([-0.018, 0, 0.081], [0.074, 0.044, 0.047], "8b703e", 15, 10)
    m.ball([0.016, 0, 0.086], [0.046, 0.041, 0.052], "f7c635", 15, 10)
    for s in (-1, 1):
        # Dark breast crescent and pale-edged flight feathers.
        m.tube(
            [
                [0.062, 0, 0.075],
                [0.059, 0.018 * s, 0.088],
                [0.05, 0.029 * s, 0.099],
                [0.03, 0.038 * s, 0.114],
            ],
            [0.006, 0.009, 0.008, 0.004],
            "242017",
            8,
        )
        m.ball([-0.032, 0.032 * s, 0.092], [0.064, 0.016, 0.032], "62513a", 11, 8)
        for j in range(6):
            p = np.array([0.005, 0.041 * s, 0.081 + j * 0.007])
            m.rod(
                p,
                p + [-0.105, 0.002 * s, -0.028],
                [0.0038, 0.0021],
                "b08d54" if j % 2 == 0 else "42362a",
                5,
            )
        m.rod(
            [-0.074, s * 0.012, 0.079],
            [-0.135, s * 0.017, 0.058],
            [0.013, 0.009],
            "d5ceab",
            7,
        )
    m.rod([-0.058, 0, 0.083], [-0.137, 0, 0.057], [0.023, 0.016], "4f402f", 7)
    m.part("larkHead")
    m.ball([0, 0, 0.008], [0.036, 0.03, 0.031], "806439", 15, 10)
    m.ball([0.014, 0, -0.005], [0.028, 0.027, 0.024], "f2c42a", 12, 8)
    for s in (-1, 1):
        m.rod([0.03, s * 0.014, 0.021], [-0.026, s * 0.021, 0.023], 0.006, "f5dfa3", 8)
        m.rod([0.03, s * 0.015, 0.013], [-0.022, s * 0.024, 0.009], 0.007, "35281e", 7)
        m.ball([0.012, s * 0.028, 0.014], [0.005, 0.004, 0.005], "171610", 7, 6)
    m.rod([0.027, 0, 0.004], [0.073, 0, 0.006], [0.009, 0.0008], "634c32", 8)


def butterflies(m):
    m.part("swallowtail")
    m.rod([-0.023, 0, 0], [0.019, 0, 0], [0.003, 0.005], "4f402d", 6)
    for s in [-1, 1]:
        m.rod([0.017, 0, 0], [0.031, s * 0.012, 0.004], 0.0009, "453729", 3)
        m.part("wing" + str(s))
        for a, b, t, u in [
            (0.024, 0.009, 0.033, 0.052),
            (0.01, -0.008, 0.011, 0.056),
            (-0.004, -0.019, -0.006, 0.041),
            (-0.017, -0.021, -0.036, 0.039),
        ]:
            rows = []
            for v in [0, 0.3, 0.69, 0.83, 0.94, 1]:
                rows.append(
                    [
                        [a + (t - a) * v, s * u * v, 0.004 * sin(v * 3)],
                        [b + (t - b) * v, s * (u - 0.009) * v, 0.005 * sin(2 * v)],
                    ]
                )
            m.chart(
                rows,
                [
                    color(x)
                    for x in [
                        "393326",
                        "e0bb43",
                        "f4df94",
                        "2c261e",
                        "f2d78d",
                        "423324",
                    ]
                ],
                "cloth",
            )
        m.part("swallowtail")


class CrewModel(Model):
    """Reuse a few rings from the full patterns when the crew are only 60 px tall."""

    def chart(self, vertices, c, mat, wrap=False, caps=False, size=None):
        if self.name in ("glove", "gloveR"):
            # Separated leather fingers. The index reaches for the trigger.
            v = np.array(vertices)
            if len(v) == 5 and v.shape[1] == 9:
                centre = v[..., 0].mean()
                v[..., 0] = centre * 1.13 + (v[..., 0] - centre) * 0.92
                if centre > 0.02 and self.name == "gloveR":
                    v[2:, :, 0] += 0.011
                    v[2:, :, 2] -= 0.007
                v[:2, :, 1] *= 1.14
                c = np.asarray(c) * np.array([1.2, 1.18, 0.83, 0.72, 0.94])[:, None]
                vertices = v
        if self.name.startswith("crew") and self.name.endswith(("sleeve", "fore")):
            # Narrow the rolled canvas sleeve, retaining the skin at the wrist.
            vertices = np.asarray(vertices).copy()
            if self.name.endswith("sleeve") or vertices[..., 2].max() < 0.11:
                vertices[..., :2] *= 0.865
            # A faded shoulder and a stitched, rolled cuff break up the
            # outline at the elbow, above a narrower bare forearm.
            if self.name.endswith("sleeve"):
                t = vertices[..., 2] / 0.318
                vertices[..., 0] -= 0.011 * np.sin(t * 3.14)
                vertices[..., 1] *= 1 + 0.051 * np.sin(27 * t)
                c = np.asarray(c) * np.where(t[..., None] > 0.85, 0.75, 1.0)
                c *= [0.87, 0.93, 1.07]
            if self.name.endswith("fore") and vertices[..., 2].max() < 0.11:
                c = (
                    color("ab9072")
                    if vertices[..., 2].min() > 0.05
                    else color("805338" if "0" in self.name else "4a6267")
                )
        super().chart(vertices, c, mat, wrap, caps, size)
        if not self.name.startswith(("crew", "glove", "liner", "grabber")):
            return
        p = np.array(vertices)
        if max(np.ptp(p.reshape(-1, 3), axis=0)) < 0.036:
            return
        name = self.name
        self.part("far_" + name)
        n, w = p.shape[:2]
        j = np.linspace(0, n - 1, min(n, 9 if name.endswith("chest") else 6), dtype=int)
        i = np.linspace(
            0, w, min(w, 5 if name == "grabber" else 10), endpoint=False, dtype=int
        )
        if not wrap:
            i[-1] = w - 1
        hues = color(c)
        if hues.ndim > 1:
            hues = hues[j]
        if hues.ndim > 2:
            hues = hues[:, i]
        super().chart(p[j][:, i], hues, mat, wrap, caps, size)
        self.part(name)


def shadows(m):
    # Low-resolution shadow casters follow exactly the same joint matrices.
    for i in range(2):
        name = "shadow_crew" + str(i)
        m.part(name + "chest")
        m.ball([0, 0, 0.216], [0.154, 0.204, 0.306], "696969", 8, 6)
        m.part(name + "face")
        m.ball([0, 0, 0.122], [0.128, 0.113, 0.144], "696969", 8, 6)
        m.part(name + "boot")
        m.ball([0.04, 0, 0.08], [0.142, 0.058, 0.081], "696969", 6, 4)
        for piece, h, w in [
            ("thigh", 0.448, 0.091),
            ("calf", 0.426, 0.079),
            ("sleeve", 0.318, 0.078),
            ("fore", 0.294, 0.051),
        ]:
            m.part(name + piece)
            m.rod([0, 0, -0.022], [0, 0, h + 0.017], [w, w * 0.75], "696969", 6)
    for part in ["glove", "gloveR"]:
        m.part("shadow_" + part)
        m.ball([0, 0, 0], [0.059, 0.046, 0.041], "696969", 6, 4)
    return m
