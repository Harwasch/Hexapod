"""Segment mesh components, group contacting parts and associate image evidence."""

from dataclasses import dataclass, field, replace
from typing import Any

import cv2
import numpy as np

from agent.geometry import Frame, Part, components, fit, packed, rgb
from agent.shell import Surface, on_plane
from agent.spatial import spatial
from agent.vision import Detection, locate
from protocol import Packet


@dataclass
class Spot:
    name: str
    body: Part
    parts: list[Part]
    appearance: list[float]
    suggestion: str | None = None
    certainty: float = 0.8

    @property
    def stage(self) -> str:
        if self.name in ("person", "pet", "dog", "cat"):
            return "movers"
        return "big" if self.body.size.max() >= 0.75 else "small"


def foreground(packet: Packet, shell: list[Surface]) -> list[np.ndarray]:
    # ARKit can return a single connected component containing both a wall
    # and furniture. Remove supporting triangles before finding connectivity.
    indices = np.array(packet.indices, dtype=int).reshape(-1, 3)
    if not len(indices):
        return []
    vertices = np.array(packet.values).reshape(-1, 3)
    keep = np.ones(len(indices), dtype=bool)
    for surface in shell:
        if surface.name == "opening":
            continue
        axis = 2 if surface.name == "wall" else 1
        distance = np.abs((vertices - surface.part.center) @ surface.part.rotation[:, axis])
        if distance.max() > 0.16 or distance.max() < 0.035:
            keep &= ~(distance[indices] < 0.035).all(1)
    return components(replace(packet, indices=tuple(indices[keep].ravel().tolist())))


def segments(mesh: list[Packet], shell: list[Surface]) -> list[list[Part]]:
    parts = []
    for packet in mesh:
        for index, pts in enumerate(foreground(packet, shell)):
            p = fit(pts, packet.color)
            # A small wall-mounted panel or a book is not part of the support.
            if any(
                (
                    on_plane(pts, s)
                    or (
                        p.size[0] > 3
                        and p.size[1] < 0.2
                        and abs(p.center[1] - s.part.center[1]) < 0.2
                    )
                )
                and (p.size[0] > 2.6 or p.size[1] > 2 or s.name == "path")
                for s in shell
            ):
                continue
            p.source = (id(packet), index)
            parts.append(p)
    if not parts:
        return []
    bounds = np.array([p.bounds for p in parts])
    lo, hi = bounds[:, :3], bounds[:, 3:]
    gaps = lo[:, None] - hi
    touch = (np.maximum(gaps, gaps.transpose(1, 0, 2)) < 0.045).all(2)
    # A few centimetres of clearance between neighbours separates them.
    horizontal_gap = np.maximum(gaps, gaps.transpose(1, 0, 2))[:, :, [0, 2]].max(2)
    touch &= horizontal_gap < 0.02
    # Keep the contents on a shelf or tabletop separate from the furniture.
    for i, p in enumerate(parts):
        w, h, d = p.size
        if w < 0.6 and h < 0.6 and d < 0.6:
            for j, q in enumerate(parts):
                if (
                    q.size.max() >= 0.6
                    and q.center[1] < p.center[1]
                    and abs(lo[i, 1] - hi[j, 1]) < 0.04
                ):
                    touch[i, j] = touch[j, i] = False
                if q.size.max() >= 0.6 and q.size[1] > 1.9:
                    touch[i, j] = touch[j, i] = False
    # Independently supported, adjacent objects like a planter beside a cabinet.
    for i, j in zip(*np.nonzero(np.triu(touch, 1)), strict=True):
        if min(parts[i].size[1], parts[j].size[1]) > 0.3 and max(lo[i, 1], lo[j, 1]) < 0.1:
            touch[i, j] = touch[j, i] = False
    pending = set(range(len(parts)))
    groups = []
    while pending:
        todo = [pending.pop()]
        group = []
        while todo:
            index = todo.pop()
            group.append(parts[index])
            neighbors = pending.intersection(np.flatnonzero(touch[index]))
            pending -= neighbors
            todo.extend(sorted(neighbors))
        groups.append(group)
    return groups


def label(body: Part, parts: list[Part], *, spatial_scan: bool = False) -> str:
    w, h, d = body.size
    if not spatial_scan and h > 1.3 and w < 0.95 and d < 0.65:
        return "person"
    if h > 1.8 and w > 1.5:
        return "shelf"
    if h > 1.2 and len(parts) > 5:
        return "plant"
    if d < 0.25 and h > 0.65:
        return "panel"
    if w > 2 and d > 0.8:
        return "sofa"
    if w > 1.2 and h < 0.9:
        return "table" if len(parts) > 1 else "console"
    if w > 0.65 and 0.65 < h < 1.3:
        return "chair"
    if min(w, h, d) < 0.17 and max(w, h, d) < 0.65:
        return "book"
    return "box"


