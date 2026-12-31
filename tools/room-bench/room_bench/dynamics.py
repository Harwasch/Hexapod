"""Shared +Y GLB to +Z MuJoCo conversion and convex penetration queries."""

import io
import sys
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

import mujoco as mj
import numpy as np
import trimesh
from agent.geometry import Frame
from numpy.typing import NDArray

from .model import GlbEditor, Model, Row, load_glb

# tools/sim is an unpackaged sibling. In the builder only scene.py is mounted.
sys.path.append(str(Path(__file__).resolve().parents[2] / "sim"))
from worldops_sim import scene

F = NDArray[np.float64]
LIMIT = 0.005


def y_up(v: F) -> F:
    return np.stack([v[..., 0], v[..., 2], -v[..., 1]], -1)


@dataclass
class Hit:
    a: str
    b: str
    depth: float
    normal: F  # GLB direction in which to separate b from a


def pairs(hits: list[Hit]) -> list[Row]:
    deepest: dict[tuple[str, str], float] = {}
    for h in hits:
        key = (h.a, h.b)
        deepest[key] = max(deepest.get(key, 0.0), h.depth)
    return [{"a": a, "b": b, "mm": d * 1000} for (a, b), d in deepest.items()]


class World:
    def __init__(self, data: bytes, cameras: list[Frame]) -> None:
        if not cameras or any(
            not f.simulated or f.depth is None or not f.depth.any() for f in cameras
        ):
            raise ValueError("expected simulated training depth")
        self.model = load_glb(data, require_metadata=True)
        rows = self.model.rows
        self.names = [r["name"] for r in rows]
        self.movable = [r["name"] for r in rows if r["movable"]]
        self.solids: dict[str, Row] = {}
        for i, row in enumerate(rows):
            name = row["name"]
            self.solids[name] = solid(self.model, row, i)
        xml = scene.to_mjcf({"shell": [], "objects": list(self.solids.values())})
        self.m = mj.MjModel.from_xml_string(xml)
        self.d = mj.MjData(self.m)
        mj.mj_forward(self.m, self.d)
        self.bodies = {self.m.body(f"obj:{i}").id: name for i, name in enumerate(self.names)}

    def hits(self) -> list[Hit]:
        """Signed convex distance and witness points, including fixed pairs."""
        m, d = self.m, self.d
        found = []
        witness = np.empty(6)
        for i, j in combinations(range(m.ngeom), 2):
            a, b = int(m.geom_bodyid[i]), int(m.geom_bodyid[j])
            if (
                a == b
                or np.linalg.norm(d.geom_xpos[i] - d.geom_xpos[j])
                > m.geom_rbound[i] + m.geom_rbound[j]
            ):
                continue
            depth = -mj.mj_geomDistance(m, d, i, j, 1.0, witness)
            # MJCF coordinates are rounded to 0.1 mm. Suppress float noise at the boundary.
            if round(depth, 6) <= LIMIT:
                continue
            delta = y_up(witness[:3] - witness[3:])
            if not np.isclose(np.linalg.norm(delta), depth):
                raise ValueError("ambiguous collision direction")
            found.append(Hit(self.bodies[a], self.bodies[b], depth, delta / depth))
        return found


def solid(model: Model, row: Row, i: int) -> Row:
    name = row["name"]
    mesh = model.meshes[name].copy()
    mesh.merge_vertices(merge_tex=True, merge_norm=True)
    if not np.isfinite(mesh.vertices).all() or not mesh.area > 0:
        raise ValueError(f"invalid geometry for {name}")
    shell = row["class"] == "shell"
    if not shell and not mesh.is_volume:
        raise ValueError(f"expected closed solid for {name}")
    # Keep closed floor and wall solids separate. Open architectural surfaces
    # use the simulator's plane and tile builder. Never hull an entire room.
    obj = scene.SceneObject(
        str(i),
        scene.from_y_up(mesh.vertices),
        mesh.faces,
        movable=row["movable"],
        cls=row["class"],
        material=row["material"],
        shell=shell and not mesh.is_volume,
    )
    report = scene.Report()
    result: Row = scene.build_object(obj, report)
    if not result["parts"] or report.objects[str(i)].get("blocked_under", 0) > scene.UNDER_MAX:
        raise ValueError(f"no usable convex decomposition for {name}")
    result["mass"] = row["massKg"]
    return result


def colliders(data: bytes, world: World) -> bytes:
    """Store the tested solids in parent-local coordinates at the original pose."""
    edit = GlbEditor(data)
    graph = trimesh.load_scene(io.BytesIO(data), file_type="glb", process=False).graph
    nodes = edit.doc["nodes"]
    named = {n.get("name"): n for n in nodes}
    for row in world.model.rows:
        name = row["name"]
        node = named[name]
        extra = node["extras"]
        if not row["movable"] and row["collision"] == "static":
            extra["collision"] = "static"
            continue
        children = node.get("children", [])
        if any(
            nodes[i].get("name") not in row["collision"] or nodes[i].get("children")
            for i in children
        ):
            raise ValueError("cannot replace unrelated children")
        for i in children:
            del named[nodes[i]["name"]]
            nodes[i] = {}
        node["children"] = []
        extra["collision"] = []
        inverse = np.linalg.inv(graph[name][0])
        for j, part in enumerate(world.solids[name]["parts"]):
            key = f"{name}.convex.{j}"
            if key in named:
                raise ValueError(f"collision name in use: {key}")
            points = y_up(np.reshape(part, (-1, 3)))
            hull = trimesh.convex.convex_hull(points)
            hull.apply_transform(inverse)
            primitive = {
                "attributes": {"POSITION": edit.accessor(hull.vertices, "VEC3")},
                "indices": edit.accessor(hull.faces.ravel(), "SCALAR"),
            }
            child = {"name": key, "mesh": edit.append("meshes", {"primitives": [primitive]})}
            named[key] = child
            node["children"].append(edit.append("nodes", child))
            extra["collision"].append(key)
    result = edit.encode()
    load_glb(result, final=True)
    return result
