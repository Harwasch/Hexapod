"""Moving pieces. Lengths and attachment sockets here are mirrored in the cast rig."""

from math import cos, sin, tau

import numpy as np
from scipy.interpolate import CubicSpline, PchipInterpolator

from geometry import UP, Model, color, xy


def loft(m, rows, c, n=14):
    m.chart(
        [
            [
                np.array([x + u * cos(a), y + v * sin(a), z])
                for a in np.arange(n) * tau / n
            ]
            for z, x, y, u, v in rows
        ],
        c,
        "cloth",
        True,
        True,
    )


def garment(m, kind, length, c):
    """Cut the two halves of a bent limb with fabric extending over the joint."""
    profiles = {
        "sleeve": [
            (-0.16, 0.029),
            (-0.10, 0.06),
            (0.014, 0.074),
            (0.16, 0.078),
            (0.35, 0.072),
            (0.61, 0.064),
            (0.74, 0.061),
            (0.82, 0.064),
            (0.865, 0.057),
            (0.95, 0.059),
            (1.04, 0.054),
            (1.13, 0.029),
        ],
        "fore": [
            (-0.05, 0.031),
            (-0.01, 0.041),
            (0.12, 0.046),
            (0.28, 0.046),
            (0.46, 0.047),
            (0.63, 0.038),
            (0.85, 0.031),
            (0.898, 0.023),
        ],
        "thigh": [
            (-0.12, 0.072),
            (0.03, 0.101),
            (0.19, 0.102),
            (0.38, 0.095),
            (0.53, 0.09),
            (0.63, 0.084),
            (0.74, 0.077),
            (0.78, 0.08),
            (0.83, 0.078),
            (0.87, 0.074),
            (0.92, 0.079),
            (1, 0.079),
            (1.089, 0.064),
            (1.14, 0.028),
        ],
        "calf": [
            (-0.145, 0.029),
            (-0.094, 0.058),
            (-0.018, 0.074),
            (0.08, 0.076),
            (0.119, 0.071),
            (0.22, 0.08),
            (0.32, 0.082),
            (0.46, 0.079),
            (0.65, 0.068),
            (0.77, 0.069),
            (0.8, 0.065),
            (0.84, 0.072),
            (0.89, 0.064),
            (0.95, 0.074),
            (0.98, 0.071),
            (1.04, 0.066),
        ],
    }
    legs = kind in ("thigh", "calf")
    profile = profiles[kind]
    rows, hues = [], []
    n = 24
    for j, (s, r) in enumerate(profile):
        ring, hue = [], []
        for a in tau * np.arange(n) / n:
            wrinkle = (
                0.5 * sin(4 * a + 27 * s)
                + 0.32 * cos(7 * a - 14 * s)
                + 0.18 * cos(3 * a + 61 * s)
            )
            crease = sin(12 * s + a) ** 4 if kind != "fore" else 0.0
            rr = r * (1 + 0.084 * wrinkle + 0.075 * crease)
            z = s * length + 0.012 * sin(2 * a + 12 * s) * crease
            drift = (
                -0.019 * sin(s * tau * 0.56) if kind == "calf" else 0.005 * sin(tau * s)
            )
            ring.append(
                [drift + rr * cos(a), rr * sin(a) * (0.923 if legs else 0.98), z]
            )
            seam = 0.74 if legs and abs(cos(a)) < 0.05 else 1
            hue.append(
                c * seam * (0.87 + 0.108 * wrinkle + 0.124 * crease + 0.065 * cos(a))
            )
        rows.append(ring)
        hues.append(hue)
    m.chart(rows, hues, "cloth", True, True)
    if kind == "calf":
        # Short reinforced band with a stitched hem over the boot.
        for t, h, r, tone in ((0.393, 0.028, 0.073, 0.84), (0.414, 0.005, 0.074, 1.04)):
            m.rod([0, 0, t], [0, 0, t + h], r, c * tone, 18)
    if kind == "thigh":
        for s in [-1, 1]:
            m.box([-0.007, 0.087 * s, 0.176], [0.063, 0.009, 0.075], c * 0.91)
            m.box([-0.007, 0.099 * s, 0.112], [0.065, 0.006, 0.017], c * 1.07)
            for u in [-0.041, 0.041]:
                m.ball([u, 0.106 * s, 0.12], [0.006, 0.003, 0.006], "a69064", 6, 4)


