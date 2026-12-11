"""Read the timeline exporter's JSON (tools/film/timeline/out) into one normalised form.

The exporter's schema is the contract in tools/film/README.md. Until its files exist, the stand-in
in standin.py supplies the same shapes. All coordinates are Blender (Z up, +Y north, +X east).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import standin

FILM = Path(__file__).resolve().parents[2]
OUT = FILM / "timeline" / "out"


@dataclass
class Grid:
    origin: tuple[float, float]
    spacing: tuple[float, float]
    heights: np.ndarray  # (ny, nx), row j at y = origin[1] + j * spacing[1]

    @property
    def extent(self) -> tuple[float, float, float, float]:
        ny, nx = self.heights.shape
        x0, y0 = self.origin
        return x0, x0 + (nx - 1) * self.spacing[0], y0, y0 + (ny - 1) * self.spacing[1]

    def covers(self, x, y) -> np.ndarray:
        x0, x1, y0, y1 = self.extent
        return (x >= x0) & (x <= x1) & (y >= y0) & (y <= y1)

    def sample(self, x, y) -> np.ndarray:
        """Bilinear height; outside the grid the edge value."""
        ny, nx = self.heights.shape
        fx = np.clip((x - self.origin[0]) / self.spacing[0], 0, nx - 1.000001)
        fy = np.clip((y - self.origin[1]) / self.spacing[1], 0, ny - 1.000001)
        i = np.floor(fx).astype(np.int64)
        j = np.floor(fy).astype(np.int64)
        u = fx - i
        v = fy - j
        h = self.heights
        return (
            h[j, i] * (1 - u) * (1 - v)
            + h[j, i + 1] * u * (1 - v)
            + h[j + 1, i] * (1 - u) * v
            + h[j + 1, i + 1] * u * v
        )


@dataclass
class Terrain:
    """Nested heightfields, finest first: each point reads the finest grid that covers it."""

    grids: list[Grid]

    @property
    def extent(self) -> tuple[float, float, float, float]:
        e = [g.extent for g in self.grids]
        return (
            min(a[0] for a in e),
            max(a[1] for a in e),
            min(a[2] for a in e),
            max(a[3] for a in e),
        )

    def sample(self, x, y) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        y = np.asarray(y, dtype=np.float64)
        out = self.grids[-1].sample(x, y)
        done = np.zeros(np.shape(x), dtype=bool)
        for g in self.grids:
            m = g.covers(x, y) & ~done
            if np.any(m):
                out = np.where(m, g.sample(x, y), out)
                done |= m
        return out


@dataclass
class World:
    terrain: Terrain
    oaks: list[dict]
    broom: list[dict]
    swath: dict
    rows: list[float]
    standin: bool = False
    # The rows as walked: {y, from, to} (from/to Blender x, y, z), in the robot's order.
    row_paths: list[dict] = field(default_factory=list)
    # The real place's shrubs ({pos, scale, yaw}); None on the procedural hill.
    shrubs: list[dict] | None = None
    # The real place's ground colour (world.json "albedo": NAIP textures, their extents and
    # their grass colour); None on the procedural hill.
    albedo: dict | None = None


@dataclass
class Timeline:
    fps: int
    sun_dir: tuple[float, float, float]
    frames: list[dict]
    pulls: list[dict] = field(default_factory=list)
    chapters: list[dict] = field(default_factory=list)
    standin: bool = False

    @property
    def sun_elevation(self) -> float:
        return math.asin(max(-1.0, min(1.0, self.sun_dir[2])))

    @property
    def sun_azimuth(self) -> float:
        """Compass azimuth (radians clockwise from north = +Y)."""
        return math.atan2(self.sun_dir[0], self.sun_dir[1]) % (2 * math.pi)


def _vec(v) -> list[float]:
    if isinstance(v, dict):
        return [float(v.get("x", 0)), float(v.get("y", 0)), float(v.get("z", 0))]
    return [float(c) for c in v]


def _grid(t: dict) -> Grid:
    heights = t.get("heights")
    if "nx" in t:
        nx, ny = int(t["nx"]), int(t["ny"])
    else:
        nx, ny = (int(v) for v in t["size"])
    spacing = t.get("spacing", 1.0)
    if not isinstance(spacing, (list, tuple)):
        spacing = [spacing, spacing]
    origin = (t["x0"], t["y0"]) if "x0" in t else t.get("origin", [0.0, 0.0])
    arr = np.asarray(heights, dtype=np.float32)
    if arr.ndim == 1:
        arr = arr.reshape(ny, nx)
    return Grid(
        (float(origin[0]), float(origin[1])),
        (float(spacing[0]), float(spacing[1])),
        arr,
    )


def _terrain(t: dict) -> Terrain:
    grids = [_grid(g) for g in t["grids"]] if "grids" in t else [_grid(t)]
    grids.sort(key=lambda g: g.spacing[0])
    return Terrain(grids)


SPECIES = {"valley-wide": "wide", "wide": "wide", "valley": "valley", "blue": "blue"}


def load_world(path: Path | None = None) -> World:
    """world.json, or the stand-in hill when the exporter has not written it yet."""
    path = path or OUT / "world.json"
    if path.exists():
        d = json.loads(path.read_text())
        standin_flag = False
    else:
        d = standin.world()
        standin_flag = True
    terrain = _terrain(d["terrain"] if "terrain" in d else d["heightfield"])
    oaks = [
        {
            "pos": _vec(o["pos"]),
            "scale": float(o.get("scale", 1.0)),
            "yaw": float(o.get("yaw", 0.0)),
            "species": SPECIES.get(str(o.get("species", "valley")), "valley"),
            "wide": float(o.get("wide", 1.0)),
            "tall": float(o.get("tall", 1.0)),
            "lean": float(o.get("lean", 0.0)),
            "lean_axis": _vec(o.get("leanAxis", [1.0, 0.0, 0.0])),
            "tone": float(o.get("tone", 1.0)),
            "warm": float(o.get("warm", 0.0)),
        }
        for o in d.get("oaks", [])
    ]
    broom = [
        {
            "id": b.get("id", i),
            "pos": _vec(b["pos"]),
            "scale": float(b.get("scale", 1.0)),
            "yaw": float(b.get("yaw", (i * 2.399) % (2 * math.pi))),
        }
        for i, b in enumerate(d.get("broom", d.get("targets", [])))
    ]
    rows = [r["y"] if isinstance(r, dict) else float(r) for r in d.get("rows", [])]
    row_paths = [
        {"y": float(r["y"]), "from": _vec(r["from"]), "to": _vec(r["to"])}
        for r in d.get("rows", [])
        if isinstance(r, dict) and "from" in r and "to" in r
    ]
    shrubs = d.get("shrubs")
    if shrubs is not None:
        shrubs = [
            {
                "pos": _vec(s["pos"]),
                "scale": float(s.get("scale", 1.0)),
                "yaw": float(s.get("yaw", 0.0)),
            }
            for s in shrubs
        ]
    return World(
        terrain,
        oaks,
        broom,
        d.get("swath", {}),
        rows,
        standin_flag,
        row_paths,
        shrubs,
        d.get("albedo"),
    )


def _camera(c: dict) -> dict:
    out = {
        "pos": _vec(c.get("pos", c.get("position"))),
        "look": _vec(c.get("look", c.get("lookAt"))),
    }
    if "fov" in c:
        out["fov"] = float(c["fov"])
    elif "lens" in c:
        out["lens"] = float(c["lens"])
    else:
        out["fov"] = 40.0
    if "lens" in c:
        out["lens"] = float(c["lens"])
    return out


def load_timeline(path: Path | None = None) -> Timeline:
    """timeline.json, or the stand-in (one frame per look-dev shot)."""
    path = path or OUT / "timeline.json"
    if path.exists():
        d = json.loads(path.read_text())
        standin_flag = False
    else:
        d = standin.timeline()
        standin_flag = True
    sun = d.get("sun", {})
    sun_dir = _vec(sun.get("toSun", sun.get("dir")) if isinstance(sun, dict) else sun)
    n = math.sqrt(sum(c * c for c in sun_dir)) or 1.0
    frames = []
    for f in d.get("frames", []):
        cams = f.get("camera", f.get("cameras", f))
        robot = f.get("robot")
        if isinstance(robot, dict):
            robot = robot.get("root", robot.get("pos"))
        frames.append(
            {
                "frame": int(f.get("f", f.get("frame", 0))),
                "chapter": f.get("chapter", ""),
                "wide": _camera(cams["wide"]),
                "tall": _camera(cams["tall"]),
                "robot": _vec(robot) if robot else None,
                "focus": f.get("focus"),
            }
        )
    # A plant is hidden from the first whole frame at or after its (fractional) lift frame.
    pulls = [
        {
            "plant": p.get("plant", p.get("id")),
            "lift": math.ceil(float(p.get("lift", p.get("liftFrame", 0)))),
        }
        for p in d.get("pulls", d.get("pullEvents", []))
    ]
    return Timeline(
        int(d.get("fps", 24)),
        (sun_dir[0] / n, sun_dir[1] / n, sun_dir[2] / n),
        frames,
        pulls,
        list(d.get("chapters", [])),
        standin_flag,
    )