def triangulated(
    views: list[Frame], hints: list[list[Detection]], objects: list[Spot]
) -> list[Spot]:
    """Unmeshed sightings need two independent rays and supported colour regions."""
    matches = []
    # A single ambiguous association can put a phantom between two objects.
    # Swatches already tied to an existing ID only help mesh association.
    unique = []
    for frame in hints:
        names = [d.name for d in frame if d.confidence >= 0.6 and not d.instance]
        unique.append(
            [
                d
                for d in frame
                if names.count(d.name) == 1 and d.confidence >= 0.6 and not d.instance
            ]
        )
    for name, center in locate(views, unique).items():
        if any(
            (abs((center - o.body.center) @ o.body.rotation) <= o.body.size / 2 + 0.12).all()
            for o in objects
        ):
            continue
        samples = []
        for f, detections in zip(views, unique, strict=True):
            uv, z = f.project(center)
            for d in detections:
                if d.name != name or z <= 0 or np.linalg.norm(d.xy - uv) > f.k[0] * 0.04:
                    continue
                x, y = map(int, d.xy)
                h, w = f.image.shape[:2]
                if not (0 <= x < w and 0 <= y < h):
                    continue
                mask = np.zeros((h + 2, w + 2), np.uint8)
                count, _, _, (_, _, width, height) = cv2.floodFill(
                    f.image.copy(),
                    mask,
                    (x, y),
                    (0, 0, 0),
                    (35, 35, 35),
                    (35, 35, 35),
                    flags=4 | cv2.FLOODFILL_FIXED_RANGE | cv2.FLOODFILL_MASK_ONLY,
                )
                if 24 <= count < h * w / 4:
                    color = np.median(f.image[mask[1:-1, 1:-1] > 0], axis=0)
                    samples.append((width * z / f.k[0], height * z / f.k[1], color, d.confidence))
        if len(samples) < 2:
            continue
        width, height = np.median([s[:2] for s in samples], axis=0)
        color = np.median([s[2] for s in samples], axis=0)
        # Depth is an inferred symmetric footprint until a mesh supplies shape.
        part = Part(center, np.array([width, height, width]), np.eye(3), packed(color))
        matches.append(
            Spot(name, part, [part], (color / 255).tolist(), certainty=min(s[3] for s in samples))
        )
    return matches


def spot(
    mesh: list[Packet], shell: list[Surface], views: list[Frame], detections: list[list[Detection]]
) -> list[Spot]:
    objects = []
    # A static slice through a shelf or a panel also has human dimensions.
    # Spatial chunks need visual votes below or a separate motion track.
    spatial_scan = bool(mesh) and all(p.color in (0, 0xA5B8CD) for p in mesh)
    groups = spatial(mesh, shell, views) if spatial_scan else segments(mesh, shell)
    for parts in groups:
        primary = max(parts, key=lambda p: p.size.prod())
        body = fit(np.concatenate([p.vertices for p in parts]), primary.color)
        name = label(body, parts, spatial_scan=spatial_scan)
        colors = [rgb(primary.color)]
        votes = []
        for f, found in zip(views, detections, strict=True):
            xy, z = f.project(body.vertices)
            if z.min() < 0.05:
                continue
            h, w = f.image.shape[:2]
            low = np.maximum(0, xy.min(0).astype(int))
            high = np.minimum([w, h], xy.max(0).astype(int) + 1)
            if (high <= low).any():
                continue
            crop = f.image[low[1] : high[1], low[0] : high[0]].reshape(-1, 3)
            similar = crop[np.linalg.norm(crop - rgb(primary.color), axis=1) < 65]
            if len(similar) > 10:
                colors.append(np.median(similar, axis=0))
            for hint in found:
                dist = np.linalg.norm((hint.xy - (high + low) / 2) / (high - low))
                if dist < 0.38:
                    votes.append((hint.confidence * (1 - dist), hint))
        color = np.average(colors, axis=0)
        body.color = packed(color)
        candidate = Spot(name, body, parts, (color / 255).tolist())
        if votes:
            weight, best = max(votes, key=lambda v: v[0])
            if weight > 0.55 and (not best.instance or best.name == name):
                candidate.name = best.name
                candidate.suggestion = best.instance
                candidate.certainty = best.confidence
        objects.append(candidate)
    objects.extend(triangulated(views, detections, objects))
    order = ["big", "small", "movers"]
    return sorted(objects, key=lambda s: (order.index(s.stage), -s.body.size.prod()))


@dataclass
class Match:
    status: str
    score: float
    prior: dict[str, Any] | None = None


@dataclass
class Library:
    classes: dict[str, dict[str, Any]] = field(default_factory=dict)
    instances: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def load(cls, data: dict[str, Any]) -> "Library":
        return cls({c["name"]: c for c in data["classes"]}, {i["id"]: i for i in data["instances"]})

    def match(self, s: Spot, used: set[str]) -> Match:
        if s.certainty < 0.5:
            return Match("unsure", s.certainty)
        if s.name not in self.classes:
            return Match("new class", s.certainty)
        c = self.classes[s.name]
        if (s.body.size < c["minSize"]).any() or (s.body.size > c["maxSize"]).any():
            return Match("unsure", 0.25)
        candidates = []
        for key, item in self.instances.items():
            if key in used or item["className"] != s.name:
                continue
            distance = np.linalg.norm(s.body.center - item["pose"][:3])
            shape = np.mean(np.abs(np.log(s.body.size / item["size"])))
            difference = np.linalg.norm(np.subtract(s.appearance, item["appearance"][:3]))
            score = (
                0.55 * np.exp(-difference * 3) + 0.35 * np.exp(-shape * 3) + 0.1 * np.exp(-distance)
            )
            candidates.append(
                (
                    min(1.0, float(score) + 0.08 * (s.suggestion == key)),
                    distance,
                    shape,
                    difference,
                    item,
                )
            )
        candidates.sort(key=lambda r: -r[0])
        if not candidates or candidates[0][0] < 0.55:
            return Match("new instance", s.certainty)
        score, distance, shape, difference, item = candidates[0]
        if score < 0.68 or (len(candidates) > 1 and score - candidates[1][0] < 0.025):
            return Match("unsure", score)
        changed = (
            distance > 0.05
            or shape > 0.05
            or difference > 0.08
            or abs(np.dot(item["pose"][3:], s.body.pose[3:])) < 0.995
        )
        return Match("changed" if changed else "known", score, item)