def head(m, i, skin, hair):
    # Jaw, cheeks, eyes and brow on a shared continuous surface.
    profile = [
        (0, 0.056, 0.027, 0.031),
        (0.012, 0.039, 0.06, 0.045),
        (0.03, 0.022, 0.081, 0.058),
        (0.045, 0.014, 0.09, 0.062),
        (0.06, 0.013, 0.089, 0.066),
        (0.078, 0.007, 0.092, 0.073),
        (0.092, 0.003, 0.095, 0.077),
        (0.108, 0.002, 0.091, 0.077),
        (0.124, 0.003, 0.096, 0.076),
        (0.14, -0.003, 0.10, 0.079),
        (0.161, -0.009, 0.097, 0.075),
        (0.194, -0.012, 0.077, 0.064),
        (0.219, -0.017, 0.044, 0.041),
    ]
    rows, colors = [], []
    outline = np.array(profile)
    # Round the jaw into the cheek without overshooting either profile.
    face = PchipInterpolator(outline[:, 0], outline[:, 1:])
    for z in np.unique(np.r_[outline[:, 0], np.linspace(0, 0.16, 21)]):
        x, w, h = face(z)
        if i:
            x -= 0.003
            h *= 0.96 + 0.035 * sin(19 * z)
            w *= 0.964

        ring, hue = [], []
        for a in tau * np.arange(40) / 40:
            y = h * sin(a)
            front = max(0, cos(a))
            cheek = np.exp(
                -(((abs(y) - 0.042) / 0.018) ** 2) - ((z - 0.087) / 0.018) ** 2
            )
            eye = np.exp(
                -(((abs(y) - 0.034) / 0.016) ** 2) - ((z - 0.108) / 0.011) ** 2
            )
            ring.append(
                [
                    x
                    + w * cos(a)
                    + front * (0.008 * cheek - 0.005 * eye + 0.004 * sin(a) ** 2),
                    y,
                    z,
                ]
            )
            value = 0.78 + 0.19 * front - 0.18 * eye - 0.2 * max(0, (z - 0.072) / 0.071)
            hue.append(
                color(skin)
                * value
                * [1 + 0.06 * cheek, 1 - 0.05 * cheek, 1 - 0.018 * cheek]
            )
        rows.append(ring)
        colors.append(hue)
    m.chart(rows, colors, "skin", True, True)
    loft(
        m,
        [
            (0.069, 0.106, 0, 0.009, 0.012),
            (0.079, 0.111, 0, 0.014, 0.014),
            (0.087, 0.108, 0, 0.012, 0.011),
            (0.102, 0.098, 0, 0.01, 0.009),
            (0.126, 0.094, 0, 0.008, 0.011),
        ],
        color(skin) * 1.04,
        12,
    )
    for s in (-1, 1):
        m.ball([0.102, 0.012 * s, 0.076], [0.011, 0.009, 0.007], color(skin) * 0.91)
        m.ball([-0.018, 0.075 * s, 0.09], [0.018, 0.012, 0.031], skin, 12, 8)
        m.ball(
            [-0.018, 0.084 * s, 0.09], [0.009, 0.005, 0.018], color(skin) * 0.62, 9, 6
        )
        m.ball(
            [0.081 if i else 0.087, 0.033 * s, 0.107], [0.004, 0.012, 0.0036], "433325"
        )
        m.tube(
            [
                [0.096, 0.015 * s, 0.123],
                [0.091, 0.036 * s, 0.126],
                [0.077, 0.054 * s, 0.12],
            ],
            [0.003, 0.004, 0.001],
            hair,
        )
        m.rod(
            [0.1 if i else 0.106, 0, 0.047],
            [0.089 if i else 0.095, 0.022 * s, 0.049],
            [0.003, 0.001],
            "643633",
            6,
        )
        m.ball(
            [0.094 if i else 0.1, 0.005 * s, 0.042],
            [0.006, 0.013, 0.004],
            color(skin) * [0.85, 0.66, 0.63],
        )
    m.ball([-0.041, 0, 0.112], [0.069, 0.082, 0.09], hair, 22, 14)
    if not i:
        loft(
            m,
            [
                (-0.009, 0.07, 0, 0.041, 0.038),
                (0.007, 0.039, 0, 0.066, 0.049),
                (0.03, 0.008, 0, 0.093, 0.062),
                (0.038, 0.003, 0, 0.097, 0.063),
            ],
            color(hair) * 1.22,
            18,
        )
    else:
        m.ball([-0.115, 0, 0.125], [0.045, 0.051, 0.058], hair, 15, 10)
        for j in range(15):
            a = tau * j / 15
            pts = [
                np.array(
                    [
                        -0.126 - 0.033 * t - 0.049 * t * t,
                        0.018 * sin(a + 2 * t),
                        0.125 - 0.262 * t,
                    ]
                )
                + xy(a, 0.02 * (1 - 0.49 * t))
                for t in np.linspace(0, 1, 8)
            ]
            m.tube(
                pts,
                np.linspace(0.015, 0.004, 8),
                color(hair) * (0.94 + 0.26 * cos(a)),
                5,
            )
        m.rod([-0.128, 0, 0.102], [-0.134, 0, 0.086], 0.037, "453d36", 14)
    hat = color("bc9862" if not i else "b7af8b")
    rx, ry = (0.206, 0.176) if not i else (0.177, 0.153)
    brim = []
    for t, d in ((0.48, 0.003), (1, -0.006), (1, 0.001), (0.49, 0.009)):
        brim.append(
            [
                [
                    rx * t * cos(a),
                    ry * t * sin(a),
                    0.153 + d + t * t * (0.017 * sin(2 * a + 0.3) - 0.036 * cos(a)),
                ]
                for a in tau * np.arange(44) / 44
            ]
        )
    m.chart(brim, [hat * v for v in (0.68, 0.73, 1.14, 1)], "cloth", True)
    loft(
        m,
        [
            (0.141, 0, 0, 0.108, 0.094),
            (0.183, 0, 0, 0.113, 0.099),
            (0.211, -0.004, 0, 0.102, 0.092),
            (0.234, -0.007, 0, 0.091, 0.08),
            (0.238, -0.007, 0, 0.073, 0.067),
            (0.228, 0, 0, 0.05, 0.037),
        ],
        hat,
        32,
    )
    loft(
        m,
        [(0.159, 0, 0, 0.114, 0.101), (0.183, 0, 0, 0.116, 0.102)],
        "644631" if not i else "4d5c53",
        32,
    )
    for j in range(7):
        t = 0.64 + 0.051 * j
        pts = [
            [
                rx * t * cos(a),
                ry * t * sin(a),
                0.155 + t * t * (0.017 * sin(2 * a + 0.3) - 0.036 * cos(a)),
            ]
            for a in np.linspace(0, tau, 41)
        ]
        m.tube(pts, 0.0012, hat * 0.76, 3)


