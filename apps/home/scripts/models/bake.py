"""Procedural material atlas and prefiltered linear studio radiance, CPU only."""

import sys
from math import cos, radians, sin
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from surfaces import finishes, instruments, patches, resins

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
    if asset in instruments:
        # Leave unused patches empty. Don't encode high frequency grain
        # for finishes that none of these housings use.
        for unused in ["chrome", "rubber", "shell", "carbon", "copper", "red", "amber"]:
            del materials[unused]
        materials.update(resins)
        materials["black"] = ("212429", 0.38, 0.58, "powder")
        materials["steel"] = ("a7aeb3", 0.34, 0.79, "powder")
        materials["alloy"] = ("5f656b", 0.39, 0.75, "powder")
    if asset == "state":
        materials["black"] = ("0c121a", 0.38, 0.58, "powder")
    if asset == "weather":
        materials["coat"] = ("788242", 0.48, 0.2, "powder")
        materials["boot"] = ("343234", 0.6, 0, "powder")
        materials["white"] = ("726151", 0.43, 0, "")
    if asset == "robot":
        materials["anodised"] = ("996331", 0.3, 0.56, "powder")
    if asset == "vib":
        materials["satin"] = ("315075", 0.38, 0, "powder")
    if asset == "power":
        materials["satin"] = ("d87922", 0.38, 0, "powder")
        materials["anodised"] = ("c47a43", 0.3, 0.56, "powder")
    if asset == "plc":
        materials["white"] = ("b05a2c", 0.43, 0, "")
        materials["satin"] = ("187864", 0.38, 0, "powder")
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
        # Only the colour map needs the extra resolution. Supersample
        # the paint separately so the diagonals have clean coverage.
        base = base.resize((2048, 2048), Image.Resampling.BICUBIC)
        paint = Image.new("RGBA", (3072, 3072))
        d = ImageDraw.Draw(paint)

        def mark(points, color, width):
            d.line([(round(4 * x), round(4 * y)) for x, y in points], color, width * 4)

        for rad, col, w in [
            (334, "#191c1f", 5),
            (314, "#777c7b", 2),
            (277, "#e3e4dc", 6),
            (264, "#16191d", 3),
            (199, "#999fa0", 2),
        ]:
            lo, hi = 4 * (384 - rad), 4 * (384 + rad)
            d.ellipse((lo, lo, hi, hi), outline=col, width=w * 4)
        for i in range(48):
            a = radians(i * 7.5)
            mark(
                [
                    (384 + s * cos(a), 384 + s * sin(a))
                    for s in [288, 308 if i % 3 == 0 else 298]
                ],
                "#dfdfd6",
                4,
            )
        for j in [-1, 1]:
            for i in [-1, 1]:
                a, b = 384 + i * 304, 384 + j * 304
                for k in range(5):
                    mark(
                        [
                            (a - i * 92, b - j * (22 + k * 14)),
                            (a - i * 45, b - j * (69 + k * 14)),
                        ],
                        "#dc973f",
                        6,
                    )
                mark(
                    [
                        (384 + i * 131, 384 + j * 54),
                        (384 + i * 131, 384 + j * 84),
                        (384 + i * 101, 384 + j * 84),
                    ],
                    "#c1c5c2",
                    5,
                )
        for i in [-1, 1]:
            mark([(384 + i * 51, 311), (384 + i * 51, 457)], "#dfe0d9", 26)
        mark([(333, 384), (435, 384)], "#dfe0d9", 24)
        d.polygon([(2368, 1536), (2232, 1460), (2232, 1612)], "#e4a03e")
        paint = paint.resize((1536, 1536), Image.Resampling.LANCZOS)
        base.paste(paint, (0, 0), paint)
        orm[:768, :768] = [255, 160, 22]
        orm[:768, :768, 1] += grain * 4
        for radius in [264, 334]:
            ridge = np.sin((r - radius) * 0.8) * np.exp(-(((r - radius) / 3) ** 2)) * 39
            normal[:768, :768, 0] += x / radius * ridge
            normal[:768, :768, 1] += y / radius * ridge
    if asset in instruments:
        instrument_maps(base, normal, orm)
    for name, data, q in [("base", base, 94), ("orm", orm, 90), ("normal", normal, 93)]:
        if name != "base":
            data = Image.fromarray(np.clip(data, 0, 255).astype("uint8"))
        prefix = asset
        if asset in instruments:
            if name != "base" or asset != "weather":
                data = data.resize((512, 512), Image.Resampling.LANCZOS)
            if name != "base":
                prefix = "instruments"
        data.save(
            output / f"{prefix}-{name}.webp",
            quality=85 if asset == "weather" and name == "base" else q,
            lossless=asset in instruments
            and (name != "base" or asset in ("phone", "tag")),
            method=6,
        )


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


