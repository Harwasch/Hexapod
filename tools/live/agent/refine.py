"""Property clocks run on observation time, independently of durable scene writes."""

from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from agent.geometry import Frame, Part, packed, rgb
from agent.spot import Spot

JOINTS = [
    "head",
    "neck",
    "pelvis",
    "left hip",
    "left knee",
    "left ankle",
    "right hip",
    "right knee",
    "right ankle",
]


def skeleton(s: Spot) -> np.ndarray:
    """Fit an inferred lower-body rig to gravity-aligned head and leg supports."""
    b = s.body
    w, h, _ = b.size
    up = np.array([0.0, 1.0, 0.0])
    side = b.rotation[:, 0]
    pelvis = b.center - up * h * 0.04
    top = max(s.parts, key=lambda p: p.center[1])
    head = top.center if top.size[1] < 0.3 * h else b.center + up * (0.42 * h)
    joints = [head, head - up * h * 0.09, pelvis]
    for sign in (-1, 1):
        hip = pelvis + sign * side * 0.22 * w
        legs = [
            p
            for p in s.parts
            if p.center[1] < pelvis[1] and sign * ((p.center - pelvis) @ side) > 0
        ]
        if legs:
            leg = min(legs, key=lambda p: p.center[1])
            ankle = leg.center - up * (leg.size[1] / 2)
            knee = leg.center
        else:
            ankle = hip - up * (0.46 * h)
            knee = (hip + ankle) / 2
        joints.extend([hip, knee, ankle])
    return np.stack(joints)


def learn(s: Spot) -> dict[str, Any]:
    human = s.name == "person"
    # Envelopes are priors around a first observation, never measurements
    # of the next instance. Allow thin objects to stand on a different edge.
    return {
        "name": s.name,
        "primitive": "capsule" if human else "cylinder" if s.name == "plant" else "box",
        "version": 1,
        "minSize": (s.body.size * 0.25).tolist(),
        "maxSize": np.maximum(s.body.size * 2, s.body.size.max()).tolist(),
        "articulation": JOINTS if human else [],
        "physics": {"friction": 0.5, "massKg": {"chair": 6, "table": 20, "book": 0.4}.get(s.name)},
    }


def proxy(s: Spot, prior: dict[str, Any]) -> Part:
    # Initial material is a neutral matte. Shape and orientation come from
    # the observed support, constrained by the class envelope.
    return replace(
        s.body,
        size=np.clip(s.body.size, prior["minSize"], prior["maxSize"]),
        color=0x9CABBC,
        primitive=prior["primitive"],
    )


@dataclass
class Observation:
    ms: int
    visit: str
    move: str = ""
    changed: bool = False
    close: bool = False
    event: str = ""
    mass_kg: float | None = None
    friction: float | None = None


@dataclass
class Track:
    properties: dict[str, Any] = field(default_factory=dict)
    parts: list[Part] = field(default_factory=list)

    def update(self, s: Spot, o: Observation, views: list[Frame]) -> set[str]:
        props = self.properties
        refreshed = set()
        human = s.name == "person"

        def write(key: str, value: Any) -> None:
            props[key] = value
            refreshed.add(key)

        def due(name: str, hz: int) -> bool:
            return name not in props or o.ms * hz // 1000 > props[name] * hz // 1000

        if due("poseAt", 10):
            write("poseAt", o.ms)
            old = (
                Part.load({"pose": props["pose"], "size": s.body.size, "color": s.body.color})
                if "pose" in props
                else None
            )
            if old and self.parts:
                delta = s.body.rotation @ old.rotation.T
                self.parts = [
                    replace(
                        p,
                        center=s.body.center + delta @ (p.center - old.center),
                        rotation=delta @ p.rotation,
                    )
                    for p in self.parts
                ]
            write("pose", s.body.pose)
        if human and due("skeletonAt", 30):
            write("skeletonAt", o.ms)
            joints = skeleton(s)
            write("joints", joints.flatten().tolist())
        if human and props.get("move") != o.move:
            write("move", o.move)
            write("clothing", s.body.color)
        if not self.parts or (human and props.get("visit") != o.visit) or (not human and o.changed):
            self.parts = list(s.parts)
            write("shape", s.body.size.tolist())
            write("visit", o.visit)
        if human and "joints" in refreshed and len(self.parts) == len(s.parts):
            self.parts = [
                replace(old, center=new.center, rotation=new.rotation)
                for old, new in zip(
                    sorted(self.parts, key=lambda p: -p.center[1]),
                    sorted(s.parts, key=lambda p: -p.center[1]),
                    strict=True,
                )
            ]
        if "shape" in refreshed or "clothing" in refreshed or o.close:
            self.parts = [texture(p, views) for p in self.parts]
            write("texture", [float(p.color) for p in self.parts])
        if o.close:
            write("detailAt", o.ms)
            # Retain the measured high-frequency colour samples for close inspection.
            focus = replace(s.body, center=skeleton(s)[0]) if human else s.body
            write("detail", detail(focus, views))
        if o.event and props.get("event") != o.event:
            write("event", o.event)
            physics = dict(props.get("physics", {}))
            if o.mass_kg is not None:
                physics["massKg"] = o.mass_kg
            if o.friction is not None:
                physics["friction"] = o.friction
            write("physics", physics)
        return refreshed


def detail(body: Part, views: list[Frame]) -> list[float]:
    for f in sorted(views, key=lambda v: np.linalg.norm(body.center - v.pose[:3])):
        xy, z = f.project(body.center)
        x, y = xy.round().astype(int)
        h, w = f.image.shape[:2]
        if z > 0 and 2 <= x < w - 2 and 2 <= y < h - 2:
            return f.image[y - 2 : y + 3, x - 2 : x + 3].astype(float).flatten().tolist()
    return []


def texture(p: Part, views: list[Frame]) -> Part:
    colors = [rgb(p.color)]
    for f in views:
        samples = detail(p, [f])
        if samples:
            color = np.median(np.reshape(samples, (-1, 3)), axis=0)
            if np.linalg.norm(color - rgb(p.color)) < 65:
                colors.append(color)
    return replace(p, color=packed(np.mean(colors, axis=0)))
