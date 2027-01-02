"""Silhouette tiles for small leaves. Greys encode light and shade on the leaf blade.

An 8 px square in the light map per shoot, so scanning one never paints another.
Its column selects one of sixteen high-resolution silhouettes in the atlas corner.
"""

from math import cos, sin
from random import Random

import numpy as np
from PIL import Image, ImageDraw

from geometry import UP, unit, xy


def silhouettes():
    rng = Random(8354)
    r = rng.uniform
    image = Image.new("L", (2048, 2048))
    for i in range(16):
        im = Image.new("L", (512, 512))
        draw = ImageDraw.Draw(im)
        cotton = 8 <= i < 12
        shrub = i >= 12

        def px(p):
            return tuple((p * 512).astype(int))

        def vein(a, b, rgb, w=2, draw=draw):
            draw.line((px(a), px(b)), fill=rgb, width=w)

        def leaf(p, theta, draw=draw, cotton=cotton):
            # Twig spans about 46 cm, leaves 5-10 cm by 1-2.6 cm on willow.
            l = r(0.094, 0.146) if cotton else r(0.11, 0.209)
            w = l * (r(0.34, 0.46) if cotton else r(0.078, 0.15))
            axis = np.array([sin(theta), cos(theta)])
            side = axis[::-1] * [-1, 1]
            e = p + axis * l
            h = p + axis * l * (0.31 if cotton else 0.53) + side * w * r(-0.5, 0.5)
            rgb = rng.randint(128, 226)
            for j in [-1, 1]:
                polygon = [
                    p,
                    p + axis * l * 0.1 + side * w * j * (0.75 if cotton else 0.25),
                    h + side * w * j,
                    h * 0.55 + e * 0.45 + side * w * j * (0.54 if cotton else 0.76),
                    e,
                ]
                draw.polygon([px(v) for v in polygon], fill=rgb + j * 22)
            vein(p, h, min(255, rgb + 44), 1)

        def branch(p, angle, l, count, fork):
            for j in range(count):
                theta = angle + r(-0.16, 0.16)
                q = p + np.array([sin(theta), cos(theta)]) * l / count
                vein(p, q, 126 if fork else 152, 4 if fork else 2)
                s = (-1) ** j
                if fork and j % 2 == 0 and j < count - 3:
                    branch(q, angle + s * r(0.49, 0.96), r(0.185, 0.33), 7, False)
                else:
                    leaf(q, angle + s * r(0.52, 1.37))
                p = q
            leaf(p, angle)

        branch(np.array([0.5, 0.008]), r(-0.077, 0.077), r(0.73, 0.82), 15, True)
        if shrub:
            branch(np.array([0.5, 0.016]), r(-0.32, 0.32), 0.59, 11, False)
        image.paste(im, ((i % 4) * 512, (i // 4) * 512))
    return image.resize((512, 512), Image.Resampling.LANCZOS)


def sprig(m, p, vec, kind, tint):
    # Bend at the midrib so shoots do not disappear edge-on.
    r = m.r
    variant = {"willow": 0, "cotton": 8, "mulefat": 12}[kind] + r.randrange(
        8 if kind == "willow" else 4
    )
    width = 0.49 * np.linalg.norm(vec)
    side = unit(np.cross(vec, xy(r.random() * 6.28, 1, r.uniform(-1, 1)))) * width
    curve = UP * r.uniform(0.01, 0.08)
    rows = []
    cols = []
    for s in (0, 0.47, 1):
        q = p + vec * s + curve * (4 * s * (1 - s))
        rows.append([q - side, q + side])
        cols.append(tint * (0.71 + 0.49 * s))
    m.chart(rows, cols, "twig", size=variant)
