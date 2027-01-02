"""Silhouette tiles for small leaves. Greys encode light and shade on the leaf blade.

An 8 px square in the light map per shoot, so scanning one never paints another.
Its column selects one of sixteen high-resolution silhouettes in the atlas corner.
"""

from itertools import pairwise
from math import cos, sin
from random import Random

import numpy as np
from PIL import Image, ImageDraw

from .geometry import UP, unit, xy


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
            # Each stem bears its own blades. Narrow, alternate willow
            # blades along one whip. Separate petioles for the cottonwood.
            length = r(0.131, 0.196) if cotton else r(0.15, 0.222)
            width = length * (r(0.35, 0.47) if cotton else r(0.071, 0.103))
            axis = np.array([sin(theta), cos(theta)])
            side = axis[::-1] * [-1, 1]
            start = p + axis * (0.047 if cotton else 0.013)
            vein(p, start, 170, 3)
            bend = side * width * r(-0.72, 0.72) * (0.28 if cotton else 1)
            rgb = rng.randint(143, 218)
            ts = np.linspace(0, 1, 10)
            rib = [start + axis * length * t + bend * 4 * t * (1 - t) for t in ts]
            for s in (-1, 1):
                edge = []
                for point, t in zip(rib, ts):
                    w = (
                        min(6 * t, 1.23 * (1 - t))
                        if cotton
                        else sin(t * 3.14159) ** 0.84
                    )
                    edge.append(point + s * side * width * w)
                draw.polygon([px(v) for v in rib + edge[::-1]], fill=rgb + s * 24)
            for a, b in pairwise(rib):
                vein(a, b, min(255, rgb + 36), 1)

        p = np.array([0.5, 0.003])
        count = rng.randint(7, 10) if cotton else rng.randint(13, 17)
        lean = r(-0.14, 0.14)
        for j in range(count):
            t = (j + 1) / count
            angle = lean + 0.19 * t * sin(i + 1.83 * t) + r(-0.052, 0.052)
            q = p + np.array([sin(angle), cos(angle)]) * (
                (0.74 + 0.12 * sin(3.11 * j + i)) / count
            )
            vein(p, q, 144 + int(32 * t), max(4, int(7 - 3 * t)))
            opening = r(0.92, 1.46) if cotton else r(0.72, 1.44) - 0.36 * t
            if shrub:
                opening *= 0.8
            leaf(q, angle + (-1) ** j * opening)
            p = q
        leaf(p, lean)
        # Small laterals splay away from the main leader, leaving a clear
        # channel between shoots. A mixture of single and forked tips
        # preserves the fine silhouette without making the crown transparent.
        for s in (-1, 1):
            if not cotton and ((i % 4 == 0) or (i % 4 == 1 and s > 0)):
                continue
            p = np.array([0.5, 0.033 if s < 0 else 0.12])
            q = p + np.array([s * r(0.22, 0.28), r(0.182, 0.27)])
            vein(p, q, 133, 5)
            p = q
            for j in range(5 if cotton else 8):
                angle = lean + 0.18 * s - 0.082 * j * s
                q = p + np.array([sin(angle), cos(angle)]) * r(0.037, 0.056)
                vein(p, q, 167, 4)
                if j % 2 == 0 or not cotton:
                    leaf(q, angle + s * (1 if j % 2 == 0 else -0.75) * r(0.56, 0.99))
                p = q
            leaf(p, angle)
        image.paste(im, ((i % 4) * 512, (i // 4) * 512))
    return image.resize((512, 512), Image.Resampling.LANCZOS)


def sprig(m, p, vec, kind, tint):
    # Bend at the midrib so shoots do not disappear edge-on.
    r = m.r
    variant = {"willow": 0, "cotton": 8, "mulefat": 12}[kind] + r.randrange(
        8 if kind == "willow" else 4
    )
    willow = kind == "willow"
    if willow:
        vec = unit(vec - UP * 0.093) * (0.325 + 0.346 * np.linalg.norm(vec))
    elif kind == "cotton":
        vec = unit(vec) * (0.164 + 0.51 * np.linalg.norm(vec))
    width = (0.48 if willow else 0.46) * np.linalg.norm(vec)
    side = unit(np.cross(vec, xy(r.random() * 6.28, 1, r.uniform(-1, 1)))) * width
    curve = UP * r.uniform(0.009, 0.052) * (1.34 if willow else 0.56)
    rows = []
    cols = []
    for s in (0, 0.47, 1):
        q = p + vec * s + curve * (4 * s * (1 - s))
        rows.append([q - side, q + side])
        cols.append(tint * (0.71 + 0.49 * s))
    m.chart(rows, cols, "twig", size=variant)