def workshirt(m, profile, c, phase):
    # Bias folds collect over the belt and run diagonally from the armholes.
    # Carry the same relief through the placket and back seam.
    rows, colors = [], []
    for z in sorted({row[0] for row in profile} | set(np.linspace(0.1, 0.47, 32))):
        x, _, u, v = [
            np.interp(z, np.array(profile)[:, 0], col)
            for col in np.array(profile).T[1:]
        ]
        ring, hues = [], []
        for a in np.arange(56) * tau / 56:
            side = abs(sin(a))
            b = z + 0.028 * sin(a * 2 + phase) - 0.016 * sin(a * 3)
            bias = cos(131 * b + sin(4 * a)) * np.exp(-(((z - 0.184) / 0.087) ** 2))
            tension = sin(69 * z + 5 * cos(a) + phase) * side
            fold = 0.86 * bias + 0.49 * tension + 0.31 * sin(8 * a + 12 * z)
            d = 0.013 * fold
            seam = 0.345 + 0.038 * cos(2 * a)
            flap = abs(a) < 0.061 and z > 0.134
            if flap:
                d += 0.005
            ring.append([x + (u + d) * cos(a), (v + d) * sin(a), z + 0.003 * fold])
            value = 0.926 + 0.171 * fold + 0.054 * cos(7 * a) + 0.07 * flap
            if z < 0.14:
                value *= 0.68
            if z > seam and cos(a) < 0:
                value *= 1.066
            if abs(z - seam) < 0.006 and cos(a) < 0:
                value *= 0.79
            hues.append(c * value)
        rows.append(ring)
        colors.append(hues)
    m.chart(rows, colors, "cloth", True, True)
    # Web belt, buckle and loops.
    loft(m, [(0.085, 0, 0, 0.134, 0.185), (0.12, 0, 0, 0.132, 0.176)], "46362a", 28)
    m.box([0.135, 0, 0.104], [0.005, 0.026, 0.016], "987953")
    for a in (0.55, 1.4, 2.46, 3.8, 4.75, 5.8):
        m.box(
            [0.132 * cos(a), 0.182 * sin(a), 0.101], [0.005, 0.009, 0.022], "625348", a
        )


