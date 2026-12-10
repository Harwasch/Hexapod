"""Colours shared by the world's materials, written as sRGB and converted to Blender's linear values."""

from __future__ import annotations


def srgb(hex_or_rgb, alpha: float = 1.0) -> tuple[float, float, float, float]:
    if isinstance(hex_or_rgb, str):
        h = hex_or_rgb.lstrip("#")
        rgb = [int(h[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    else:
        rgb = list(hex_or_rgb)

    def lin(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return (lin(rgb[0]), lin(rgb[1]), lin(rgb[2]), alpha)


# Dry annual grassland, late summer: the real-time engine's palette (terrain.ts groundColor).
GOLD = srgb("#d3ae5e")
STRAW = srgb("#ecd394")
OCHRE = srgb("#b4863b")
OLIVE = srgb("#7f8143")
PALE = srgb("#e6d7ac")
BRONZE = srgb("#a07a42")
SAGE = srgb("#a6a37e")

# Grass blades themselves: bleached straw, bronze, a little grey-green, and the darker thatch.
BLADE_STRAW = srgb("#d9c08a")
BLADE_BLEACH = srgb("#e8dcb8")
BLADE_BRONZE = srgb("#a8783e")
BLADE_GREYGREEN = srgb("#8f9271")
BLADE_BASE = srgb("#6e5a3a")
SEED_HEAD = srgb("#efe2bd")
THATCH = srgb("#9c8a68")

# Oaks.
VALLEY_LEAF = srgb("#4f5f2c")
BLUE_LEAF = srgb("#6d7a64")
BARK_TINT = srgb("#8a857c")

# Scotch broom and the flagging tape.
BROOM_STEM = srgb("#3f6a2a")
BROOM_FLOWER = srgb("#f2c618")
FLAG_PINK = srgb("#ff3f8f")
