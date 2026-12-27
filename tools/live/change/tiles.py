"""Local rigid tiles. One immutable compound per element version, in world metres."""

from dataclasses import dataclass, replace
from math import atan2, cos, sin
from typing import Any
from uuid import uuid4

import numpy as np

from change.geometry import Box
from physics.motion import Shell


@dataclass(frozen=True)
class Tile:
    key: str
    parts: tuple[Box, ...]

    @property
    def name(self) -> str:
        return self.parts[0].name

    @property
    def bounds(self) -> np.ndarray:
        v = np.concatenate([p.vertices() for p in self.parts])
        return np.r_[v.min(0), v.max(0)]

    def translate(self, delta: np.ndarray) -> "Tile":
        return Tile(
            self.key,
            tuple(replace(p, center=tuple((p.center + delta).tolist())) for p in self.parts),
        )

    @classmethod
    def read(cls, element: dict[str, Any]) -> "Tile":
        def box(p: dict[str, Any]) -> Box:
            pose = p["pose"]
            return Box(
                element["class"],
                tuple(pose[:3]),
                tuple(p["size"]),
                p["color"],
                2 * atan2(pose[4], pose[6]),
            )

        return cls(element["id"], tuple(box(p) for p in element["parts"]))

    def element(self, evidence: list[str], provenance: str = "observed") -> dict[str, Any]:
        b = self.bounds
        return {
            "id": self.key,
            "class": self.name,
            "layer": "tiles",
            "pose": [*((b[:3] + b[3:]) / 2).tolist(), 0, 0, 0, 1],
            "bounds": b.tolist(),
            "parts": [
                {
                    "pose": [*p.center, 0, sin(p.yaw / 2), 0, cos(p.yaw / 2)],
                    "size": list(p.size),
                    "color": p.color,
                }
                for p in self.parts
            ],
            "provenance": provenance,
            "evidenceRefs": evidence,
        }


@dataclass(frozen=True)
class ChangeSignal:
    kind: str
    before: Tile | None
    after: Tile | None
    ms: int
    evidence: list[str]

    @property
    def affected(self) -> list[list[float]]:
        return [t.bounds.tolist() for t in (self.before, self.after) if t]


class Tiles:
    def __init__(self, tiles: list[Tile]):
        self.active = {t.key: t for t in tiles}
        self.generation = 0
        self.refresh()

    def refresh(self) -> None:
        self.boxes = [p for t in self.active.values() for p in t.parts]
        floor = next(t for t in self.active.values() if t.name == "floor")
        self.shell = Shell(
            floor.bounds[[0, 2, 3, 5]],
            [
                b[[0, 2, 3, 5]]
                for t in self.active.values()
                if t.name not in ("floor", "wall", "rug")
                and (b := t.bounds)[4] > 0.15
                and b[1] < 1.5
            ],
        )

    def rebuild(self, signal: ChangeSignal) -> None:
        if signal.after:
            self.active[signal.after.key] = signal.after
        elif signal.before:
            del self.active[signal.before.key]
        self.generation += 1
        self.refresh()

    @staticmethod
    def added(center: np.ndarray, size: np.ndarray, color: int) -> Tile:
        return Tile(
            str(uuid4()), (Box("object", tuple(center.tolist()), tuple(size.tolist()), color),)
        )
