"""Render a single recorded Simulated journey, in landscape and phone layouts."""

import argparse
import json
import math
import os
from bisect import bisect_right
from functools import lru_cache
from pathlib import Path
from random import Random

import av
import numpy as np
from journey import lines
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT = Path(__file__).resolve().parents[3] / "apps/ios/App/Drone/Fonts"
WHITE = "#f4f7fb"
GREY = "#a7b3c6"
TEAL = "#66efcf"
GOLD = "#ffca77"
PANEL = "#171e29"
EDGE = "#303b4a"
BLACK = "#0c121b"


@lru_cache(None)
def font(size, bold=True):
    weight = "SemiBold" if bold else "Medium"
    return ImageFont.truetype(str(FONT / f"InstrumentSans-{weight}.ttf"), size)


def label(d, xy, text, size=28, fill=WHITE, anchor="lm", bold=True):
    d.text(xy, text, font=font(size, bold), fill=fill, anchor=anchor)


def disk(d, x, y, r, color):
    d.ellipse((x - r, y - r, x + r, y + r), fill=color)


def tint(color, k):
    return tuple(max(0, min(255, round(c * k))) for c in color)


class Place:
    """Orthographic cutaway of the exact boxes and launch coordinates in the log."""

    def __init__(self, scene, rect):
        self.lot = scene["mission"]["mayFly"][0]["proposal"]["outline"]
        self.scan = scene["mission"]["scan"][0]["proposal"]["outline"]
        self.boxes = scene["boxes"]
        (x, z), (right, back) = self.lot[0], self.lot[2]
        self.cx, self.cz = (x + right) / 2, (z + back) / 2
        self.width, self.depth = right - x, back - z
        a, b, w, h = rect
        self.ox, self.oy = a + w / 2, b + h * 0.57
        az = 0.39 if self.depth < 1.6 * self.width else 0.84
        self.c, self.s = math.cos(az), math.sin(az)
        self.rise, self.lift = 0.68, math.sqrt(1 - 0.68**2)
        self.scale = min(
            w / (self.width * self.c + self.depth * self.s + 0.7),
            h / ((self.depth * self.c + self.width * self.s) * self.rise + 1.85),
        )

    def at(self, x, z, y=0):
        x, z = x - self.cx, z - self.cz
        return (
            self.ox + self.scale * (x * self.c - z * self.s),
            self.oy
            + self.scale * (self.rise * (x * self.s + z * self.c) - y * self.lift),
        )

    def ring(self, p, y=0):
        return [self.at(x, z, y) for x, z in p]

    def base(self, size):
        w, h = size
        y, x = np.ogrid[:h, :w]
        falloff = np.exp(-(((x - self.ox) / 920) ** 2 + ((y - self.oy) / 730) ** 2))
        bg = Image.fromarray(
            np.uint8(
                np.stack(
                    [11 + 13 * falloff, 15 + 20 * falloff, 23 + 25 * falloff], axis=-1
                )
            )
        )
        d = ImageDraw.Draw(bg, "RGBA")
        reach = math.ceil((w + h) / self.scale) * 2
        step = max(1, reach // 100)
        for i in range(-reach, reach, step):
            offset = i * 0.5
            for u, v in [
                ((offset, -reach), (offset, reach)),
                ((-reach, offset), (reach, offset)),
            ]:
                d.line(
                    [self.at(self.cx + j, self.cz + k) for j, k in (u, v)],
                    (160, 190, 215, 24 if i % (step * 4) == 0 else 11),
                )
        self.shadow(bg, [self.ring(self.lot, -0.22)], 30, 170)
        # Supersample silhouettes and woodwork. Near walls are cut to a low sill.
        layer = Image.new("RGBA", (w * 2, h * 2))
        d = ImageDraw.Draw(layer)
        rng = Random(88)

        def proj(x, y, z):
            i, j = self.at(x, z, y)
            return i * 2, j * 2

        def material(box):
            m = box["finish"]
            if m == "turf":
                return (132, 149, 90) if box["low"][1] < 0 else (57, 116, 80)
            if m == "enamel" and box["high"][0] - box["low"][0] > 0.75:
                return (43, 44, 53)
            if m == "enamel":
                return rng.choice(
                    [(164, 90, 64), (205, 160, 111), (222, 201, 161), (77, 97, 106)]
                )
            return {
                "plaster": (212, 209, 194),
                "glass": (142, 193, 206),
                "oak": (179, 129, 85),
                "blank": (226, 222, 207),
                "textile": (68, 138, 139),
                "brass": (86, 69, 54),
                "light": (255, 208, 115),
                "art": (120, 151, 89),
                "stone": (152, 154, 147),
            }.get(m, (158, 152, 146))

        def box(item):
            x, y, z = item["low"]
            X, Y, Z = item["high"]
            m = item["finish"]
            if (z >= self.lot[2][1] - 0.15 or x >= self.lot[2][0] - 0.07) and Y > 1:
                if y > 0.13:
                    return
                Y = 0.13
            if y > 2.1 and X - x > self.width * 0.9 and Z - z > self.depth * 0.9:
                return
            color = material(item)
            a, b, c, e = [proj(i, Y, j) for i, j in ((x, z), (X, z), (X, Z), (x, Z))]
            f, g, h = [proj(i, y, j) for i, j in ((X, z), (X, Z), (x, Z))]
            d.polygon([b, c, g, f], tint(color, 0.66))
            d.polygon([e, c, g, h], tint(color, 0.86))
            d.polygon([a, b, c, e], tint(color, 1.15))
            if m in ("plaster", "oak", "blank") and Y - y > 1:
                for n in range(1, 30):
                    t = n / 30
                    if m == "oak":
                        d.line(
                            [proj(x + t * (X - x), k, Z) for k in (y, Y)],
                            tint(color, 0.68),
                            2,
                        )
                        d.line(
                            [proj(X, k, z + t * (Z - z)) for k in (y, Y)],
                            tint(color, 0.53),
                            2,
                        )
                    d.line(
                        [proj(i, y + t * (Y - y), j) for i, j in [(X, z), (X, Z)]],
                        tint(color, 0.48 + t * 0.21),
                        1,
                    )
            if m == "art":
                # Match the print in DroneSimulated Render.swift, in world UV.
                d.polygon([e, c, g, h], (246, 228, 193))
                d.polygon(
                    [
                        proj(
                            1.54 + 0.21 * math.cos(t / 10),
                            1.54 + 0.21 * math.sin(t / 10),
                            Z,
                        )
                        for t in range(63)
                    ],
                    (255, 178, 82),
                )
                for level, shade in (
                    (lambda u: 1.26 + 0.12 * math.sin(7 * u), color),
                    (lambda u: 1.14 + 0.07 * math.cos(12 * u), (31, 61, 74)),
                ):
                    d.polygon(
                        [h, g] + [proj(u, level(u), Z) for u in np.linspace(X, x, 100)],
                        shade,
                    )
            if m == "turf":
                for _ in range(7600 if y < 0 else 420):
                    px, py = proj(rng.uniform(x, X), Y, rng.uniform(z, Z))
                    d.line(
                        (px, py, px + rng.uniform(-3, 3), py - rng.uniform(1, 6)),
                        tint(color, rng.uniform(0.78, 1.34)),
                        rng.randint(1, 4),
                    )
            if m == "oak" and Y - y < 0.2:
                for j in range(1, min(160, int((Z - z) * 6))):
                    d.line(
                        [proj(i, Y, z + j / 6) for i in (x, X)], tint(color, 0.92), 2
                    )
            d.line([e, c, b], tint(color, 1.28), 2)

        boxes = sorted(
            self.boxes,
            key=lambda b: (
                # Draw the far enclosing walls before their attached furniture.
                b["high"][0] > self.lot[0][0] and b["high"][2] > self.lot[0][1],
                b["low"][1] >= 0.9,
                # A framed print has a smaller X extent than its frame but
                # sits in front. Order by centre depth, never by the corner.
                self.s * (b["low"][0] + b["high"][0])
                + self.c * (b["low"][2] + b["high"][2]),
                b["low"][1],
            ),
        )
        for item in boxes:
            if item["low"][1] < 0:
                box(item)
        bg.paste(
            layer.resize(size, Image.Resampling.LANCZOS),
            (0, 0),
            layer.getchannel("A").resize(size, Image.Resampling.LANCZOS),
        )
        layer.paste((0, 0, 0, 0), (0, 0, w * 2, h * 2))
        shadows = []
        for item in boxes:
            x, y, z = item["low"]
            X, Y, Z = item["high"]
            if y < 0:
                continue
            box(item)
            if y < 0.9 and x < self.lot[2][0] - 0.1 and z < self.lot[2][1] - 0.1:
                shadows.append(
                    self.ring(
                        [
                            (x, z),
                            (X, z),
                            (X + 0.22 * Y, Z + 0.13 * Y),
                            (x + 0.22 * Y, Z + 0.13 * Y),
                        ]
                    )
                )
        self.shadow(bg, shadows, 14, 124)
        static = layer.resize(size, Image.Resampling.LANCZOS)
        bg.paste(static, mask=static.getchannel("A"))
        d = ImageDraw.Draw(bg, "RGBA")
        polygon = self.ring(self.scan, 0.02)
        d.polygon(polygon, (29, 231, 199, 51))
        d.line(polygon + [polygon[0]], TEAL, 4, joint="curve")
        for px, py in polygon:
            disk(d, px, py, 7, BLACK)
            disk(d, px, py, 5, TEAL)
        return bg

    @staticmethod
    def shadow(bg, polygons, blur, opacity):
        mask = Image.new("L", bg.size)
        d = ImageDraw.Draw(mask)
        for p in polygons:
            d.polygon(p, opacity)
        bg.paste(
            "#020810", (0, 0, *bg.size), mask.filter(ImageFilter.GaussianBlur(blur))
        )

    def drone(self, d, pose, t, airborne):
        x, y, z = pose["position"]
        a, b, c, w = pose["rotation"]
        angle = math.atan2(-2 * (a * c + w * b), 1 - 2 * (a * a + b * b))
        xx, yy = self.at(x, z, y)
        ox, oy = self.at(x, z)
        d.ellipse((ox - 42, oy - 15, ox + 42, oy + 15), (1, 6, 12, 85))
        d.line((xx, yy, ox, oy), (250, 255, 254, 138), 2)
        if airborne:
            side = min(2.3, 254 / self.scale)
            for i in range(20, 0, -1):
                r = side * i / 20
                pts = [
                    self.at(
                        x + math.sin(angle + v * 0.7 / 12) * r,
                        z - math.cos(angle + v * 0.7 / 12) * r,
                        y,
                    )
                    for v in range(-12, 13)
                ]
                d.polygon([(xx, yy)] + pts, (130, 249, 226, 7))
        yaw = angle + math.atan2(self.s, self.c)

        def rotor(u, v):
            return xx + math.cos(yaw) * u - math.sin(yaw) * v, yy + 0.69 * (
                math.sin(yaw) * u + math.cos(yaw) * v
            )

        for u, v in ((-21, -19), (-21, 19), (21, -19), (21, 19)):
            i, j = rotor(u, v)
            d.line((xx, yy, i, j), BLACK, 11)
            d.ellipse(
                (i - 20, j - 14, i + 20, j + 14),
                (19, 32, 46, 220),
                outline=BLACK,
                width=6,
            )
            d.ellipse((i - 18, j - 13, i + 18, j + 13), outline=WHITE, width=3)
            theta = t * 24 + u if airborne else u
            du, dv = math.cos(theta) * 13, math.sin(theta) * 9
            d.line((i - du, j - dv, i + du, j + dv), GREY, 3)
            disk(d, i, j, 4, WHITE)
        d.polygon(
            [rotor(u, v) for u, v in [(-10, -16), (10, -16), (9, 16), (-9, 16)]],
            WHITE,
            outline=BLACK,
            width=2,
        )
        disk(d, *rotor(0, -15), 7, BLACK)
        disk(d, *rotor(0, -15), 4, TEAL)


def stamp(seconds):
    return f"{int(seconds) // 60:02d}:{int(seconds) % 60:02d}"


class Replay:
    def __init__(self, root):
        self.root = root
        self.result = json.loads((root / "journey.json").read_text())
        self.scene = json.loads((root / "scene.json").read_text())
        self.shots = []
        self.maps = []
        self.actions = []
        for event in lines(root / "events.jsonl"):
            bucket = (
                self.shots
                if "n" in event
                else self.maps
                if "cells" in event
                else self.actions
            )
            bucket.append(event)
        poses = {p["n"] for p in lines(root / "poses.jsonl")}
        self.ticks = [
            {
                k: t.get(k)
                for k in (
                    "n",
                    "phase",
                    "coarse",
                    "close",
                    "surface",
                    "lock",
                    "estimate",
                    "time",
                    "landing",
                )
            }
            for t in lines(root / "ticks.jsonl")
        ]
        if (
            len(self.shots) != self.result["pictures"]
            or not self.maps
            or not self.shots
        ):
            raise ValueError("Incomplete journey")
        self.registered = [t["time"] for t in self.ticks if t["n"] in poses]
        if len(self.registered) != len(poses):
            raise ValueError("Missing tracker decision")
        self.times = [s["time"] for s in self.maps]
        self.start = self.shots[0]["time"]
        self.duration = len(self.shots) / 10

    def camera(self):
        with av.open(str(self.root / "camera.hevc"), format="hevc") as source:
            source.streams.video[0].thread_count = 1
            for frame in source.decode(video=0):
                yield frame.to_image()

    def stills(self):
        ask = next((a for a in self.actions if a["action"] == "ask"), None)
        mid = ask["time"] - self.start + 1 if ask else self.duration * 0.5
        return [0, min(len(self.shots) - 1, round(10 * mid)), len(self.shots) - 1]


class Layout:
    def __init__(self, run, phone):
        self.run = run
        self.phone = phone
        self.size = (1080, 1920) if phone else (1920, 1080)
        w, h = self.size
        self.place = Place(
            run.scene, (42, 131, 996, 742) if phone else (44, 135, 1120, 786)
        )
        self.base = self.place.base(self.size)
        self.route, self.indices = [], []
        for shot in run.shots:
            x, y, z = shot["body"]["position"]
            point = self.place.at(x, z, y)
            if not self.route or math.dist(point, self.route[-1]) >= 1.5:
                self.route.append(point)
                self.indices.append(shot["n"])
        self.cam = (40, 943, 1000, 562) if phone else (1214, 210, 656, 369)
        self.map = (40, 1535, 1000, 268) if phone else (1190, 637, 704, 344)
        d = ImageDraw.Draw(self.base, "RGBA")
        d.rectangle((0, 0, w, 112), BLACK)
        d.line((0, 111, w, 111), EDGE, 2)
        d.rounded_rectangle((40, 28, 96, 84), 16, "#2464ed")
        for u in (-1, 1):
            for v in (-1, 1):
                x, y = 68 + 14 * u, 56 + 14 * v
                d.line([(x - u * 9, y), (x, y), (x, y - v * 9)], WHITE, 3)
        disk(d, 68, 56, 4, WHITE)
        i = run.scene["layout"]
        name = {8: "Factory", 9: "Ranch"}.get(i, f"Home {i}")
        label(d, (119, 54), name, 38)
        tag = 130 + d.textlength(name, font=font(38)) + 12
        d.rounded_rectangle(
            (tag, 33, tag + 174, 79), 23, "#14332f", outline="#27635a", width=2
        )
        disk(d, tag + 22, 56, 6, TEAL)
        label(d, (tag + 40, 55), "Simulated", 26, TEAL)
        left, top, cw, ch = self.cam
        d.rounded_rectangle(
            (left - 20, top - 78, left + cw + 20, top + ch + 21),
            29,
            PANEL,
            outline=EDGE,
            width=2,
        )
        label(d, (left + 4, top - 41), "Neo 2", 30)
        self.mask = Image.new("L", (cw, ch))
        ImageDraw.Draw(self.mask).rounded_rectangle((0, 0, cw - 1, ch - 1), 16, 255)
        x, y, mw, mh = self.map
        d.rounded_rectangle((x, y, x + mw, y + mh), 30, PANEL, outline=EDGE, width=2)
        label(d, (x + 32, y + 43), "Map", 32)
        label(d, (x + 274, y + 43), "1.3 m", 24, GREY, "rm")
        label(d, (x + 32, y + 88), "Real tracker", 24, GREY)
        for j, key in enumerate(("Coarse", "Close", "Two angles")):
            label(d, (x + 32, y + mh - 135 + j * 46), key, 24, GREY)
        d.rounded_rectangle((42, 139, 319, 195), 28, BLACK, outline=EDGE, width=2)
        disk(d, 72, 167, 8, TEAL)
        label(
            d,
            (94, 166),
            "West" if run.scene["script"]["direction"] == "W" else "South",
            26,
        )
        label(d, (292, 166), "Confirmed", 23, TEAL, "rm")
        bar = h - 48
        d.rounded_rectangle((42, bar - 3, w - 42, bar + 3), 3, EDGE)
        self.map_cache = None
        self.last_map = -1

    def measured(self, index):
        if index == self.last_map:
            return self.map_cache
        x, y, w, h = self.map
        offset = 326
        rw, rh = w - offset - 24, h - 34
        bg = Image.new("RGB", (rw, rh), PANEL)
        d = ImageDraw.Draw(bg, "RGBA")
        scale = min((rw - 36) / self.place.width, (rh - 36) / self.place.depth)

        def point(a, b):
            return (
                rw / 2 + (a - self.place.cx) * scale,
                rh / 2 + (b - self.place.cz) * scale,
            )

        for v in range(0, rh, 16):
            for u in range(0, rw, 16):
                disk(d, u, v, 1, EDGE)
        m = self.run.maps[index]
        s = m["step"]
        for a, b, lower, upper, coverage in m["cells"]:
            if not lower <= 1.30 <= upper:
                continue
            px, py = point(a * s, b * s)
            side = max(1, s * scale - 2)
            d.rectangle(
                (px, py, px + side, py + side),
                tint((77, 231, 200), 0.60 + 0.40 * coverage),
            )
        for poly, color in [(self.place.lot, GREY), (self.place.scan, TEAL)]:
            d.line([point(*p) for p in poly + [poly[0]]], color, 2)
        self.last_map = index
        self.map_cache = (bg, (x + offset, y + 17), point)
        return self.map_cache

    def frame(self, i, camera, elapsed):
        run = self.run
        shot = run.shots[i]
        tick = run.ticks[min(len(run.ticks) - 1, round(elapsed * 20))]
        now = tick["time"]
        image = self.base.copy()
        w, h = self.size
        d = ImageDraw.Draw(image, "RGBA")
        last = i == len(run.shots) - 1
        cutoff = not run.result["landed"]
        phase = {
            "grounded": "On pad",
            "takingOff": "Take-off",
            "flying": "Flying",
            "landing": "Landing",
        }.get(shot["flight"], "—")
        if shot["flight"] == "flying":
            phase = {
                "explore": "Exploring",
                "goHome": "Returning",
                "hover": "Hover",
            }.get(tick["phase"], phase)
            if tick["landing"]:
                phase = "Landing"
        if last and not cutoff:
            phase = "Landed"
        if cutoff and elapsed >= run.duration - 2:
            phase = (
                "Cutoff"
                if run.result.get("truncated", shot["flight"] != "grounded")
                else "On pad"
            )
        label(d, (w - 445, 54), phase, 27, WHITE, "lm")
        label(
            d, (w - 192, 54), stamp(run.duration if last else elapsed), 31, WHITE, "rm"
        )
        battery = shot.get("battery")
        # Keep the gauge and the reported percentage tied to the same packet.
        if battery is not None:
            d.rounded_rectangle((w - 161, 46, w - 126, 65), 4, outline=TEAL, width=2)
            d.rectangle((w - 125, 51, w - 123, 60), TEAL)
            if battery > 0:
                d.rectangle((w - 157, 50, w - 157 + 0.27 * battery, 61), TEAL)
        label(
            d,
            (w - 40, 54),
            "—" if battery is None else f"{battery:.0f}%",
            29,
            TEAL,
            "rm",
        )
        area = self.place
        # Truth drives the model only. The map marker uses the tracker estimate.
        pose = shot["body"]
        if last:
            now = run.ticks[-1]["time"]
            tick = run.ticks[-1]
        if i + 1 < len(run.shots):
            f = elapsed * 10 - i
            following = run.shots[i + 1]["body"]
            # Quaternions can switch sign without a turn.
            if (
                sum(
                    a * b
                    for a, b in zip(
                        pose["rotation"], following["rotation"], strict=True
                    )
                )
                < 0
            ):
                following = {
                    **following,
                    "rotation": [-a for a in following["rotation"]],
                }
            pose = {
                k: [a + (b - a) * f for a, b in zip(pose[k], following[k])]
                for k in pose
            }
        points = self.route[: bisect_right(self.indices, i)]
        x, y, z = pose["position"]
        points.append(area.at(x, z, y))
        if len(points) > 1:
            d.line(points, (16, 47, 49, 160), 7)
            d.line(points, TEAL, 3)
        action = next((a for a in reversed(run.actions) if a["time"] <= now), None)
        if action and action["action"] != "withdraw":
            asked = action["action"] == "ask"
            poly = area.ring(action["target"]["outline"], 0.035)
            color = GOLD if asked else TEAL
            d.polygon(poly, (255, 195, 92, 160) if asked else (71, 226, 192, 100))
            d.line(poly + [poly[0]], color, 4)
            if asked or now - action["time"] < 2:
                cx, cy = (w // 2, 754) if self.phone else (595, 821)
                px, py = np.mean(poly, axis=0)
                d.line((px, py, cx, cy), color, 3)
                disk(d, px, py, 10, color)
                d.rounded_rectangle(
                    (cx - 245, cy - 53, cx + 245, cy + 53),
                    30,
                    BLACK,
                    outline=color,
                    width=2,
                )
                label(
                    d,
                    (cx - 211, cy - 2),
                    "Scan here too?" if asked else "Area added",
                    33,
                )
                d.rounded_rectangle((cx + 80, cy - 32, cx + 217, cy + 32), 32, TEAL)
                label(
                    d, (cx + 148, cy - 2), "Scan" if asked else "Yes", 29, BLACK, "mm"
                )
        area.drone(d, pose, elapsed, shot["flight"] != "grounded")
        left, top, cw, _ch = self.cam
        image.paste(camera, (left, top), self.mask)
        label(
            d,
            (left + cw - 5, top - 41),
            f"{bisect_right(run.registered, now)} saved",
            26,
            TEAL,
            "rm",
        )
        x, y, _mw, mh = self.map
        for j, key in enumerate(("coarse", "close", "surface")):
            label(
                d, (x + 275, y + mh - 135 + j * 46), f"{tick[key]:.1%}", 25, WHITE, "rm"
            )
        tile, origin, point = self.measured(bisect_right(run.times, now) - 1)
        image.paste(tile, origin)
        if action and action["action"] != "withdraw":
            shape = [point(*p) for p in action["target"]["outline"]]
            shape = [(u + origin[0], v + origin[1]) for u, v in shape]
            d.line(shape + [shape[0]], GOLD if action["action"] == "ask" else TEAL, 3)
        if tick["lock"] and tick["estimate"]:
            a, _, b = tick["estimate"]
            u, v = point(a, b)
            u += origin[0]
            v += origin[1]
            disk(d, u, v, 10, BLACK)
            disk(d, u, v, 7, WHITE)
        bar = h - 48
        end = 42 + (w - 84) * (elapsed + 0.05) / run.duration
        d.line((42, bar, end, bar), TEAL, 5)
        disk(d, end, bar, 8, WHITE)
        return image


def render(run, folder, phone, stills):
    layout = Layout(run, phone)
    name = "phone" if phone else "landscape"
    marks = run.stills()
    path = folder / f"{name}.mp4"
    container = None
    if not stills:
        container = av.open(str(path), "w")
        stream = container.add_stream("libx264", rate=20)
        stream.width, stream.height = layout.size
        stream.pix_fmt = "yuv420p"
        stream.thread_count = 2
        stream.options = {"preset": "veryfast", "crf": "17"}
    count = 0
    for i, camera in enumerate(run.camera()):
        count += 1
        if stills and i not in marks:
            continue
        cam = camera.resize(layout.cam[2:], Image.Resampling.LANCZOS)
        for j in range(1 if stills else 2):
            picture = layout.frame(i, cam, (i * 2 + j) / 20)
            if not j and i in marks:
                picture.save(folder / f"{name}-{marks.index(i) + 1}.png")
            if container:
                frame = av.VideoFrame.from_image(picture)
                frame.pts = i * 2 + j
                for packet in stream.encode(frame):
                    container.mux(packet)
    if count != len(run.shots):
        raise ValueError("Camera length changed")
    if container:
        for packet in stream.encode():
            container.mux(packet)
        container.close()


if __name__ == "__main__":
    os.nice(19)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("flight", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--only", choices=["landscape", "phone"])
    parser.add_argument("--stills", action="store_true")
    args = parser.parse_args()
    folder = args.out or args.flight
    folder.mkdir(parents=True, exist_ok=True)
    run = Replay(args.flight)
    for layout in ("landscape", "phone"):
        if args.only in (None, layout):
            render(run, folder, layout == "phone", args.stills)