def boot(m, worker):
    # Shaped welt, rand and a broken-in instep over a thin rubber sole.
    leather = color(["70513c", "604634"][worker])
    profile = [
        (0, 0.045, 0.129, 0.049),
        (0.014, 0.045, 0.136, 0.055),
        (0.026, 0.046, 0.136, 0.055),
        (0.031, 0.046, 0.133, 0.053),
        (0.038, 0.047, 0.132, 0.052),
        (0.055, 0.045, 0.132, 0.052),
        (0.073, 0.039, 0.122, 0.049),
        (0.084, 0.023, 0.099, 0.048),
        (0.105, 0.012, 0.080, 0.047),
        (0.129, 0.001, 0.063, 0.048),
        (0.143, -0.004, 0.06, 0.049),
        (0.163, -0.005, 0.06, 0.051),
    ]
    rows, colors = [], []
    for j, (z, x, u, v) in enumerate(profile):
        ring, hue = [], []
        for a in np.arange(28) * tau / 28:
            toe = max(0, cos(a))
            q = x + u * cos(a)
            # The heel and ball touch down. Round the toe and narrow the waist.
            ring.append(
                [
                    q,
                    v
                    * sin(a)
                    * (
                        1
                        + 0.077 * cos(a)
                        - 0.096 * np.exp(-(((q - 0.021) / 0.028) ** 2))
                    ),
                    z + 0.013 * toe**6,
                ]
            )
            base = (
                color("282321")
                if j < 3
                else leather
                * ([1.48, 0.73, 1.25, 1.09, 1, 0.91, 0.84, 0.74, 1.04][j - 3])
            )
            hue.append(base * (1 + 0.097 * sin(5 * a + 64 * z) + 0.068 * toe))
        rows.append(ring)
        colors.append(hue)
    m.chart(rows, colors, "leather", True, True)
    for s in (-1, 1):
        m.tube(
            [
                [0.149, s * 0.035, 0.05],
                [0.111, s * 0.046, 0.064],
                [0.053, s * 0.04, 0.081],
                [0.004, s * 0.044, 0.112],
                [-0.051, s * 0.034, 0.084],
            ],
            0.0023,
            leather * 1.5,
            5,
        )
        for j in range(4):
            a = [0.105 - j * 0.016, s * 0.021, 0.092 + j * 0.013]
            m.ball(a, [0.006, 0.006, 0.005], "362a23", 7, 4)
            m.rod(
                a, [0.093 - j * 0.015, -s * 0.021, 0.1 + j * 0.013], 0.0028, "a88f67", 6
            )


