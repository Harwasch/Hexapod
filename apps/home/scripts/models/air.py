"""Ventilated particulate monitor with a perforated sampling head."""

from math import pi

from geometry import X, Z, box, face, lathe, panel, rot, screw, select, shadow


def model():
    select("air")
    neg = rot(pi / 2, "X")
    rear = rot(pi) @ X
    panel("boot", (-27, 0, 0), 139, 161, 6, 17, 2, n=6, steps=2)
    panel("flange", (-16, 0, 0), 152, 177, 20, 20, 4, n=10)
    panel("trim", (-5, 0, 0), 150, 175, 4, 20, 1.4)
    panel("satin", (11, 0, 0), 154, 178, 30, 21, 6, n=14, steps=5)
    # The dust filter slides into the recessed side, beneath the outer cover.
    for s in [-1, 1]:
        A = neg if s < 0 else rot(-pi / 2, "X")
        for i in range(10):
            panel(
                "trim",
                (10, 77 * s, 57 - i * 6.5),
                15,
                2.8,
                0.65,
                1.36,
                0.24,
                A,
                n=3,
                steps=1,
            )
    for i in range(-5, 6):
        panel("boot", (-16, i * 9, 88.55), 9, 3, 0.6, 1.4, 0.2, Z, n=3, steps=1)
    for y in [-54, 54]:
        for z in [-65, 65]:
            screw((-30.1, y, z), 3.6, rear)
    panel("trim", (-30, 0, -53), 38, 18, 1, 4, 0.4, rear, n=4)
    panel("alloy", (-30.55, 0, -53), 17, 7, 1, 3, 0.4, rear, n=4)
    panel("void", (-31.2, 0, -53), 15, 5.6, 1, 2.5, 0.4, rear, n=4)
    box("black", (-32, 0, -53), (1, 11, 1.5))
    # Light guide under the grill rim.
    c = (0, 0, 28)
    lathe("coat", c, [(49, 25), (49, 26), (48, 27), (47, 27), (46, 25)], X, 96)
    lathe("boot", c, [(47, 26), (46, 28), (45, 28), (43, 27), (42, 26)], X, 96)
    lathe("light", c, [(45, 27), (45, 28), (44, 29), (42.5, 29), (41.5, 28)], X, 96)
    lathe(
        "trim", c, [(42, 28), (41, 30), (40, 31), (38, 31), (37, 30), (37, 28)], X, 96
    )
    face("grille", (29, 0, 28), 38, X, 96)
    for i in range(4):
        z = -34 - 11 * i
        panel("coat", (26, 0, z), 112, 8, 1.2, 3.95, 0.45, n=5, steps=1)
        panel("void", (26.6, 0, z + 0.2), 109, 6.5, 0.65, 3.15, 0.25, n=5, steps=1)
        # Inset baffles visible through the louvres in close-up.
        for y in [-36, -18, 0, 18, 36]:
            box("trim", (27.05, y, z), (0.2, 1.7, 6))
        box(
            "satin", (27.7, 0, z + 3.35), (4.8, 104, 3.2), 1.4, rot(-0.34, "Y"), steps=2
        )
    # Side service hatch with captive screws.
    panel("trim", (-16, -76, -36), 13, 50, 1, 4, 0.4, neg, n=3, steps=1)
    for z in (-54, -18):
        screw((-16, -76.55, z), 2.5, neg)
    for y in [-49, 49]:
        panel("boot", (0, y, -89.4), 32, 12, 2, 5, 0.85, Z, n=5, steps=2)
    shadow((0, 0, -91), 97, 128)
