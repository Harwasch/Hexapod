"""Update tentative tracks at sensor cadence between slower photo checks."""

from collections import defaultdict
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from agent.geometry import Part, fit
from agent.refine import Observation, Track
from agent.shell import Surface
from agent.spot import Spot, foreground
from protocol import Packet

Anchor = tuple[str, int]


@dataclass
class Active:
    version: int
    obj: Spot
    track: Track
    visit: str
    origin: np.ndarray


@dataclass
class Motion:
    shell: list[Surface] = field(default_factory=list)
    targets: dict[Anchor, list[tuple[str, int, int]]] = field(
        default_factory=lambda: defaultdict(list)
    )
    active: dict[str, Active] = field(default_factory=dict)

    def bind(
        self, anchors: dict[int, Anchor], obj: Spot, instance: dict[str, Any], visit: str
    ) -> None:
        key = instance["id"]
        for index, p in enumerate(obj.parts):
            packet, component = p.source
            if packet in anchors:
                self.targets[anchors[packet]].append((key, index, component))
        track = Track(dict(instance["properties"]), [Part.load(p) for p in instance["parts"]])
        self.active[key] = Active(
            instance["version"], replace(obj, parts=obj.parts.copy()), track, visit, obj.body.center
        )

    def observe(self, anchor: Anchor, packet: Packet, now: int) -> None:
        if anchor not in self.targets:
            return
        groups = foreground(packet, self.shell)
        dirty = set()
        for key, index, component in self.targets[anchor]:
            if component >= len(groups):
                continue
            state = self.active[key]
            state.obj.parts[index] = fit(groups[component], packet.color)
            dirty.add(key)
        for key in dirty:
            state = self.active[key]
            obj = state.obj
            body = fit(
                np.concatenate([p.vertices for p in obj.parts]),
                max(obj.parts, key=lambda p: p.size.prod()).color,
            )
            obj.body = body
            props = state.track.properties
            move = props.get("move", "")
            # Accumulate small steps from the last displacement, not the last
            # packet. One continuous walk should start just one clothing fit.
            if np.linalg.norm(body.center - state.origin) > 0.05:
                if "motionAt" not in props or now - props["motionAt"] > 700:
                    move = str(now)
                props["motionAt"] = now
                state.origin = body.center
            state.track.update(obj, Observation(now, state.visit, move), [])

    def proposal(self, key: str, version: int) -> Track | None:
        state = self.active.get(key)
        if not state or state.version != version:
            return None
        return Track(dict(state.track.properties), state.track.parts.copy())


def physics(events: list[dict[str, Any]], key: str, obs: Observation) -> Observation:
    """Consume only measurements explicitly attributed to this instance."""
    for event in reversed(events):
        if event["kind"] != "physics" or "agent:" + key not in event["elementRefs"]:
            continue
        value = event["payload"]
        mass, friction = value.get("massKg"), value.get("friction")
        if mass is not None and (not isinstance(mass, (float, int)) or mass <= 0):
            continue
        if friction is not None and (not isinstance(friction, (float, int)) or friction < 0):
            continue
        if mass is not None or friction is not None:
            return replace(obs, event=event["id"], mass_kg=mass, friction=friction)
    return obs