def glove(m, s):
    # Origin is the centre of the handle. The far thumb opposes four curled
    # fingers, the suede reinforcement turns under the knuckles.
    leather = color("9c845b")
    m.tube(
        [
            [-0.064, s * 0.009, 0.008],
            [-0.038, s * 0.019, 0.019],
            [-0.012, s * 0.023, 0.025],
            [0.018, s * 0.022, 0.019],
        ],
        [0.03, 0.034, 0.031, 0.025],
        [leather * 0.68, leather * 0.94, leather * 1.13, leather],
        12,
    )
    m.ball([-0.017, s * 0.034, 0.035], [0.035, 0.015, 0.014], "67553d", 14, 7)
    for j in range(4):
        x = (j - 1.5) * 0.019
        d = 0.004 * abs(j - 1.52)
        m.tube(
            [
                [x, s * 0.026, 0.024],
                [x, s * 0.033, 0.006],
                [x, s * 0.03, -0.015],
                [x, s * 0.016, -0.027 + d],
                [x, s * 0.002, -0.025 + d],
            ],
            [0.012, 0.011, 0.01, 0.009, 0.006],
            [leather * 1.12, leather, leather * 0.81, leather * 0.56, leather * 0.48],
            9,
        )
    m.tube(
        [
            [-0.041, s * 0.011, 0.027],
            [-0.017, -s * 0.011, 0.029],
            [0.014, -s * 0.019, 0.021],
            [0.029, -s * 0.021, 0.008],
        ],
        [0.017, 0.015, 0.013, 0.008],
        leather * 1.07,
        10,
    )


def crew(m):
    for i in (0, 1):
        skin = ["a56545", "ce8f6b"][i]
        hair = ["312822", "483325"][i]
        shirt = color(["a76b43", "526d71"][i])
        pants = color(["475055", "695f51"][i])

        def part(s, i=i):
            m.part("crew" + str(i) + s)

        part("chest")
        rows = [
            (0, 0, 0, 0.108, 0.15),
            (0.09, 0, 0, 0.125, 0.18),
            (0.135, 0, 0, 0.117, 0.161),
            (0.159, 0, 0, 0.129, 0.164),
            (0.173, 0, 0, 0.124, 0.16),
            (0.31, 0.013, 0, 0.138, 0.178),
            (0.4, 0.012, 0, 0.129, 0.19),
            (0.456, 0, 0, 0.103, 0.157),
            (0.49, 0, 0, 0.079, 0.086),
        ]
        workshirt(m, rows, shirt, i)
        m.rod([0, 0, 0.464], [0.019, 0, 0.57], [0.067, 0.056], color(skin) * 0.77, 18)
        m.rod([0, 0, 0.465], [0, 0, 0.512], [0.102, 0.078], shirt * 0.62, 18)
        for s in [-1, 1]:
            m.box(
                [0.134, 0.073 * s, 0.347], [0.011, 0.045, 0.059], shirt * 0.84, 0.3 * s
            )
            m.box(
                [0.138, 0.073 * s, 0.385], [0.014, 0.048, 0.016], shirt * 1.16, 0.3 * s
            )
            m.ball([0.154, 0.073 * s, 0.375], [0.004, 0.006, 0.006], "c0a068")
        for j in range(5):
            m.ball(
                [0.132 + 0.005 * j, 0, 0.187 + j * 0.06],
                [0.008, 0.007, 0.007],
                "765344",
            )
        m.ball([-0.017, 0, 0.035], [0.125, 0.166, 0.118], pants, 14, 8)
        part("face")
        head(m, i, skin, hair)
        for limb, length, hue in [
            ("sleeve", 0.318, shirt),
            ("fore", 0.294, color(skin)),
            ("thigh", 0.448, pants),
            ("calf", 0.426, pants),
        ]:
            part(limb)
            garment(m, limb, length, hue)
            if limb == "fore":
                m.rod([0, 0, 0], [0, 0, 0.081], [0.066, 0.061], shirt, 18)
                m.rod([0, 0, 0.065], [0, 0, 0.102], [0.066, 0.064], shirt * 1.12, 18)
                m.rod([0, 0, 0.223], [0, 0, 0.259], [0.041, 0.034], "746448", 14)
        part("boot")
        boot(m, i)
    for s in (-1, 1):
        m.part("glove" if s > 0 else "gloveR")
        glove(m, s)
    m.part("seedling")
    m.rod([0, 0, 0], [0, 0, 0.306], [0.012, 0.004], "757644", 6)
    m.ball([0, 0, 0.017], [0.084, 0.064, 0.031], "513b27", 9, 6)
    for j in range(16):
        m.leaf(
            np.array([0, 0, 0.121 + 0.011 * j]),
            xy(j * 2.4, 0.08, 0.069),
            0.017,
            "89a842",
            0.024 * UP,
            xy(j * 2.4 + 1.57),
        )
    m.part("dibble")
    m.rod([0, 0, -0.101], [0, 0, 0.095], 0.017, "93613b", 10)
    m.rod([0, 0, -0.143], [0, 0, -0.087], 0.011, "736e60", 8)
    m.tube(
        [[0, 0, -0.14], [0, 0, -0.186], [0, 0, -0.257]],
        [0.018, 0.039, 0.002],
        "abb4af",
        6,
    )


