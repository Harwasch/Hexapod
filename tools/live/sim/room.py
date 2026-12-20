"""Analytic room in metres. A single model feeds RGB, axial depth, mesh and truth."""

from __future__ import annotations

import base64
import json
from dataclasses import asdict, replace
from math import cos, sin
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from change.geometry import FACES, Box, render

__all__ = ["Box", "render", "FACES"]

cv2.setNumThreads(1)


def furniture() -> list[Box]:
    oak, brass, ink, linen, teal = 0xBC8656, 0xF6B659, 0x253044, 0xF2DEC4, 0x3A8587
    items = [
        Box("floor", (0, -0.06, 0), (7, 0.12, 5.6), 0xAC876E),
        Box("wall", (0, 1.45, -2.8), (7, 2.9, 0.08), 0xE2DACE),
        Box("wall", (-3.5, 1.45, 0), (0.08, 2.9, 5.6), 0xCDD5D3),
        Box("rug", (-0.4, 0.015, 0.02), (4, 0.03, 2.65), 0x54647E),
        Box("rug", (-0.4, 0.034, 0.02), (3.84, 0.01, 2.49), 0xD7B393),
        Box("sofa", (-1.15, 0.27, -1.77), (3.3, 0.4, 1.22), teal),
        Box("sofa", (-1.15, 0.68, -2.22), (3.28, 0.9, 0.31), 0x29696D),
        Box("table", (-0.75, 0.49, -0.04), (1.85, 0.1, 0.92), oak),
        Box("book", (-0.99, 0.57, -0.04), (0.43, 0.06, 0.31), ink, 0.13),
        Box("book", (-0.99, 0.62, -0.04), (0.41, 0.04, 0.3), 0xE88C51, -0.1),
        Box("chair", (1.55, 0.47, 0.51), (0.89, 0.17, 0.88), 0xD65B37, -0.42),
        Box("chair", (1.94, 0.83, 0.68), (0.14, 0.73, 0.88), 0xE87743, -0.42),
        Box("TV", (-3.39, 1.52, 0.63), (0.09, 1.16, 1.98), ink),
        Box("TV", (-3.33, 1.52, 0.63), (0.04, 1.06, 1.88), 0x405C7C),
        Box("console", (-3.15, 0.33, 0.63), (0.58, 0.55, 2.4), oak),
        Box("art", (-1.22, 2.01, -2.71), (1.68, 1.13, 0.06), ink),
        Box("art", (-1.22, 2.01, -2.66), (1.56, 1, 0.05), linen),
        Box("art", (-1.45, 2, -2.61), (0.8, 0.69, 0.04), 0xCF6240),
        Box("art", (-0.84, 2.08, -2.6), (0.28, 0.52, 0.05), brass),
        Box("plant", (-2.7, 0.34, 2.12), (0.55, 0.66, 0.55), 0xB56342),
        Box("plant", (-2.7, 1, 2.12), (0.065, 1.1, 0.065), 0x544532),
    ]
    for i in range(3):
        x = -2.09 + i * 0.94
        items.extend(
            [
                Box("sofa", (x, 0.52, -1.74), (0.91, 0.2, 0.94), 0x539A9D),
                Box("sofa", (x, 0.84, -2), (0.91, 0.66, 0.26), 0x448889),
            ]
        )
    for side in [-1, 1]:
        items.extend(
            [
                Box("sofa", (-1.15 + 1.5 * side, 0.6, -1.77), (0.3, 0.72, 1.22), teal),
                Box(
                    "cushion",
                    (-1.15 + 1.02 * side, 0.91, -1.7),
                    (0.44, 0.53, 0.24),
                    brass if side == 1 else linen,
                    0.2 * side,
                ),
                Box("shelf", (2.22 + side * 1.01, 1.23, -2.43), (0.08, 2.46, 0.56), oak),
            ]
        )
        for end in [-1, 1]:
            items.append(
                Box(
                    "table",
                    (-0.75 + side * 0.79, 0.26, -0.04 + end * 0.33),
                    (0.09, 0.46, 0.09),
                    ink,
                )
            )
            items.append(
                Box("chair", (1.55 + side * 0.28, 0.24, 0.51 + end * 0.28), (0.07, 0.43, 0.07), ink)
            )
    for i in range(5):
        items.append(Box("shelf", (2.22, 0.1 + i * 0.58, -2.43), (2, 0.08, 0.56), oak))
        if i < 4:
            for j in range(5):
                h = 0.26 + 0.15 * cos(i + j) ** 2
                items.append(
                    Box(
                        "book",
                        (1.43 + j * 0.16 + i % 2 * 0.82, 0.14 + i * 0.58 + h / 2, -2.36),
                        (0.13, h, 0.32),
                        [teal, brass, ink, 0xB54935, linen][(i + j) % 5],
                    )
                )
    for i in range(11):
        a = i * 2.4
        items.append(
            Box(
                "plant",
                (-2.7 + 0.21 * cos(a), 1 + i * 0.073, 2.12 + 0.21 * sin(a)),
                (0.68, 0.15, 0.19),
                [0x30724F, 0x629652, 0x80A153][i % 3],
                -a,
            )
        )
    return items


