"""Wall or desk thermo-hygrometer. All dimensions in mm."""

from math import pi

from geometry import X, box, decal, face, panel, rot, screw, select, shadow


def model():
    select("puck")
    back = rot(pi) @ X
    side = rot(pi / 2, "X")
    # Removable mounting plate and a split warm-white injection moulding.
    panel("coat", (-10, 0, 0), 71, 71, 3, 10, 1)
    panel("satin", (-6.85, 0, 0), 78, 78, 6.3, 11, 1.6, n=12, steps=4)
    panel("coat", (-3.65, 0, 0), 77.8, 77.8, 0.95, 11, 0.3)
    panel("satin", (3.7, 0, 0), 78, 78, 14.6, 11, 3.2, n=14, steps=5)
    for z in (-25, 25):
        screw((-11.6, 0, z), 1.8, back)
    panel("flange", (-11.5, 0, 0), 42, 30, 0.8, 5, 0.25, back)
    panel("satin", (-12, 0, 0), 41, 29, 1, 4, 0.35, back)
    panel("boot", (-12.5, 0, 10), 12, 2, 0.5, 0.85, 0.2, back, n=4, steps=2)
    # Capacitive cell breathing slots, reset and a recessed side key.
    for i in range(9):
        z = -24 + 3.6 * i
        panel("coat", (3.2, -39, z), 7.9, 1.9, 0.25, 0.93, 0.09, side, n=4, steps=1)
        panel("boot", (3.2, -39.12, z), 7.6, 1.4, 0.18, 0.68, 0.07, side, n=4, steps=1)
        box("void", (3.2, -39.24, z + 0.31), (6.8, 0.09, 0.6))
    face("guard", (3, -39.1, 12), 1.25, side, 32)
    face("void", (3, -39.2, 12), 0.83, side, 24)
    panel("trim", (3, -39, 23), 5.6, 11, 0.9, 2.6, 0.32, side)
    panel("satin", (3, -39.6, 23), 4.8, 10, 1.4, 2.25, 0.56, side)
    panel("trim", (11, 0, 2), 65, 41, 0.9, 6, 0.39)
    panel("glass", (11.35, 0, 2), 64, 40, 1.1, 5.7, 0.46, n=10)
    decal("lcd", (12, 0, 2), 57, 28.5, X)
    for i in range(-4, 5):
        face("flange", (11.05, i * 2.5, -28), 0.88, X, 16)
        face("boot", (11.1, i * 2.5, -28), 0.64, X, 16)
    select("glass")
    panel("glass", (12, 0, 2), 63, 39, 0.38, 5.35, 0.14, n=8, steps=2)
    shadow((0, 0, -39.3), 41, 63)
