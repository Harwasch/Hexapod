"""A shallow pad with protective casing. All loose survey gear has a closed base."""

from grade import WELL, foot
from shared.geometry import UP
from shared.tools import vessel

movable = ("basket", "cooler", "case", "pail", "chest")


def well(m, date):
    m.part("well")
    p = foot(*WELL)
    m.box(p + UP * 0.024, [0.462, 0.462, 0.066], "a29784")
    for d in [-0.13, 0.13]:
        for x in [-0.14, 0.14]:
            a = p + [x, d, 0.09]
            m.rod(a, a + 0.03 * UP, 0.018, "6c6051")
    m.box(p + UP * 0.104, [0.198, 0.185, 0.016], "777566")
    m.box(p + UP * 0.521, [0.105, 0.105, 0.404], "ad8235")
    for z, w, c in [
        (0.165, 0.03, "88602b"),
        (0.681, 0.035, "ded4af"),
        (0.881, 0.031, "765622"),
    ]:
        m.box(p + UP * z, [0.109, 0.109, w], c)
    m.rod(p + 0.918 * UP, p + 0.993 * UP, 0.071, "dedccc", 16)
    m.rod(p + 0.992 * UP, p + 0.998 * UP, 0.056, "393e3e", 16)
    if date == "sim":
        m.box(p + 0.993 * UP, [0.126, 0.127, 0.074], "8f6a38")
    else:
        m.box(p + [0, 0.131, 1.036], [0.119, 0.03, 0.12], "896834")
        m.box(p + [0, 0.098, 1.036], [0.099, 0.006, 0.09], "4d4a3a")
        m.rod(p + [-0.13, 0.11, 0.928], p + [0.13, 0.11, 0.928], 0.024, "585449")
    for s, t in [(1, -1), (1, 1), (-1, 1)]:
        a = p + [s * 0.567, t * 0.578, 0]
        m.rod(a, a + 0.806 * UP, 0.062, "ac8440", 14)
        m.rod(a + UP * 0.636, a + 0.712 * UP, 0.063, "e4d9ba", 14)
        m.rod(a + UP * 0.806, a + 0.83 * UP, [0.064, 0.023], "77674e", 14)


def case(m, name, x, y, c, h, w, b, top):
    p = foot(x, y)
    m.part(name)
    m.box(p + UP * h * 0.5, [w, b, h * 0.5], c)
    m.box(p + UP * (h + 0.015), [w + 0.012, b + 0.012, 0.036], top)
    for s in [-1, 1]:
        m.box(
            p + [w * 0.62 * s, -b - 0.014, h - 0.014], [0.029, 0.009, 0.047], "a7a79e"
        )
        m.box(p + [w * s, 0, h * 0.69], [0.013, b * 0.44, 0.021], "383832")
    for j in [-1, 1]:
        m.box(p + [j * 0.109, 0, h + 0.068], [0.012, 0.023, 0.019], "433f3a")
    m.box(p + UP * (h + 0.084), [0.119, 0.023, 0.012], "373831")


def supplies(m, date):
    well(m, date)
    case(m, "cooler", 7.1, 5.07, "487684", 0.334, 0.296, 0.176, "d4d2c0")
    case(m, "case", 7.21, 6.46, "a27d39", 0.208, 0.295, 0.211, "986b2b")
    m.part("pail")
    vessel(m, foot(9.62, 5.21), 0.162, 0.351, "bbb8a2")
    if date == "sim":
        m.part("basket")
        vessel(m, foot(1.37, 4.56), 0.273, 0.644, "64746e")
        case(m, "chest", 4.81, 6.21, "667359", 0.398, 0.459, 0.236, "434d3e")