def tray(m):
    m.part("seedflat")
    m.box([0, 0, 0.014], [0.165, 0.264, 0.014], "3d3a30")
    for s in (-1, 1):
        m.box([s * 0.156, 0, 0.066], [0.009, 0.263, 0.047], "534435")
        m.box([0, s * 0.238, 0.058], [0.158, 0.006, 0.039], "604d32")
        for x in (-0.097, 0.097):
            m.box([x, s * 0.254, 0.098], [0.012, 0.026, 0.014], "645034")
        m.rod(
            [-0.097, s * 0.268, 0.101], [0.097, s * 0.268, 0.101], 0.014, "856844", 10
        )
    for i in range(3):
        for j in range(5):
            p = np.array([0.098 * (i - 1), 0.094 * (j - 2), 0.028])
            m.rod(p, p + 0.117 * UP, [0.033, 0.046], "32382e", 8)
            h = m.r.uniform(0.13, 0.26)
            m.rod(p + 0.117 * UP, p + (0.117 + h) * UP, 0.004, "635c26", 4)
            for n in range(8):
                a = n * 2.4 + i + j
                m.leaf(
                    p + (0.117 + h * (0.18 + n * 0.1)) * UP,
                    xy(a, 0.053, 0.064),
                    0.018,
                    m.r.choice(["6b8433", "96a532", "8b9e3f"]),
                    UP * 0.016,
                    xy(a + 1.57),
                )


