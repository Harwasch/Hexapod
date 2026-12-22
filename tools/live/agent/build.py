"""One scan pass. Provisional geometry has no effect on the object library."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import numpy as np

from agent.check import Verdict, check
from agent.geometry import Frame, Part
from agent.motion import Anchor, Motion, physics
from agent.refine import Observation, Track, learn, proxy
from agent.shell import extract
from agent.spot import Library, Match, Spot, spot
from agent.vision import Vision
from protocol import Packet
from supervisor.jobs import scene_job

Data = dict[str, Any]
Write = Callable[[str, Data], Awaitable[None]]


def element(key: str, name: str, stage: str, p: Part, provenance: str, refs: list[str]) -> Data:
    return {
        "id": "agent:" + key,
        "class": name,
        "layer": "agent/" + stage,
        "pose": p.pose,
        "bounds": p.bounds,
        "provenance": provenance,
        "evidenceRefs": refs,
    }


@dataclass
class Candidate:
    obj: Spot
    match: Match
    key: str
    prior: Data
    initial: Part

    def refine(
        self, train: list[Frame], held: list[Frame], obs: Observation, pending: Track | None = None
    ) -> tuple[Data, Verdict]:
        previous = self.match.prior
        old = [Part.load(p) for p in previous["parts"]] if previous else [self.initial]
        track = pending or (Track(dict(previous["properties"]), old) if previous else Track())
        track.update(self.obj, obs, train)
        verdict = check(old, track.parts, held)
        payload = {
            **self.obj.body.data(),
            "id": self.key,
            "version": previous["version"] + 1 if previous else 1,
            "className": self.obj.name,
            "classVersion": self.prior["version"],
            "stage": self.obj.stage,
            "appearance": self.obj.appearance,
            "match": self.match.status,
            "confidence": self.match.score,
            "before": verdict.before,
            "score": verdict.after,
            "evidence": verdict.evidence,
            "parts": [p.data() for p in track.parts],
            "properties": track.properties,
            "simulated": any(f.simulated for f in train + held),
            "bounds": self.obj.body.bounds,
        }
        return payload, verdict


def shell_key(name: str, part: Part, previous: list[Data], used: set[str], index: int) -> str:
    # A partial sweep can enumerate the same panels in a different order.
    # Missing support in this visit cannot justify removing an earlier wall.
    old = {e["id"] for e in previous}
    low, high = np.asarray(part.bounds).reshape(2, 3)
    candidates = []
    for e in previous:
        if e["class"] != name or e["id"] in used:
            continue
        a, b = np.array(e["bounds"]).reshape(2, 3)
        overlap = np.minimum(high, b) - np.maximum(low, a)
        if np.all(overlap > 0):
            candidates.append((float(np.prod(overlap)), e["id"]))
    if candidates:
        return str(max(candidates)[1])
    while f"agent:shell:{index}" in old | used:
        index += 1
    return f"agent:shell:{index}"


@scene_job
async def build(
    mesh: list[Packet],
    train: list[Frame],
    held: list[Frame],
    library: Library,
    model: Vision,
    write: Write,
    observation: Observation,
    *,
    outdoors: bool = False,
    previous_shell: list[Data] | None = None,
    anchors: dict[int, Anchor] | None = None,
    pending: Motion | None = None,
    tracking: Motion | None = None,
    events: list[Data] | None = None,
) -> list[Verdict]:
    if not train or not held or {v.ref for v in train} & {v.ref for v in held}:
        raise ValueError("Independent fit and check frames required")
    shell = await asyncio.to_thread(extract, mesh, train, outdoors)
    if not shell:
        return []
    if tracking:
        tracking.shell = shell
    refs = [v.ref for v in train[:6]]
    current: set[str] = set()
    for i, surface in enumerate(shell):
        e = element(
            shell_key(surface.name, surface.part, previous_shell or [], current, i).removeprefix(
                "agent:"
            ),
            surface.name,
            "shell",
            surface.part,
            "inferred" if surface.name == "opening" else "observed",
            refs,
        )
        e["parts"] = [surface.part.data()]
        await write("/versions", {"op": "upsert", "element": e})
        current.add(e["id"])
    hints = await model.spot(train, list(library.instances.values()))
    objects = await asyncio.to_thread(spot, mesh, shell, train, hints)
    verdicts = []
    used: set[str] = set()
    for stage in ("big", "small", "movers"):
        batch = []
        priors = library.classes.copy()
        for obj in objects:
            if obj.stage != stage:
                continue
            match = library.match(obj, used)
            if match.status == "unsure":
                continue
            key = match.prior["id"] if match.prior else str(uuid4())
            used.add(key)
            prior = priors.setdefault(obj.name, learn(obj))
            candidate = Candidate(obj, match, key, prior, proxy(obj, prior))
            batch.append(candidate)
            if not match.prior:
                # Preserve an existing accepted object during re-evaluation.
                e = element(key, obj.name, stage, candidate.initial, "predicted", refs)
                await write("/versions", {"op": "upsert", "element": e})
        for candidate in batch:
            obj = candidate.obj
            previous = candidate.match.prior
            changed = candidate.match.status == "changed"
            close = any(np.linalg.norm(f.pose[:3] - obj.body.center) < 1.5 for f in train)
            obs = Observation(
                observation.ms,
                observation.visit,
                str(observation.ms)
                if changed
                else (previous or {}).get("properties", {}).get("move", ""),
                changed or observation.changed,
                observation.close or close,
                observation.event,
                observation.mass_kg,
                observation.friction,
            )
            update = (
                pending.proposal(candidate.key, previous["version"])
                if pending and previous
                else None
            )
            if update and "move" in update.properties:
                obs.move = update.properties["move"]
            obs = physics(events or [], candidate.key, obs)
            payload, verdict = await asyncio.to_thread(candidate.refine, train, held, obs, update)
            verdicts.append(verdict)
            if not verdict.accepted:
                if previous and tracking:
                    tracking.bind(anchors or {}, obj, previous, obs.visit)
                if not previous:
                    await write("/versions", {"op": "remove", "id": "agent:" + candidate.key})
                continue
            if obj.name not in library.classes:
                await write("/library/classes", candidate.prior)
                library.classes[obj.name] = candidate.prior
            elif payload["match"] == "new class":
                payload["match"] = "new instance"
            await write("/library/instances", payload)
            library.instances[candidate.key] = payload
            if tracking:
                tracking.bind(anchors or {}, obj, payload, obs.visit)
    return verdicts
