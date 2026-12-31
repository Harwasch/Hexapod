"""Local, synthetic scenes. Site dimensions and outline errors are in spin metres."""

from __future__ import annotations

import math
from typing import Any

from sim.room import BASE, Box

SITES = {"door": "Studio", "studio": "Studio", "property": "Two acres", "factory": "Factory"}


def scene(
    site: str, sequence: int
) -> tuple[list[Box], tuple[float, float, float], tuple[float, float, float]]:
    angle = -1.45 + sequence * 0.18
    if site == "door":
        boxes = [
            b
            for b in BASE
            if b.name != "shelf"
            and not (b.name == "book" and b.center[0] > 0)
            and not (b.name == "wall" and b.center[2] < -2)
        ]
        boxes.extend(
            [
                Box("wall", (-1.15, 1.45, -2.8), (4.7, 2.9, 0.12), 0xE2DACE),
                Box("wall", (2.85, 1.45, -2.8), (1.3, 2.9, 0.12), 0xE2DACE),
                Box("wall", (1.7, 2.55, -2.8), (1, 0.7, 0.12), 0xE2DACE),
                Box("trim", (1.7, 2.22, -2.72), (1.18, 0.1, 0.14), 0x986038),
                Box("floor", (1.7, -0.06, -4.3), (4, 0.12, 3), 0xB38756),
                Box("wall", (1.7, 1.45, -5.8), (4, 2.9, 0.1), 0x517D80),
                Box("art", (1.65, 1.5, -5.7), (0.9, 1.1, 0.1), 0xF2BC64),
                Box("bench", (1.7, 0.3, -5.3), (2.4, 0.6, 0.8), 0xF2DFBC),
            ]
        )
        for x in [1.15, 2.25]:
            boxes.append(Box("trim", (x, 1.1, -2.72), (0.1, 2.2, 0.14), 0x986038))
        # Remain on the studio side, continuing the sweep while the card is open.
        slide = math.sin((sequence - 6) * 0.21)
        eye = (0.8 + 1.35 * slide, 1.39, 0.55 + 0.4 * slide)
        return boxes, eye, (1.7 - 2 * abs(slide), 1.08, -2.8)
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


def outlines(site: str) -> dict[str, dict[str, Any]]:
    """One area in each state. Only the fictional phone publishes mission geometry."""

    def area(
        key: str, name: str, error: float, x1: float, z1: float, x2: float, z2: float
    ) -> dict[str, Any]:
        return {
            "id": key,
            "name": name,
            "source": "found" if key == "extra" else "spin",
            "error": error,
            "outline": [[x1, z1], [x2, z1], [x2, z2], [x1, z2]],
        }

    if site == "door":
        areas = outlines("studio")
        areas["found"] = area("extra", "Room 2", 0.07, 1.24, -4, 2.16, -1.2) | {
            "floor": 0,
            "ceiling": 2.1,
        }
        return areas
    if site == "studio":
        return {
            "mayFly": area("room", "Studio", 0.03, -3.5, -2.8, 3.5, 2.8),
            "scan": area("sofa", "Lounge", 0.04, -0.85, -2.6, 1.0, 0.6),
            "done": area("west", "West wall", 0.02, -3.25, -2.6, -0.94, 0.6),
            "avoid": area("cables", "Cables", 0.08, -3.27, 0.8, -2.53, 2.45),
            "found": area("extra", "Bookshelves", 0.12, 1.1, -2.15, 2.94, -0.74)
            | {"floor": 0.5, "ceiling": 2},
        }
    if site == "property":
        areas = {
            "mayFly": area("land", "Parcel", 0.9, -50.585, -40, 50.585, 40),
            "scan": area("yard", "Farmyard", 0.45, -40, -16, -8, 22),
            "done": area("house", "House", 0.2, -39, -34, -11, -18),
            "avoid": area("wires", "Wire corridor", 1.6, 23, -37, 30, 37),
            "found": area("extra", "East barn", 0.64, -7, -13, 11, 1) | {"floor": 1, "ceiling": 6},
        }
        areas["mayFly"]["source"] = "parcel"
        areas["scan"]["outline"] = [[-40, -16], [-8, -16], [-8, 9], [9, 9], [9, 22], [-40, 22]]
        return areas
    if site == "factory":
        return {
            "mayFly": area("plant", "Factory", 0.05, -55, -33, 55, 33),
            "scan": area("nw", "Northwest", 0.04, -50, -30, -13, -2),
            "done": area("loading", "Loading dock", 0.07, -50, 2, -16, 27),
            "avoid": area("line", "Assembly line", 0.09, 22, -23, 40, 24),
            "found": area("extra", "Storage racks", 0.25, -12, -13, 15, 0)
            | {"floor": 1, "ceiling": 7},
        }
    raise ValueError("Unknown simulated site")
