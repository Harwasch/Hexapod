"""The live builder's proposal validation, without the splat and perception tools."""

import base64
import re
from collections.abc import Callable
from typing import Any

import numpy as np

from agent.geometry import Part, packed
from agent.rendering import asset

Row = dict[str, Any]

#: Optional object hints for the live-camera and robot threads (the API's ObjectModel).
MATERIALS = {"wood", "metal", "fabric", "soil", "stone", "glass", "plastic", "other"}
HINGES = {"left", "right", "top"}


def hints(obj: Row) -> Row:
    """The object's `class`, `movable`, `material` and `hinge`, checked; absent is unknown."""
    kind, movable = obj.get("class"), obj.get("movable")
    material, hinge = obj.get("material"), obj.get("hinge")
    if (
        (kind is not None and (not isinstance(kind, str) or not 0 < len(kind.strip()) <= 160))
        or (movable is not None and type(movable) is not bool)
        or (material is not None and material not in MATERIALS)
        or (hinge is not None and hinge not in HINGES)
    ):
        raise ValueError("invalid object hints")
    out = {"class": kind, "movable": movable, "material": material, "hinge": hinge}
    return {k: v for k, v in out.items() if v is not None}


def validate(objects: list[Row], read: Callable[[str], bytes] | None = None) -> list[Row]:
    if not 1 <= len(objects) <= 64 or len({o["key"] for o in objects}) != len(objects):
        raise ValueError("expected 1-64 unique objects")
    result = []
    total = 0
    for obj in objects:
        encoded = obj.get("meshBase64")
        kind = obj.get("meshFormat", "triangles-v1")
        if "mesh" in obj:
            if not read or encoded is not None:
                raise ValueError("Expected one sandbox asset")
            encoded = base64.b64encode(read(obj["mesh"])).decode()
        if encoded is None and kind != "triangles-v1":
            raise ValueError("Missing photo asset")
        if encoded is not None:
            total += len(encoded)
            if total > 4_194_304 or len(encoded) > 1_400_000:
                raise ValueError("Oversized model")
            surface = asset(dict(obj, meshBase64=encoded))
            points = surface.vertices[np.unique(surface.faces)]
            xyz = points[:, :3]
            if surface.texture is None:
                colors = points[:, 3:] * 255
            else:
                h, w = surface.texture.shape[:2]
                x, y = (points[:, 3:5] * [w, h]).astype(int).T
                colors = surface.texture[y, x]
            proxy = Part(
                (xyz.min(0) + xyz.max(0)) / 2,
                np.maximum(np.ptp(xyz, axis=0), 0.001),
                np.eye(3),
                packed(colors.mean(0)),
            )
            obj = {**obj, "parts": [proxy.data()]}
        if (
            not re.fullmatch("[a-zA-Z0-9_-]{1,64}", obj["key"])
            or obj["stage"] not in {"shell", "big", "small", "movers"}
            or not isinstance(obj["name"], str)
            or not 0 < len(obj["name"].strip()) <= 160
            or not 1 <= len(obj["parts"]) <= 100
        ):
            raise ValueError("invalid object")
        parts = []
        for item in obj["parts"]:
            pose, size, color = item["pose"], item["size"], item["color"]
            if (
                np.shape(pose) != (7,)
                or np.shape(size) != (3,)
                or not np.isfinite(pose + size).all()
                or min(size) <= 0
                or not 0 <= color <= 0xFFFFFF
                or type(color) is not int
            ):
                raise ValueError("invalid part")
            parts.append(Part.load(item))
        vertices = np.vstack([p.vertices for p in parts])
        result.append(
            {
                "meshBase64": encoded,
                "meshFormat": kind,
                "key": obj["key"],
                "stage": obj["stage"],
                "name": obj["name"],
                "parts": [p.data() for p in parts],
                "bounds": [*vertices.min(0).tolist(), *vertices.max(0).tolist()],
                **hints(obj),
            }
        )
    return result
