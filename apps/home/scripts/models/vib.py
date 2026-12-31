"""Stud-mounted pickup on a painted bearing pedestal."""

from math import cos, pi, sin, tau

from geometry import (
    X,
    Z,
    box,
    cable,
    cyl,
    face,
    lathe,
    panel,
    rot,
    select,
    shadow,
)
from mathutils import Vector
from mathutils.geometry import interpolate_bezier


def model():
    select("vib")
    # Cast foot, clamping bolts and machined bearing seats.
    panel("satin", (0, 0, -66), 36, 104, 11, 5, 1.8, Z)
    for s in [-1, 1]:
        cyl("alloy", (0, s * 41, -60), 8, 1.7, 0.36, n=32)
        cyl("steel", (0, s * 41, -56), 6.75, 7, 0.65, n=6)
        face("black", (0, s * 41, -52.45), 3.25, Z, 6)
    box("satin", (0, 0, -55), (28, 53, 14), 2.1, steps=3)
    for s in [-1, 1]:
        box("satin", (0, s * 26, -51), (12, 10, 25), 1.6, rot(s * 0.48, "X"), steps=3)
    c = (0, 0, -38)
    lathe(
        "satin",
        c,
        [
            (17, -16),
            (26, -16),
            (28, -15),
            (29, -13),
            (29, 13),
            (28, 15),
            (26, 16),
            (17, 16),
            (16, 15),
            (16, -15),
            (17, -16),
        ],
        X,
        72,
    )
    for s in [-1, 1]:
        A = X if s > 0 else rot(pi) @ X
        lathe(
            "flange",
            c,
            [(19, 13), (20, 15), (20, 16.6), (19, 17.5), (17, 17.5), (17, 16)],
            A,
            60,
        )
        lathe("boot", c, [(17.3, 15), (17.3, 17.2), (14, 17.2), (13, 16)], A, 64)
        lathe("steel", c, [(14, 15), (14, 19), (13, 20), (10.7, 20), (10, 19)], A, 64)
    lathe("black", c, [(10.1, 19.1), (10, 18), (10, -18), (10.1, -19.1)], X, 64)
    # Ground mounting pad and a threaded stud with wrench flats.
    cyl("satin", (0, 0, -11), 14, 6, 1, n=48)
    cyl("flange", (0, 0, -7), 12, 2.4, 0.5, n=48)
    cyl("steel", (0, 0, -5), 5, 6, 0.4, n=24)
    cyl("alloy", (0, 0, -4), 10, 2.3, 0.35, n=48)
    cyl("flange", (0, 0, 0.6), 12.7, 7, 0.72, n=6)
    cyl("black", (0, 0, 4.25), 10.25, 0.7, 0.15, n=48)
    lathe(
        "steel",
        (0, 0, 0),
        [(10, 4.5), (10.8, 5), (10.8, 24), (10.5, 25), (10, 25.6), (8, 25.6)],
        Z,
        72,
    )
    for z in (7, 22):
        cyl("alloy", (0, 0, z), 10.88, 1, 0.22, n=56)
    cyl("trim", (0, 0, 26), 8.4, 2, 0.52, n=48)
    cyl("steel", (0, 0, 29.7), 7.6, 6.2, 0.5, n=48)
    for i in range(24):
        a = i * tau / 24
        cyl("alloy", (7.52 * cos(a), 7.52 * sin(a), 30), 0.38, 4.45, n=6)
    cyl("boot", (0, 0, 37), 7, 9, 0.88, n=48)
    cyl("boot", (0, 0, 44.8), 4.2, 11, 0.67, n=32)
    for i in range(4):
        cyl("trim", (0, 0, 42 + i * 2), 6.2 - i * 0.53, 1.65, 0.38, n=26)
    path = [(0, 0, 49), (0, 0, 75), (0, 45, 73), (-7, 51, 18)]
    cable("boot", interpolate_bezier(*map(Vector, path), 40), 2.95, 14)
    A = Vector((-0.12, 0.1, -1)).to_track_quat("Z", "Y").to_matrix()
    end = Vector(path[-1])
    for ink, h, r, q in [
        ("boot", 1, 4.1, 7),
        ("guard", 6, 5.6, 6),
        ("flange", 9, 6, 4),
        ("black", 12, 4.5, 4),
    ]:
        cyl(ink, end + A @ Vector((0, 0, h)), r, q, 0.5, A, 24)
    for h in [-1, 1]:
        cyl("brass", end + A @ Vector((h * 1.7, 0, 14.55)), 0.62, 1.25, 0.11, A, 12)
    cyl("anodised", (0, 0, 25.76), 8.7, 0.57, 0.16, n=48)
    shadow((0, 0, -72), 42, 76)