BASE = furniture()


def world(t: float, timeline: list[dict[str, Any]]) -> list[Box]:
    boxes = BASE.copy()
    for event in timeline:
        dt = t - event["at"]
        if dt < 0:
            continue
        if event["op"] == "move":
            boxes = [
                replace(b, center=tuple(np.add(b.center, event["delta"]).tolist()))
                if b.name == event["name"]
                else b
                for b in boxes
            ]
        elif event["op"] == "walk" and dt < event["duration"]:
            x, y, z = np.array(event["start"]) + np.array(event["velocity"]) * dt
            boxes.extend(
                [
                    Box("person", (x, y + 1.14, z), (0.48, 0.72, 0.29), 0x274AC8),
                    Box("person", (x, y + 1.65, z), (0.27, 0.3, 0.28), 0xC98C64),
                ]
            )
            for side in [-1, 1]:
                boxes.append(
                    Box(
                        "person",
                        (x + 0.14 * side, y + 0.4, z + 0.18 * side * sin(5 * dt)),
                        (0.18, 0.8, 0.19),
                        0x283851,
                    )
                )
    return boxes


def look(
    eye: tuple[float, float, float], target: tuple[float, float, float] = (0, 0.92, -0.95)
) -> tuple[float, ...]:
    z = np.subtract(eye, target)
    z /= np.linalg.norm(z)
    x = np.cross([0, 1, 0], z)
    x /= np.linalg.norm(x)
    q = Rotation.from_matrix(np.column_stack([x, np.cross(z, x), z])).as_quat()
    return (*eye, *q.tolist())


FIXED = [look((3.17, 2.5, 2.5)), look((-3.16, 2.42, 2.53))]


def path(t: float) -> tuple[float, ...]:
    return look((2.34 * sin(t * 0.28), 1.59 + 0.06 * sin(t * 3), 2.46 + 0.24 * cos(t * 0.56)))


def export(file: Path, timeline: list[dict[str, Any]]) -> None:
    file.write_text(
        json.dumps(
            {
                "boxes": [asdict(b) for b in BASE],
                "cameras": FIXED,
                "timeline": timeline,
                "normalizedIntrinsics": [0.72, 1.28, 0.5, 0.5],
            },
            indent=2,
        )
    )


def scan_still(rgb: np.ndarray) -> str | None:
    image = cv2.resize(rgb, (320, 180), interpolation=cv2.INTER_AREA)
    ok, jpeg = cv2.imencode(
        ".jpg", cv2.cvtColor(image, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 55]
    )
    return base64.b64encode(jpeg).decode() if ok and len(jpeg) <= 10500 else None