def heron(m):
    m.part("wader")
    for s in (-1, 1):
        m.tube(
            [
                [0.027 * s, s * 0.056, -0.27],
                [-0.066 + 0.032 * s, s * 0.057, 0.223],
                [0.016, s * 0.062, 0.536],
            ],
            [0.011, 0.012, 0.019],
            "807358",
            8,
        )
        m.ball([-0.066 + 0.032 * s, s * 0.057, 0.223], [0.016, 0.015, 0.021], "6e5744")
    m.ball([-0.046, 0, 0.54], [0.293, 0.095, 0.105], "a5aca9", 25, 14)
    for s in (-1, 1):
        m.ball([-0.106, 0.053 * s, 0.577], [0.289, 0.066, 0.107], "797e80", 23, 14)
        m.ball([0.057, 0.081 * s, 0.586], [0.061, 0.021, 0.049], "85533b")
        # Fine coverts slope back over the longer, darker flight feathers.
        for row in range(3):
            for j in range(10):
                u = 0.5 + 0.5 * sin(2.84 * j + row)
                p = np.array(
                    [
                        0.088 - j * 0.023,
                        s * (0.092 + 0.024 * sin(j * 0.28)),
                        0.614 - row * 0.025 + 0.037 * sin(j * 0.3),
                    ]
                )
                m.leaf(
                    p,
                    [-0.104 - u * 0.037, s * 0.013, -0.03 - u * 0.026],
                    0.013,
                    color(["919a9b", "778286", "616c71"][row]) * (0.84 + 0.29 * u),
                    [0, s * 0.007, 0.013],
                    UP,
                    steps=5,
                )
        for i in range(12):
            p = np.array(
                [
                    0.118 - i * 0.018,
                    s * (0.063 + 0.036 * sin(i * 0.23)),
                    0.58 + 0.058 * sin(i * 0.27),
                ]
            )
            m.leaf(
                p,
                xy(3.14, 0.199 + i * 0.012, -0.049 - i * 0.008),
                0.031,
                ["889397", "6f7b81", "58636e", "3d4852"][i // 3],
                0.021 * UP,
                np.array([0.1, s * 0.36, 0.94]),
            )
    # Recurved neck. Fine breast streaks and the shoulder plumes follow its bends.
    spine = [
        [0.139, 0, 0.537],
        [0.237, 0, 0.593],
        [0.259, 0, 0.679],
        [0.219, 0, 0.774],
        [0.123, 0, 0.864],
        [0.099, 0, 0.997],
        [0.132, 0, 1.083],
        [0.215, 0, 1.109],
    ]
    radii = [0.1, 0.081, 0.062, 0.048, 0.039, 0.033, 0.034, 0.037]

    t = np.linspace(0, 7, 36)
    arc = CubicSpline(np.arange(8), spine)(t)
    rr = np.interp(t, np.arange(8), radii)
    m.tube(arc, rr, "cac4b4", 18)
    for j in range(8):
        a = (j - 3.5) * 0.24
        for i in range(4, 27, 3):
            p = arc[i] + xy(a, rr[i] * 0.93)
            m.leaf(
                p,
                arc[i - 3] - arc[i] + xy(a, 0.012),
                0.0046,
                ["63594d", "e6e0ce", "a79a81"][j % 3],
                xy(a, 0.007),
                xy(a + 1.57),
            )
    for i in range(9):
        p = np.array(spine[1]) + xy(i * 0.3 - 1.2, 0.074, 0.014)
        m.leaf(
            p,
            [0.04, -0.02, -0.124 - 0.072 * sin(i)],
            0.013,
            ["39414a", "eee8d1", "d3d0ba"][i % 3],
            [0.017, 0, 0],
            xy(1.57),
        )
    m.part("waderHead")
    m.ball([0.04, 0, 0.012], [0.094, 0.043, 0.044], "eee6d3", 19, 12)
    for s in (-1, 1):
        m.ball([0.014, 0.029 * s, 0.029], [0.084, 0.014, 0.014], "293340", 15)
        m.ball([0.078, 0.037 * s, 0.023], [0.012, 0.011, 0.012], "edbc4a")
        m.ball([0.08, 0.045 * s, 0.023], [0.006, 0.005, 0.006], "201a17")
        m.leaf(
            np.array([-0.042, 0.024 * s, 0.031]),
            [-0.166, s * 0.012, -0.072],
            0.009,
            "293443",
            [0, 0, 0.022],
            UP,
        )
    m.rod([0.116, 0, 0.012], [0.315, 0, -0.01], [0.021, 0.002], "dfa437", 9)
    m.rod([0.118, 0, -0.003], [0.314, 0, -0.011], [0.016, 0.002], "ba792c", 8)
    m.part("darner")
    m.rod([-0.067, 0, 0], [0.024, 0, 0], [0.002, 0.005], "2897a9", 6)
    m.ball([0.022, 0, 0], [0.009, 0.007, 0.008], "285445")
    m.part("wingpair")
    for s in (-1, 1):
        m.leaf(
            np.array([0.011, 0, 0]),
            [s * 0.019, 0.062, 0.003],
            0.007,
            "b8c6bc",
            [0, 0, 0.002],
            xy(0),
        )


def create():
    m = Model()
    crew(m)
    tray(m)
    heron(m)
    m.part("cplug")
    m.tube(
        [[-0.14, 0, 0], [-0.12, 0, 0], [0.064, 0, 0], [0.107, 0, 0], [0.14, 0, 0]],
        [0.048, 0.06, 0.06, 0.025, 0.021],
        "87aba7",
        12,
    )
    m.rod([0.133, 0, 0], [0.157, 0, 0], 0.025, "dc8139")
    m.part("plantbox")
    m.box([0, 0, 0], [0.156, 0.188, 0.115], "a07244")
    for s in (-1, 1):
        m.box([0.154 * s, 0, 0.055], [0.009, 0.19, 0.026], "d1ad81")
    return m
