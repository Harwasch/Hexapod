from math import pi

from geometry import X, Z, box, cyl, face, lathe, mesh, rot, screw, select, shadow


def model():
    select("gauge")
    center = (0, 0, 50)
    # Deep drawn back, rolled lip, gasket and the inner chamfer of the bezel.
    lathe(
        "steel",
        center,
        [
            (112, -62),
            (129, -62),
            (135, -60),
            (138, -56),
            (139, -51),
            (139, 14),
            (137, 18),
        ],
        X,
        96,
    )
    cyl("alloy", (-62, 0, 50), 117, 3, 1, X, 64)
    cyl("steel", (-64, 0, 50), 109, 3, 1, X, 64)
    lathe("rubber", center, [(138, 12), (140, 14), (140, 21)], X, 80)
    lathe(
        "chrome",
        center,
        [
            (139, 18),
            (142, 18.5),
            (144, 21),
            (144, 36),
            (143.5, 39),
            (142, 41.5),
            (139, 43),
            (135, 43.5),
            (132, 43),
            (130, 41),
            (129, 38),
            (129, 35),
        ],
        X,
        112,
    )
    lathe("rubber", center, [(131, 37), (127, 37), (126, 34), (126, 32)], X, 96)
    lathe("steel", center, [(127, 34), (125, 31), (122, 22), (119, 20)], X, 96)
    face("print", (20, 0, 50), 123, X, 112)
    for y in [-25, 25]:
        screw((20.6, y, 17), 3.15, X)
    cyl("black", (23, -77, -27), 2, 6, 0.45, X, 12)
    # Vent plug and brass socket with a wrench hex, thread runout and bore.
    cyl("rubber", (-22, 0, 190), 14, 7, 2, n=32)
    cyl("carbon", (-22, 0, 194), 10, 2, 0.7, n=24)
    box("rubber", (-22, 0, 195), (15, 2, 1), 0.4)
    cyl("black", (-15, 0, -91), 34, 15, 2)
    cyl("brass", (-15, 0, -111), 32, 32, 2, rot(pi / 6), 6)
    lathe(
        "brass",
        (-15, 0, 0),
        [
            (9, -175),
            (17, -175),
            (19, -173),
            (19, -136),
            (18, -135),
            (18, -130),
            (26, -128),
            (27, -126),
        ],
        Z,
        40,
    )
    lathe("void", (-15, 0, 0), [(9, -155), (9, -175)], Z, 24)
    for i in range(10):
        lathe(
            "brass",
            (-15, 0, -173 + i * 3.4),
            [(18.8, 0), (21, 1.3), (21, 1.9), (18.8, 3.4)],
            Z,
            32,
            pitch=3.4,
        )
    shadow((-15, 0, -175.3), 100, 96)
    select("needle")
    cyl("black", (-2, 0, 0), 11, 5, 1, X)
    mesh(
        "red",
        (0, 0, 0),
        X,
        [
            (-3.7, -28, 0),
            (3.7, -28, 0),
            (3, 20, 0),
            (0.65, 108, 0),
            (-0.65, 108, 0),
            (-3, 20, 0),
        ],
        [(0, 1, 2, 3, 4, 5)],
    )
    cyl("black", (2, 0, 0), 10, 5, 1.5, X)
    cyl("chrome", (4, 0, 0), 6, 2, 0.7, X)
    cyl("carbon", (5, 0, 0), 4.5, 1, 0.3, X)
    select("cast")
    mesh(
        "void",
        (-7, 4, -4),
        X,
        [(-4, -28, 0), (4, -28, 0), (1, 109, 0), (-1, 109, 0)],
        [(0, 1, 2, 3)],
    )
    select("glass")
    lathe(
        "glass",
        center,
        [(127, 35), (95, 36.4), (58, 37.35), (19, 37.8), (0, 37.85)],
        X,
        96,
    )
