"""Procedural material atlas and prefiltered linear studio radiance, CPU only."""

import sys
from math import cos, radians, sin
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from surfaces import finishes, patches

output = Path(sys.argv[1])
asset = sys.argv[2]
rng = np.random.default_rng(34)


def text(draw, p, value, size, ink="#17191e", bold=False):
    font = ImageFont.truetype("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf", size)
    draw.text(p, value, fill=ink, font=font, anchor="mm")


def dial(base, orm):
    d = ImageDraw.Draw(base)
    d.rectangle((0, 0, 767, 767), "#f3f2ea")
    y, x = np.mgrid[:768, :768] - 384
    r = np.hypot(x, y)
    orm[:768, :768, 0] = 255 - 130 * np.exp(-np.maximum(0, 369 - r) * 0.052)
    # The outer scale reads bar, the smaller red scale is psi.
    ink = "#121619"
    red = "#ad3428"

    def at(a, r):
        t = radians(a)
        return (384 + r * sin(t), 384 - r * cos(t))

    for i in range(101):
        a = -135 + 2.7 * i
        half = i % 5 == 0
        major = i % 10 == 0
        d.line(
            [at(a, 344), at(a, 303 if major else 315 if half else 326)],
            ink,
            7 if major else 4 if half else 3,
        )
        if major:
            text(d, at(a, 269), str(i // 10), 48, ink, True)
    for i in range(73):
        a = -135 + i * 2 * 270 / 145.038
        d.line(
            [at(a, 224), at(a, 199 if i % 10 == 0 else 207 if i % 5 == 0 else 214)],
            red,
            4 if i % 5 == 0 else 2,
        )
        if i % 10 == 0:
            text(d, at(a, 172), str(i * 2), 27, red)
    d.arc((160, 160, 608, 608), 135, 405, red, 3)
    text(d, (384, 278), "psi", 29, red)
    text(d, (384, 555), "bar", 44, ink, True)
    d.line([(341, 605), (427, 605)], ink, 2)
    text(d, (384, 641), "PRESSURE", 22, ink)
    d.polygon([at(135, 353), at(131, 362), at(139, 362)], red)


def atlas():
    rgb = np.zeros((1024, 1024, 3), float) + 120
    orm = np.full_like(rgb, [255, 110, 0])
    normal = np.full_like(rgb, [128, 128, 255])
    materials = finishes.copy()
    if asset == "drone":
        materials["satin"] = ("c8cccf", 0.365, 0, "")
        materials["boot"] = ("20252a", 0.63, 0, "")
        materials["guard"] = ("535c64", 0.38, 0.26, "")
        materials["trim"] = ("2e3339", 0.55, 0.13, "")
        materials["coat"] = ("383d41", 0.59, 0.12, "powder")
    if asset == "camera":
        materials["flange"] = ("b3b9bf", 0.45, 0.42, "")
    for name, (color, rough, metal, finish) in materials.items():
        x, y, w, h = patches[name]
        region = np.s_[y : y + h, x : x + w]
        srgb = list(bytes.fromhex(color))
        rgb[region] = srgb
        orm[region] = [255, 255 * rough, 255 * metal]
        noise = rng.normal(size=(h, w))
        bump = noise * 2
        if finish == "brush":
            bump += rng.normal(size=(h, 1)) * 6
            rgb[region] += bump[:, :, None] * 0.9
        if finish == "grain":
            bump *= 3
            rgb[region] += noise[:, :, None] * 3
        if finish == "polish":
            j, i = np.mgrid[:h, :w]
            r = np.hypot((i - 74) * 0.8, j - 48 + 6 * np.sin(i * 0.11))
            oils = (1 + np.sin(1.6 * r)) * np.exp(-((r / 35) ** 2))
            orm[region][:, :, 1] += oils * 13
            bump *= 0.28
        if finish == "powder":
            # Powder grain varies roughness only. The press tooling defines the normals.
            orm[region][:, :, 1] += noise * 1.25
        elif finish:
            dy, dx = np.gradient(bump)
            normal[region][:, :, 0] += dx
            normal[region][:, :, 1] += dy
            orm[region][:, :, 1] += bump * 1.45
    base = Image.fromarray(np.clip(rgb, 0, 255).astype("uint8"))
    if asset == "gauge":
        dial(base, orm)
    if asset == "camera":
        y, x = np.mgrid[:768, :768] - 384
        r = np.hypot(x, y) / 374
        flare = np.exp(-((x + 134) ** 2 + (y + 167) ** 2) / 6000)
        crescent = np.exp(-((r - 0.68) ** 2) / 0.018) * np.maximum(0, y / 260)
        rgb[:768, :768] = (
            [6, 8, 14]
            + np.exp(-((r - 0.8) ** 2) / 0.09)[:, :, None] * [16, 29, 49]
            + flare[:, :, None] * [110, 160, 182]
            + crescent[:, :, None] * [18, 46, 31]
        )
        base = Image.fromarray(np.clip(rgb, 0, 255).astype("uint8"))
        orm[:768, :768] = [255, 27, 65]
        normal[:768, :768, 0] += x * 0.118
        normal[:768, :768, 1] += y * 0.118
        d = ImageDraw.Draw(base)
        d.rectangle((768, 0, 1023, 255), "#a9aaa7")
        text(d, (896, 128), "IN   +   −", 43)
        base.paste(
            base.crop((768, 0, 1024, 256)).resize((256, 830)).crop((0, 287, 256, 543)),
            (768, 0),
        )
        orm[:256, 768:] = [210, 128, 0]
    if asset == "lidar":
        y, x = np.mgrid[:768, :768] - 384
        r = np.hypot(x, y)
        rgb[:768, :768] = [130, 137, 143] + (
            np.sin(r * 1.24) * 5 + rng.normal(size=r.shape) * 2
        )[:, :, None]
        base = Image.fromarray(np.clip(rgb, 0, 255).astype("uint8"))
        d = ImageDraw.Draw(base)
        d.ellipse((36, 36, 732, 732), outline="#232a30", width=5)
        for i in range(72):
            a = radians(i * 5)
            length = 30 if i % 6 == 0 else 13
            d.line(
                [(384 + s * cos(a), 384 + s * sin(a)) for s in [332, 332 - length]],
                "#c3c8c8",
                4 if i % 6 == 0 else 2,
            )
        d.polygon([(678, 384), (630, 409), (630, 359)], "#f0ac50")
        text(d, (571, 384), "0°", 42, "#eef2ee")
        orm[:768, :768] = [255, 107, 122]
    if asset == "drone":
        y, x = np.mgrid[:768, :768] - 384
        r = np.hypot(x, y)
        grain = rng.normal(size=r.shape)
        rgb[:768, :768] = [49, 54, 58] + grain[:, :, None] * 3
        base = Image.fromarray(np.clip(rgb, 0, 255).astype("uint8"))
        d = ImageDraw.Draw(base)
        for rad, col, w in [
            (334, "#191c1f", 5),
            (314, "#636967", 2),
            (277, "#d2d3c9", 6),
            (264, "#16191d", 3),
            (199, "#858888", 2),
        ]:
            d.ellipse(
                (384 - rad, 384 - rad, 384 + rad, 384 + rad), outline=col, width=w
            )
        for i in range(48):
            a = radians(i * 7.5)
            d.line(
                [
                    (384 + s * cos(a), 384 + s * sin(a))
                    for s in [288, 308 if i % 3 == 0 else 298]
                ],
                "#cecebf",
                4,
            )
        for j in [-1, 1]:
            for i in [-1, 1]:
                a, b = 384 + i * 304, 384 + j * 304
                for k in range(5):
                    d.line(
                        [
                            (a - i * 92, b - j * (22 + k * 14)),
                            (a - i * 45, b - j * (69 + k * 14)),
                        ],
                        "#dc973f",
                        6,
                    )
                d.line(
                    [
                        (384 + i * 131, 384 + j * 54),
                        (384 + i * 131, 384 + j * 84),
                        (384 + i * 101, 384 + j * 84),
                    ],
                    "#c1c5c2",
                    5,
                )
        for i in [-1, 1]:
            d.rectangle((384 + i * 51 - 13, 311, 384 + i * 51 + 13, 457), "#dfe0d9")
        d.rectangle((333, 372, 435, 396), "#dfe0d9")
        d.polygon([(592, 384), (558, 365), (558, 403)], "#e4a03e")
        orm[:768, :768] = [255, 160, 22]
        orm[:768, :768, 1] += grain * 4
        for radius in [264, 334]:
            ridge = np.sin((r - radius) * 0.8) * np.exp(-(((r - radius) / 3) ** 2)) * 39
            normal[:768, :768, 0] += x / radius * ridge
            normal[:768, :768, 1] += y / radius * ridge
    for name, data, q in [("base", base, 94), ("orm", orm, 90), ("normal", normal, 93)]:
        if name != "base":
            data = Image.fromarray(np.clip(data, 0, 255).astype("uint8"))
        data.save(output / f"{asset}-{name}.webp", quality=q, method=6)


def environment():
    # Cylindrical light tent. Coordinates in turns, vertical axis in radians.
    h, w = 256, 512
    y, x = np.mgrid[:h, :w]
    u = (x + 0.5) / w - 0.5
    v = (0.5 - (y + 0.5) / h) * np.pi
    field = np.zeros((h, w, 3)) + 0.022
    field += np.maximum(0, -v[:, :, None]) * 0.15

    def panel(x, y, s, t, value, color=(1, 1, 1), tilt=0):
        a = np.abs(u - x + v * tilt) / s
        b = np.abs(v - y) / t
        light = np.clip((1 - np.maximum(a, b)) * 24, 0, 1) * np.clip(
            1 - (u - x) / s * 0.55, 0.25, 1.5
        )
        field[:] += light[:, :, None] * np.array(color) * value

    panel(-0.18, 0.47, 0.068, 0.64, 3.5, (1, 0.965, 0.925), 0.025)
    panel(-0.066, 0.8, 0.096, 0.13, 3)
    panel(0.23, 0.22, 0.033, 0.93, 4, (0.84, 0.91, 1))
    panel(0.28, 0.24, 0.005, 0.9, 3)
    panel(-0.37, 0.42, 0.026, 0.89, 5, (0.84, 0.91, 1))
    panel(0.39, 0.92, 0.116, 0.24, 4)
    panel(0.04, -0.54, 0.158, 0.105, 1.3)
    panel(0.183, 0.14, 0.017, 0.48, 1.9, (0.84, 0.94, 1), -0.084)
    field += np.maximum(0, v[:, :, None] - 1) * 3
    # Approximate angular convolution with successively broader kernels;
    # blur radiance before encoding it with a square root for WebP.
    maps = []
    for radius in [1, 4, 14, 40]:
        channels = []
        for c in range(3):
            plane = np.pad(field[:, :, c], ((0, 0), (100, 100)), mode="wrap")
            im = Image.fromarray(np.clip(plane * 18, 0, 255).astype("uint8"))
            channels.append(
                np.asarray(im.filter(ImageFilter.GaussianBlur(radius)))[:, 100:-100]
            )
        maps.append(np.sqrt(np.stack(channels, axis=2) / 255.0) * 255)
    Image.fromarray(np.vstack(maps).astype("uint8")).save(
        output / "studio.webp", quality=94, method=6
    )


environment()
atlas()
