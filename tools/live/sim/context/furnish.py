"""Box assemblies and seeded materials for the context experiment."""

from math import cos, sin

import cv2
import numpy as np

from register.mesh import Mesh
from sim.room import Box
from sim.tapo import baseline

MOVABLE = ("armchair", "table", "basket", "box", "bin", "lamp", "plant", "chair", "stool")
WALL = ("window", "door", "art", "screen", "bookcase", "wardrobe", "counter")
FIXED = (*WALL, "bed", "desk", "sofa", "armchair", "dining", "plant", "rug", "cabinet", "table")
COLORS = (0xC74E30, 0x207E91, 0xE6A735, 0x73488C, 0x3356A1, 0x953E58, 0x38805B, 0x5D4237, 0x415563)
WOOD, INK, CREAM = 0xA26C46, 0x313845, 0xECE1C6


def furniture(kind: str, color: int, scale: float, x: float, z: float, angle: float) -> list[Box]:
    """Build in local coordinates with the front along +Z."""
    parts = []

    def part(y: float, w: float, h: float, d: float, dx=0.0, dz=0.0, tint=color) -> None:
        centre = (
            x + scale * (dx * cos(angle) + dz * sin(angle)),
            y * scale,
            z + scale * (dz * cos(angle) - dx * sin(angle)),
        )
        parts.append(Box(kind, centre, (w * scale, h * scale, d * scale), int(tint), angle))

    if kind == "rug":
        part(0.005, 2.8, 0.01, 1.85)
    elif kind in ("sofa", "armchair"):
        width = 2.15 if kind == "sofa" else 0.83
        part(0.235, width, 0.47, 0.82)
        part(0.77, width, 0.60, 0.2, dz=-0.31)
        for s in (-1, 1):
            part(0.59, 0.13, 0.24, 0.62, s * (width - 0.13) / 2, 0.10)
        part(0.50, width - 0.26, 0.06, 0.62, dz=0.1, tint=CREAM)
    elif kind == "bed":
        part(0.2, 1.62, 0.40, 2, tint=WOOD)
        part(0.5, 1.62, 0.20, 2)
        for s in (-1, 1):
            part(0.68, 0.64, 0.16, 0.41, s * 0.37, -0.72, CREAM)
    elif kind in ("box", "basket", "bin"):
        width, height = {"box": (0.70, 0.66), "basket": (0.63, 0.75), "bin": (0.5, 0.91)}[kind]
        part(height / 2, width, height, width * 0.87)
        part(
            height + 0.04,
            width + 0.04,
            0.08,
            width * 0.87 + 0.04,
            tint=INK if kind != "basket" else CREAM,
        )
        if kind == "basket":
            for y in (0.18, 0.36, 0.54):
                part(y, 0.48, 0.055, 0.012, dz=width * 0.435 + 0.006, tint=INK)
    elif kind == "lamp":
        part(0.06, 0.44, 0.12, 0.44)
        part(0.66, 0.08, 1.08, 0.08, tint=INK)
        part(1.45, 0.61, 0.50, 0.58)
    elif kind == "plant":
        part(0.25, 0.48, 0.50, 0.48)
        part(0.72, 0.38, 0.44, 0.38, tint=0x378049)
        part(1.06, 0.69, 0.24, 0.54, tint=0x558C35)
        part(1.30, 0.42, 0.24, 0.38, tint=0x427933)
    elif kind in ("window", "art", "door", "screen"):
        w, h, y = {
            "window": (1.8, 1.25, 1.66),
            "art": (1.2, 0.85, 1.68),
            "screen": (1.66, 0.95, 1.41),
            "door": (0.99, 2.22, 1.11),
        }[kind]
        part(y, w, h, 0.04, tint=INK)
        if kind == "window":
            for s in (-1, 1):
                part(y, 0.8, h - 0.12, 0.02, s * 0.435, 0.03, 0xB2D9E7)
        else:
            part(y, w - 0.09, h - 0.09, 0.02, dz=0.03, tint=0x374762 if kind == "screen" else color)
            if kind == "door":
                part(0.95, 0.1, 0.055, 0.08, 0.36, 0.08, CREAM)
            if kind == "art":
                part(y, 0.46, 0.52, 0.01, -0.18, 0.045, CREAM)
    elif kind == "bookcase":
        part(1.05, 1.36, 2.1, 0.08, dz=-0.17, tint=WOOD)
        for i in range(4):
            part(0.1 + i * 0.5, 1.36, 0.08, 0.36, dz=0.05, tint=WOOD)
            for j in range(4):
                height = 0.23 + 0.04 * ((i + j) % 4)
                part(
                    0.14 + i * 0.5 + height / 2,
                    0.14,
                    height,
                    0.25,
                    j * 0.16 - 0.51 + (i % 2) * 0.50,
                    0.03,
                    COLORS[(i * 3 + j) % len(COLORS)],
                )
    elif kind in ("cabinet", "wardrobe", "counter"):
        w, h, d = {
            "cabinet": (1.35, 0.91, 0.46),
            "wardrobe": (1.61, 2.29, 0.68),
            "counter": (2.34, 0.91, 0.78),
        }[kind]
        part(h / 2, w, h, d, tint=WOOD)
        for s in (-1, 1):
            part(h / 2, w * 0.48, h - 0.10, 0.04, s * w / 4, d / 2 + 0.02)
        if kind == "counter":
            part(h + 0.04, w + 0.04, 0.08, d + 0.1, tint=CREAM)
    else:
        w, h, d = {
            "table": (0.92, 0.73, 0.57),
            "chair": (0.62, 0.45, 0.57),
            "stool": (0.57, 0.45, 0.52),
            "dining": (1.65, 0.79, 0.89),
            "desk": (1.52, 0.72, 0.75),
        }[kind]
        part(h + 0.075, w, 0.15, d)
        for a in (-1, 1):
            for b in (-1, 1):
                part(h / 2, 0.08, h, 0.08, a * (w / 2 - 0.08), b * (d / 2 - 0.08), INK)
        if kind == "chair":
            part(h + 0.45, w, 0.60, 0.12, dz=-0.225)
        if kind == "desk":
            part(1, 0.08, 0.26, 0.08, dz=-0.18, tint=INK)
            part(1.38, 0.87, 0.5, 0.09, dz=-0.18, tint=INK)
        if kind == "dining":
            for s in (-1, 1):
                part(0.26, 0.5, 0.52, 0.49, dz=s * 0.78, tint=WOOD)
                part(0.8, 0.50, 0.56, 0.08, dz=s * 0.98, tint=WOOD)
    return parts