def lcd(base):
    # Passive segmented display with a small inactive margin under the bezel.
    d = ImageDraw.Draw(base)
    y, x = np.mgrid[:256, :512]
    dist = np.minimum.reduce([x - 10, 501 - x, y - 10, 245 - y])
    light = (
        1
        - 0.4 * np.exp(-np.maximum(dist, 0) / 11)
        - 0.06 * y / 256
        + 0.07 * np.exp(-(((x - y * 0.55 - 38) / 85) ** 2))
    )
    base.paste(Image.fromarray(np.uint8(light[:, :, None] * [186, 195, 176])), (0, 512))
    ink = "#182322"

    def digit(x, y, c, w, h, t):
        def bar(x, y, length, vertical):
            points = [
                (0, 0),
                (t / 2, -t / 2),
                (length - t / 2, -t / 2),
                (length, 0),
                (length - t / 2, t / 2),
                (t / 2, t / 2),
            ]
            d.polygon(
                [
                    (x + (v if vertical else u), y + (u if vertical else v))
                    for u, v in points
                ],
                ink,
            )

        for i in {"0": "abcdef", "2": "abged", "6": "afgecd", "4": "fgbc"}[c]:
            if i in "agd":
                bar(x + 1, y + "agd".index(i) * h / 2, w - 2, False)
            else:
                bar(
                    x + (w if i in "bc" else 0),
                    y + (h / 2 if i in "ce" else 0) + 1,
                    h / 2 - 2,
                    True,
                )

    if asset == "scale":
        for x in [53, 179, 283]:
            digit(x, 559, "0", 71, 158, 14)
        d.ellipse((143, 703, 160, 720), ink)
        text(d, (424, 674), "kg", 55, ink)
        return
    for j, c in enumerate("22"):
        digit(47 + j * 95, 571, c, 71, 135, 14)
    text(d, (264, 586), "°C", 50, ink)
    d.line((319, 548, 319, 732), "#758070", 2)
    for j, c in enumerate("46"):
        digit(350 + j * 58, 590, c, 42, 91, 10)
    text(d, (428, 717), "% RH", 31, ink)


