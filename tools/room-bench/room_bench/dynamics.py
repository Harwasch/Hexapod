"""Shared +Y GLB to +Z MuJoCo conversion and convex penetration queries."""

import io
from dataclasses import dataclass
from itertools import combinations

import mujoco as mj
import numpy as np
import trimesh
from agent.geometry import Frame
from numpy.typing import NDArray

from . import scene
from .inputs import require_depth
from .model import GlbEditor, Model, Row, load_glb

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


def add_shell(
    spec: mj.MjSpec,
    mesh: trimesh.Trimesh,
    radius: float,
    solref: tuple[float, ...],
    friction: tuple[float, ...],
) -> None:
    # A regular mesh geom collides as its convex hull, filling the room.
    # A 2D rigid flex bound entirely to world collides on its triangles.
    spec.add_flex(
        name="walls",
        dim=2,
        radius=radius,
        priority=1,
        solref=solref,
        vertbody=["world"],
        vert=scene.from_y_up(mesh.vertices).ravel(),
        elem=mesh.faces.astype(np.int32).ravel(),
        selfcollide=mj.mjtFlexSelf.mjFLEXSELF_NONE,
        friction=friction,
    )
    # MuJoCo 4.2 needs 64 bytes per triangle just for the BVH update.
    # Reserve scratch for that plus solver work and contact storage.
    spec.memory = (32 << 20) + 128 * len(mesh.faces)


class World:
    def __init__(self, data: bytes, cameras: list[Frame], *, probe: bool = False) -> None:
        for frame in cameras:
            require_depth(frame)
        if not cameras or any(not f.depth.any() for f in cameras):
            raise ValueError("expected valid training depth")
        self.model = load_glb(data, require_metadata=True)
        rows = self.model.rows
        self.shell = next(r["name"] for r in rows if r["class"] == "shell")
        self.movable = [r["name"] for r in rows if r["movable"]]
        self.solids: dict[str, Row] = {}
        for row in rows:
            name = row["name"]
            if name == self.shell:
                continue
            self.solids[name] = solid(self.model, row, len(self.solids))
        self.fixed_contacts: list[Hit] = []
        if not probe and len(self.solids) > len(self.movable):
            # Static pairs are filtered out of the dynamic contact list.
            # Their separation is constant throughout the gravity trial.
            self._compile(probe=True)
            self.fixed_contacts = [
                hit
                for hit in self._shell_hits()
                if hit.a not in self.movable and hit.b not in self.movable
            ]
            del self.d, self.m
        self._compile(probe=probe)

    def _compile(self, *, probe: bool) -> None:
        objects = list(self.solids.values())
        if probe:
            # Give every non-shell object a free joint for the instantaneous
            # query only. No time step is taken on this model.
            objects = [
                {**part, "movable": True, "mass": max(part["mass"], 1.0)} for part in objects
            ]
        xml = scene.to_mjcf({"shell": [], "objects": objects})
        spec = mj.MjSpec.from_string(xml)
        mesh = self.model.meshes[self.shell]
        if not np.isfinite(mesh.vertices).all() or not len(mesh.faces):
            raise ValueError("invalid shell mesh")
        add_shell(spec, mesh, 1e-7, (0.006, 1.0), (0.8, 0.005, 0.0001))
        self.m = spec.compile()
        self.d = mj.MjData(self.m)
        mj.mj_forward(self.m, self.d)
        self.bodies = {self.m.body(f"obj:{i}").id: name for i, name in enumerate(self.solids)}

    def owner(self, geom: int) -> str:
        return self.shell if geom < 0 else self.bodies[int(self.m.geom_bodyid[geom])]

    def _shell_hits(self) -> list[Hit]:
        found = []
        for c in self.d.contact:
            if min(c.geom1, c.geom2) < 0 and round(-c.dist, 6) > LIMIT:
                found.append(
                    Hit(self.owner(c.geom1), self.owner(c.geom2), float(-c.dist), y_up(c.frame[:3]))
                )
        return found

    def hits(self) -> list[Hit]:
        """Signed convex distance and witness points, including fixed pairs."""
        m, d = self.m, self.d
        found = self.fixed_contacts + self._shell_hits()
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
    if not mesh.is_volume:
        raise ValueError(f"expected closed solid for {name}")
    obj = scene.SceneObject(
        str(i),
        scene.from_y_up(mesh.vertices),
        mesh.faces,
        movable=row["movable"],
        cls=row["class"],
        material=row["material"],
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
        if name == world.shell:
            extra["collision"] = "static"
            continue
        extra["collision"] = []
        inverse = np.linalg.inv(graph[name][0])
        for j, part in enumerate(world.solids[name]["parts"]):
            key = f"{name}.convex.{j}"
            if key in named:
                raise ValueError(f"collision name in use: {key}")
            points = y_up(np.reshape(part, (-1, 3)))
            hull = trimesh.convex.convex_hull(points)
            hull.apply_transform(inverse)
            named[key] = add_child(edit, node, key, hull)
    result = edit.encode()
    load_glb(result, final=True)
    return result


def add_child(edit: GlbEditor, node: Row, key: str, hull: trimesh.Trimesh) -> Row:
    primitive = {
        "attributes": {"POSITION": edit.accessor(hull.vertices, "VEC3")},
        "indices": edit.accessor(hull.faces.ravel(), "SCALAR"),
    }
    child = {"name": key, "mesh": edit.append("meshes", {"primitives": [primitive]})}
    node["children"].append(edit.append("nodes", child))
    node["extras"]["collision"].append(key)
    return child