def textured(seed: int, boxes: list[Box]) -> Mesh:
    """Keep baseline UVs and texture identity as objects translate and turn."""
    mesh = baseline(seed, boxes=boxes)
    rng = np.random.default_rng([seed, 1])
    y, x = np.indices((256, 256))
    strengths = {name: rng.uniform(0.07, 0.65) for name in dict.fromkeys(b.name for b in boxes)}
    for b, tile in zip(boxes, mesh.texture.reshape(-1, 256, 256, 3), strict=True):
        rgb = np.array([(b.color >> j) & 255 for j in (16, 8, 0)], dtype="f")
        strength = strengths[b.name]
        pattern = np.zeros((256, 256), "f")
        if b.name == "boards":
            strength = 0.20
            pattern[:] = rng.uniform(-14, 14, 32)[y // 8]
            pattern[(y % 8 == 0) | ((x + 23 * (y // 8)) % 64 == 0)] -= 35
        elif b.name == "tiles":
            strength = 0.085
            pattern[(x % 16 == 0) | (y % 16 == 0)] = -48
        elif b.name in ("carpet", "rug"):
            strength = 0.4
            pattern[:] = rng.normal(0, 10, pattern.shape)
            if b.name == "rug":
                cv2.rectangle(pattern, (9, 9), (246, 246), 60, 5)
        elif b.name == "wall":
            strength = 0.055
            if rng.random() < 0.4:
                pattern[:] = 12 * np.cos(x * np.pi / 7) + 6 * np.cos(y * np.pi / 5)
        elif b.name == "ceiling":
            strength = 0.03
        tile[:] = np.clip(rgb + (tile - rgb) * strength + pattern[:, :, None], 0, 255)
    # Baseline shares one tile across six faces. Use separate brightness
    # for the two vertical axes and horizontal faces to keep edges readable
    # even on nearly plain upholstery. These are materials in the simulator.
    mesh.texture = np.concatenate(
        [
            cv2.convertScaleAbs(mesh.texture, alpha=0.76),
            mesh.texture,
            cv2.convertScaleAbs(mesh.texture, alpha=0.9),
        ],
        axis=1,
    )
    mesh.uv[:, :, 0] += np.tile(np.repeat([0, 256, 512], 4), len(boxes))[:, None]
    return mesh