def instrument_maps(base, normal, orm):
    orm[512:768, :512] = [255, 121, 0]
    if asset == "weather":
        x0, y0, w, h = patches["red"]
        base.paste("#4d382a", (x0, y0, x0 + w, y0 + h))
        # Plant round aggregates of different sizes, with dark crevices.
        # Use a square UV island for the whole clod, including its shoulder.
        y, x = np.mgrid[:768, :768]
        field = rng.normal(0, 0.15, x.shape)
        for pitch, contrast in [(4, 0.16), (11, 0.095), (32, 0.06)]:
            grid = rng.normal(0, contrast, (768 // pitch,) * 2).astype("float32")
            field += np.asarray(
                Image.fromarray(grid).resize((768, 768), Image.Resampling.BICUBIC)
            )
        grains = np.zeros_like(field)
        for i in range(41500):
            a, b = rng.integers(10, 758, 2)
            r = rng.uniform(1.3, 6.2)
            patch = np.s_[a - 9 : a + 10, b - 9 : b + 10]
            u, v = (x[patch] - b) / r, (y[patch] - a) / r
            relief = 1 - u * u - v * v
            layer = np.sqrt(np.maximum(0, relief)) * (1 - 0.64 * u - 0.48 * v)
            grains[patch] = np.maximum(grains[patch], layer * rng.uniform(0.35, 1.4))
        strength = (0.35 + 0.72 * grains + field) * np.clip(
            (388 - np.hypot(x - 384, y - 384)) / 71, 0.24, 1
        )
        earth = Image.fromarray(
            np.uint8(np.clip(strength[:, :, None] * [67, 49, 37], 3, 211))
        )
        base.paste(earth, (0, 0))
    if asset == "plc":
        d = ImageDraw.Draw(base)
        d.rectangle((0, 512, 511, 767), "#24282b")
        for i, legend in enumerate(("IN", "OUT")):
            v = 550 + 180 * i
            text(d, (63, v), legend, 28, "#eeeeea", True)
            d.line([(108, v), (479, v)], "#768386", 4)
            for j in range(10):
                text(d, (32 + 49.5 * j, 588 + 105 * i), str(j), 24, "#d8e0db")
    if asset == "tag":
        d = ImageDraw.Draw(base)
        d.rectangle((0, 512, 511, 767), "#d7d8d4")
        for i in range(5):
            t = 10 * i
            d.rounded_rectangle(
                (23 + t, 580 + t, 489 - t, 741 - t),
                radius=46 - t,
                outline="#8b4d22",
                width=4,
            )
        d.line([(244, 648), (215, 648), (215, 701)], "#95552f", 4)
        d.line([(276, 648), (301, 648), (301, 620)], "#95552f", 4)
    if asset in ("puck", "scale"):
        lcd(base)
    if asset == "scale":
        # Directional brushing on the pan, kept out of the shared normal map.
        x0, y0, _, _ = patches["label"]
        a, b = np.mgrid[:256, :256]
        level = (
            0.90
            + 0.16 * np.cos((a - b * 0.5) * 0.025)
            + 0.135 * np.exp(-(((a + b * 0.42 - 132) / 29) ** 2))
        ) + rng.normal(0, 0.014, (256, 1))
        base.paste(
            Image.fromarray(np.uint8(level[:, :, None] * [176, 182, 185])), (x0, y0)
        )
    # Staggered punched holes. Keep the relief in the mip chain rather
    # than putting hundreds of subpixel cylinders on the front panel.
    y, x = np.mgrid[:256, :256]
    dx = (x - 128 + np.round((y - 128) / 13) * 7.5 + 7.5) % 15 - 7.5
    dy = (y - 128 + 6.5) % 13 - 6.5
    r = np.hypot(dx, dy)
    cut = np.hypot(x - 128 - dx, y - 128 - dy) < 110
    hole = (r < 4.8) & cut
    orm[512:768, 512:768] = [255, 106, 117]
    orm[512:768, 512:768][hole] = [110, 205, 0]
    slope = np.exp(-(((r - 4.8) / 1.25) ** 2)) * cut
    normal[512:768, 512:768, 0] -= dx * slope * 12
    normal[512:768, 512:768, 1] += dy * slope * 12
    normal[512:768, 512:768, 0] += (x - 128) * 0.22
    normal[512:768, 512:768, 1] += (y - 128) * 0.22
    if asset == "air":
        grille = np.full((256, 256, 3), [48, 54, 60], dtype="uint8")
        grille[hole] = [7, 9, 11]
        base.paste(Image.fromarray(grille), (512, 512))
    # Five rows of individually focused lenslets on the inside face.
    y, x = np.mgrid[:512, :256]
    u = (x - 128) / 236
    v = (y - 256) / 492
    row = np.round(v * 5)
    dx = ((u * (7 + row) + row * 0.5 + 0.5) % 1) - 0.5
    dy = (v * 5 + 0.5) % 1 - 0.5
    rr = np.hypot(dx, dy)
    ridge = np.sin(50 * rr)
    seam = np.maximum(abs(dx), abs(dy)) > 0.475
    orm[:512, 512:768] = [255, 98, 0]
    normal[:512, 512:768, 0] += dx * (29 + ridge * 42)
    normal[:512, 512:768, 1] += dy * (29 + ridge * 42)
    if asset == "motion":
        level = (
            185
            + ridge * 10
            + dy * 14
            + np.cos(dx * 5) * 4
            - row * 5
            - seam * 26
            + 12 * np.cos(u * 5)
        )
        base.paste(Image.fromarray(np.uint8(level[:, :, None] + [0, 4, 4])), (512, 0))
    # Frosted rear panel. A gentle edge roll in the roughness catches
    # a broad highlight, with a shadow under each lens bezel.
    y, x = np.mgrid[:256, :256]
    orm[:256, 768:] = [255, 119, 68]
    orm[:256, 768:, 1] += 12 * np.sin(x * 0.012 + y * 0.004)
    if asset == "any":
        fleck = rng.normal(0, 10, (256, 256))
        base.paste(
            Image.fromarray(
                np.uint8(np.clip(fleck[:, :, None] + [28, 32, 36], 0, 255))
            ),
            (768, 0),
        )
    if asset == "phone":
        u, v = (x - 128) * 73.6 / 236, (128 - y) * 153.6 / 236
        d = np.minimum(np.hypot(u - 15, v - 51) - 11.2, np.hypot(u + 8, v - 60) - 8.2)
        level = 1 - 0.32 * np.exp(-np.maximum(0, d) / 2) + 0.1 * np.cos((y + x) * 0.014)
        base.paste(
            Image.fromarray(np.uint8(level[:, :, None] * [139, 148, 151])), (768, 0)
        )
    # Wide aperture with a multilayer coating. The normal field bends the
    # reflections of the common studio cards across the front element.
    y, x = (np.mgrid[:512, :512] - 256) / 246
    r = np.hypot(x, y)
    orm[:512, :512] = [255, 24, 132]
    normal[:512, :512, 0] += x * 63
    normal[:512, :512, 1] += y * 63
    if asset in ("thermal", "phone", "any", "robot", "state"):
        warm = asset == "thermal"
        tint = np.array([142, 87, 23] if warm else [18, 55, 83])
        rim = np.exp(-(((r - 0.83) / 0.19) ** 2))
        field = np.maximum(0, 1 - r**2)
        glint = np.exp(-((x + 0.25) ** 2 + (y + 0.32) ** 2) / 0.014)
        rgb = ([31, 17, 37] if warm else [3, 5, 11]) + tint * (
            rim * 0.6 + field * 0.35
        )[:, :, None]
        rgb += glint[:, :, None] * [54, 68, 96]
        if not warm:
            rgb += np.exp(-(((r - 0.67) / 0.085) ** 2))[:, :, None] * [11, 35, 35]
            rgb *= np.clip((r - 0.33) * 7, 0, 1)[:, :, None]
            rgb += np.exp(-((x - 0.34) ** 2 + (y - 0.34) ** 2) / 0.028)[:, :, None] * [
                32,
                75,
                145,
            ]
        if warm:
            rgb += (
                np.exp(-(((r - 0.76) / 0.14) ** 2))[:, :, None]
                * np.maximum(0, y)[:, :, None]
                * [70, 45, 11]
            )
            rgb *= np.clip((1.04 - r) * 6, 0.24, 1)[:, :, None]
        base.paste(Image.fromarray(np.uint8(rgb)))


if asset not in instruments:
    environment()
atlas()
