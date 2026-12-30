"""Local, synthetic scenes. Site dimensions and outline errors are in spin metres."""

from __future__ import annotations

import math

from sim.room import BASE, Box

SITES = {"studio": "Studio", "property": "Two acres", "factory": "Factory"}


def scene(
    site: str, sequence: int
) -> tuple[list[Box], tuple[float, float, float], tuple[float, float, float]]:
    angle = -1.45 + sequence * 0.18
    if site == "studio":
        eye = (2.05 * math.sin(angle), 1.62 + 0.26 * math.cos(angle), 1.36 + 0.84 * math.cos(angle))
        return BASE, eye, (0.36 * eye[0], 0.89, -1.04)
    x = 6 * math.sin(angle)
    if site == "property":
        boxes = [
            Box("floor", (0, -0.1, 0), (101.17, 0.2, 80), 0x879651),
            Box("track", (0, 0.015, 9), (4, 0.03, 22), 0xBD925A),
            Box("barn", (0, 2, -6), (11, 4, 8), 0xBA5038),
            Box("roof", (0, 4.1, -6), (12, 0.25, 9), 0x465469),
            Box("door", (0, 1.6, -1.94), (3, 3.2, 0.12), 0xF4D7A6),
            Box("hay", (3, 0.6, -1), (1.6, 1.2, 1), 0xEDB950),
            Box("tree", (-7, 1.5, 1), (0.4, 3, 0.4), 0x985E41),
            Box("tree", (-7, 4, 1), (3, 3, 3), 0x426D42),
        ]
    elif site == "factory":
        boxes = [
            Box("floor", (0, -0.1, 0), (110, 0.2, 66), 0x818C99),
            Box("aisle", (0, 0.01, 1), (110, 0.02, 0.22), 0xFFBF34),
        ]
        for i in range(-5, 6):
            boxes.append(Box("post", (5 * i, 4, -4), (0.35, 8, 0.35), 0x305679))
            for j in range(3):
                y = 2.0 * j
                boxes.append(Box("rack", (5 * i + 2.5, y + 0.14, -4), (5, 0.28, 3), 0xFD9647))
                boxes.append(Box("crate", (5 * i + 2, y + 1, -4), (3.6, 1.42, 2.5), 0xBB8853))
    else:
        raise ValueError("Unknown simulated site")
    return boxes, (x, 4.5 + math.cos(angle), 4), (x * 0.55, 1.1, -2)
