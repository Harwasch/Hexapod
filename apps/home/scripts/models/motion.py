"""PIR motion detector and matched contact and magnet."""

from math import cos, pi, sin

from geometry import X, Z, box, face, mesh, panel, rot, screw, select, shadow
from mathutils import Vector


def lens():
    # A bent sheet of polyethylene, trimmed to a rectangular seat. Vertical
    # end rolls continue the cylindrical section into the mount.
    vs, fs, normals, uv = [], [], [], []
    profile = [
        (-33, 0, -1.57),
        (-32.5, 0.7, -1),
        (-31.2, 0.98, -0.3),
        (-30, 1, 0),
        (30, 1, 0),
        (31.2, 0.98, 0.3),
        (32.5, 0.7, 1),
        (33, 0, 1.57),
    ]
    for row, (z, k, b) in enumerate(profile):
        for i in range(49):
            a = 2.25 * (i / 48 - 0.5)
            vs.append((29 + (cos(a) - cos(1.125)) * 36 * k, 39 + 36 * sin(a), 10 + z))
            normals.append(Vector((cos(a) * cos(b), sin(a) * cos(b), sin(b))))
            uv.append((i / 48, 0.5 - z / 66))
            if row and i:
                j = len(vs) - 1
                fs.append((j - 50, j - 49, j, j - 1))
    mesh("fresnel", (0, 0, 0), Z, vs, fs, uv, custom_normals=normals)


def model():
    select("motion")
    back = rot(pi) @ X
    side = rot(pi / 2, "X")
    panel("coat", (-23, 39, 0), 73, 133, 9, 13, 2)
    panel("satin", (-13, 39, 0), 82, 142, 16, 16, 4, n=10)
    panel("flange", (-5, 39, 0), 81, 141, 1.8, 16, 0.65)
    panel("satin", (11.8, 39, 0), 82, 142, 32, 16, 7, n=12, steps=5)
    panel("coat", (27.6, 39, 10), 70, 72, 3, 6, 1.4)
    panel("trim", (28.6, 39, 10), 67, 68, 1.4, 4, 0.6)
    lens()
    panel("trim", (27.9, 39, 56), 17, 6, 1, 2.9, 0.4)
    panel("glass", (28.45, 39, 56), 15, 4.7, 0.9, 2.25, 0.39)
    panel("light", (29, 39, 56), 12, 3, 1, 1.45, 0.4)
    # Lower retaining catch and two recessed fasteners.
    for y in [14, 64]:
        face("coat", (27.9, y, -53), 3.35, X, 32)
        face("trim", (28, y, -53), 2.64, X, 32)
        screw((28.2, y, -53), 2.35, X, 20)
    panel("coat", (28, 39, -54), 20, 5, 1.2, 2.4, 0.4)
    panel("boot", (28.6, 39, -54), 14, 2, 1, 0.98, 0.35)
    for z in [-48, 48]:
        screw((-27.7, 39, z), 3, back)
    for i in [-1, 1]:
        panel("satin", (-17, 39 + i * 17, 0), 14, 60, 26, 6, 2, back, n=5, steps=2)
    for z in [-35, -28, -21]:
        panel("guard", (7, -2, z), 11, 2, 0.8, 0.92, 0.31, side, n=4, steps=2)
    # Two independently mounted housings. Aligned witness marks face out.
    for y, w, h, d in [(-45, 32, 95, 26), (-83, 16, 66, 18)]:
        z = h / 2 - 71
        panel("coat", (-10, y, z), w - 2, h - 2, 4, 5, 1, n=6, steps=2)
        panel("flange", (-8, y, z), w - 1, h - 1, 2, 5, 0.65, n=5, steps=2)
        panel("satin", (d / 2 - 7, y, z), w, h, d, 7, 3.8, n=9, steps=4)
        # The cover snaps over the fixing screws on the mounting shoe.
        panel(
            "coat", (0, y - w / 2, z - h * 0.23), 8, 11, 1, 2, 0.4, side, n=4, steps=2
        )
        panel(
            "flange",
            (0.2, y - w / 2 - 0.6, z - h * 0.23),
            6,
            8,
            0.5,
            1,
            0.18,
            side,
            n=4,
            steps=1,
        )
        panel(
            "trim",
            (0.2, y - w / 2 - 0.85, z - h * 0.23 + 2),
            5,
            1.4,
            0.35,
            0.69,
            0.14,
            side,
            n=3,
            steps=1,
        )
        edge = 1 if w < 20 else -1
        box("guard", (d - 6.9, y + edge * (w / 2 - 6), -34), (0.4, 5, 1.6))
        for a in [-1, 1]:
            screw((-12.3, y, z + a * (h / 2 - 11)), 2, back)
    face("guard", (19.25, -45, 11), 2.4, X, 32)
    face("light", (19.4, -45, 11), 1.55, X, 24)
    shadow((2, 39, -71.6), 79, 94)
    shadow((0, -60, -71.6), 45, 74)
