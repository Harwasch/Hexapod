"""Owner edits on agent model objects: rigid offsets, hiding and the `class`/`movable`
hints, never rewritten bytes.

A pose is [x, y, z, qx, qy, qz, qw] in the place frame. An object's `offset` maps its
built geometry to where it is shown: p' = R p + t. An edit's pose is a delta applied
after the current offset, so edits compose: offset' = delta ∘ offset.
"""

import math
from collections.abc import Sequence
from typing import Literal

from app.schemas import modeling as m
from app.services.errors import ConflictError

Quat = tuple[float, float, float, float]


def _normal(q: Sequence[float]) -> Quat:
    n = math.sqrt(sum(c * c for c in q))
    x, y, z, w = (c / n for c in q)
    # One sign per rotation, so an edit and its stored result compare equal.
    return (-x, -y, -z, -w) if w < 0 else (x, y, z, w)


def _multiply(a: Quat, b: Quat) -> Quat:
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
        aw * bw - ax * bx - ay * by - az * bz,
    )


def rotate(q: Quat, v: Sequence[float]) -> tuple[float, float, float]:
    x, y, z, _ = _multiply(_multiply(q, (v[0], v[1], v[2], 0.0)), (-q[0], -q[1], -q[2], q[3]))
    return (x, y, z)


def compose(delta: Sequence[float], offset: Sequence[float] | None) -> list[float]:
    """delta ∘ offset: apply `offset` first, then `delta`."""
    dq = _normal(delta[3:])
    if offset is None:
        return [*delta[:3], *dq]
    oq = _normal(offset[3:])
    t = rotate(dq, offset[:3])
    return [t[0] + delta[0], t[1] + delta[1], t[2] + delta[2], *_normal(_multiply(dq, oq))]


def apply(edits: m.ModelEdits, objects: list[m.ObjectModel], version: int) -> list[m.ObjectModel]:
    """The objects with `edits` applied, marked as edited in `version`."""
    wanted = [e.id for e in edits.edits]
    if len(set(wanted)) != len(wanted):
        raise ConflictError("Edit each object once", code="duplicate_edit")
    by_key = {o.key: o for o in objects}
    missing = sorted(set(wanted) - by_key.keys())
    if missing:
        raise ConflictError("Unknown objects: " + ", ".join(missing), code="unknown_object")
    for edit in edits.edits:
        obj = by_key[edit.id]
        offset = compose(edit.pose, obj.offset) if edit.pose is not None else obj.offset
        hidden = obj.hidden if edit.hidden is None else edit.hidden
        hints: dict[str, object] = {}
        pinned: list[Literal["class", "movable"]] = list(obj.pinned)
        if edit.movable is not None and edit.movable != obj.movable:
            hints["movable"] = edit.movable
        if edit.class_name is not None and edit.class_name != obj.class_name:
            hints["class_name"] = edit.class_name
        if "movable" in hints and "movable" not in pinned:
            pinned.append("movable")
        if "class_name" in hints and "class" not in pinned:
            pinned.append("class")
        if offset == obj.offset and hidden == obj.hidden and not hints:
            continue  # Nothing to mark as edited; all no-ops make an empty diff (409).
        by_key[edit.id] = obj.model_copy(
            update={
                "offset": offset,
                "hidden": hidden,
                "edited": version,
                "pinned": pinned,
                **hints,
            }
        )
    return [by_key[o.key] for o in objects]


def carry(previous: list[m.ObjectModel], proposed: list[m.ObjectModel]) -> list[m.ObjectModel]:
    """A proposal keeps the owner's edits by object key, and cannot make its own.

    Keys are the objects' identities across versions: the Simulator edits by key, and
    the next run's baseline is the latest version with its edits. Hints the owner set
    (`class`, `movable`) override the proposal's. A proposal that drops
    an object and adds the same geometry under a new key would silently shed those
    edits, so it is refused.
    """
    old = {o.key: o for o in previous}
    keys = {o.key for o in proposed}
    dropped = {
        (o.stage, o.name, tuple(p.model_dump_json() for p in o.parts)): o.key
        for o in previous
        if o.key not in keys
    }
    result = []
    for obj in proposed:
        before = old.get(obj.key)
        if before is None:
            same = dropped.get((obj.stage, obj.name, tuple(p.model_dump_json() for p in obj.parts)))
            if same is not None:
                raise ConflictError(
                    f"Object {same} came back as {obj.key}: keep its id", code="unstable_id"
                )
        pinned = list(before.pinned) if before else []
        owner: dict[str, object] = {}
        if before and "class" in pinned:
            owner["class_name"] = before.class_name
        if before and "movable" in pinned:
            owner["movable"] = before.movable
        result.append(
            obj.model_copy(
                update={
                    "offset": before.offset if before else None,
                    "hidden": before.hidden if before else False,
                    "edited": before.edited if before else None,
                    "pinned": pinned,
                    **owner,
                }
            )
        )
    return result
