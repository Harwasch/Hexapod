"""Self-contained metre, +Y-up GLBs. Only visible triangles enter the camera pass."""

import io
import json
import math
import os
import struct
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any

import numpy as np
import trimesh
from agent.rendering import Geometry
from numpy.typing import NDArray

Row = dict[str, Any]


class RoomError(ValueError):
    """A finding about the submitted model, safe to return to its author."""


def header(data: bytes) -> Row:
    if len(data) < 20:
        raise RoomError("truncated GLB")
    tag, v, size, length, kind = struct.unpack_from("<4sIII4s", data)
    if (tag, v, size, kind) != (b"glTF", 2, len(data), b"JSON") or length > size - 20:
        raise RoomError("expected GLB 2")
    doc = json.loads(data[20 : 20 + length])
    if not isinstance(doc, dict) or not doc.get("nodes"):
        raise RoomError("empty GLB")
    for resource in doc.get("buffers", []) + doc.get("images", []):
        if "uri" in resource and not resource["uri"].startswith("data:"):
            raise RoomError("external GLB resource")
    # Reject cycles and shared children before traversing an untrusted graph.
    nodes = doc["nodes"]
    parents: dict[int, int] = {}
    for i, node in enumerate(nodes):
        for child in node.get("children", []):
            if type(child) is not int or not 0 <= child < len(nodes) or child in parents:
                raise RoomError("invalid GLB child")
            parents[child] = i
    remaining = [i for i in range(len(nodes)) if i not in parents]
    visited = 0
    while remaining:
        visited += 1
        remaining.extend(nodes[remaining.pop()].get("children", []))
    if visited != len(nodes):
        raise RoomError("cyclic GLB graph")
    return doc


def surface(mesh: trimesh.Trimesh) -> Geometry:
    visual: Any = mesh.visual
    texture = None
    if visual.kind == "texture":
        material = visual.material
        image = getattr(material, "baseColorTexture", None)
        if image is None:
            image = getattr(material, "image", None)
        color = np.asarray(material.main_color)[:3] / 255
        if image is not None and visual.uv is not None:
            rgb = image.convert("RGB")
            if getattr(material, "baseColorFactor", None) is not None:
                # Avoid two full float64 copies of a multi-megapixel texture.
                lut = np.rint(color[:, None] * np.arange(256)).astype("uint8")
                rgb = rgb.point(lut.ravel().tolist())
            texture = np.asarray(rgb)
            u, v = visual.uv.T
            attrs = np.column_stack((u, 1 - v, np.zeros_like(u)))
        else:
            attrs = np.broadcast_to(color, mesh.vertices.shape)
    else:
        attrs = visual.vertex_colors[:, :3] / 255
    vertices = np.column_stack((mesh.vertices, attrs))
    if not len(mesh.faces) or not np.isfinite(vertices).all() or not mesh.area > 0:
        raise RoomError("empty or nonfinite geometry")
    return Geometry(vertices, mesh.faces, texture)


def objects(doc: Row, meshes: dict[str, trimesh.Trimesh], *, draft: bool = False) -> list[Row]:
    nodes = doc["nodes"]
    names = [n.get("name") for n in nodes if "mesh" in n]
    if (
        not all(isinstance(n, str) and n.strip() for n in names)
        or len(names) != len(set(names))
        or set(names) != meshes.keys()
    ):
        raise RoomError("expected one mesh per unique named node")
    colliders: set[str] = set()
    rows = []
    for node in nodes:
        if "mesh" not in node:
            continue
        extra = node.get("extras", {})
        pending = draft and "movable" in extra and "collision" not in extra
        if pending:
            extra = {**extra, "collision": [] if extra["movable"] else "static"}
        elif "collision" not in extra:
            continue
        name = node["name"]
        mass, movable = extra.get("massKg"), extra.get("movable")
        if (
            type(movable) is not bool
            or type(mass) not in (int, float)
            or not math.isfinite(mass)
            or mass < 0
            or (movable and not mass)
            or extra.get("massSource") not in ("estimated", "measured")
            or not all(
                isinstance(extra.get(k), str) and extra[k].strip() for k in ("class", "material")
            )
        ):
            raise RoomError(f"invalid object metadata for {name}")
        collision = extra["collision"]
        if collision == "static":
            if movable:
                raise RoomError("movable object needs convex collision children")
        else:
            children = {nodes[i].get("name") for i in node.get("children", [])}
            if not isinstance(collision, list) or (not collision and not pending):
                raise RoomError("missing collision children")
            for key in collision:
                if (
                    key not in children
                    or key not in meshes
                    or key in colliders
                    or not meshes[key].is_convex
                ):
                    raise RoomError("expected unique convex collision child")
                colliders.add(key)
        rows.append(
            {
                "name": name,
                **{
                    k: extra[k]
                    for k in ("class", "material", "massSource", "massKg", "movable", "collision")
                },
            }
        )
    shell = [r for r in rows if r["class"] == "shell"]
    if len(shell) != 1 or shell[0]["movable"]:
        raise RoomError("expected one static shell")
    if {r["name"] for r in rows} != meshes.keys() - colliders:
        raise RoomError("missing object extras or collider also marked as object")
    return rows


@dataclass
class Model:
    meshes: dict[str, trimesh.Trimesh]
    rows: list[Row]

    def encode(self, *, draft: bool = False) -> bytes:
        """Build named GLB nodes from world-space meshes and per-object metadata."""
        scene = trimesh.Scene()
        used: set[str] = set()

        def add(name: str, parent: str | None, extras: Row | None) -> None:
            if name in used or name not in self.meshes:
                raise ValueError("duplicate or missing object mesh")
            used.add(name)
            scene.add_geometry(
                self.meshes[name], node_name=name, parent_node_name=parent, metadata=extras
            )

        for row in self.rows:
            extra = {"massSource": "estimated", **row}
            name = extra.pop("name")
            add(name, None, extra)
            if isinstance(extra.get("collision"), list):
                for child in extra["collision"]:
                    add(child, name, None)
        if used != self.meshes.keys():
            raise ValueError("unassigned mesh")
        data = bytes(scene.export(file_type="glb"))  # type: ignore[no-untyped-call]
        objects(header(data), self.meshes, draft=draft)
        return data

    def geometry(self) -> list[Geometry]:
        surfaces = []
        for row in self.rows:
            mesh = self.meshes[row["name"]]
            visual: Any = mesh.visual
            labels = getattr(visual, "face_materials", None)
            if labels is None:
                surfaces.append(surface(mesh))
                continue
            # Keep the object intact for collision, render each GLB primitive
            # with its own material and just the vertices it references.
            for i, material in enumerate(visual.material.materials):
                ids, faces = np.unique(mesh.faces[np.asarray(labels) == i], return_inverse=True)
                uv = None if visual.uv is None else visual.uv[ids]
                part = trimesh.Trimesh(
                    mesh.vertices[ids],
                    faces.reshape(-1, 3),
                    process=False,
                    visual=trimesh.visual.TextureVisuals(uv=uv, material=material),  # type: ignore[no-untyped-call]
                )
                surfaces.append(surface(part))
        return surfaces


def load_glb(
    data: bytes, *, final: bool = False, require_metadata: bool = False, solid: bool = False
) -> Model:
    doc = header(data)
    named = (
        final or require_metadata or any("collision" in n.get("extras", {}) for n in doc["nodes"])
    )
    scene = trimesh.load_scene(
        io.BytesIO(data), file_type="glb", process=False, merge_primitives=solid
    )
    meshes = {}
    for mesh in scene.dump():
        if not isinstance(mesh, trimesh.Trimesh):
            raise TypeError("expected triangle mesh")
        meshes[mesh.metadata["node"]] = mesh
    if not meshes:
        raise RoomError("empty GLB")
    if require_metadata and not any("movable" in n.get("extras", {}) for n in doc["nodes"]):
        raise RoomError("expected object metadata and static shell")
    if named:
        rows = objects(doc, meshes, draft=not final)
    else:
        rows = [{"name": key} for key in meshes]
    return Model(meshes, rows)


def atomic(path: Path, data: bytes, *, link: Path | None = None) -> None:
    """Publish a complete file in a private directory with a single writer."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.unlink(missing_ok=True)
    if link is None:
        with tmp.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    else:
        tmp.hardlink_to(link)
    tmp.replace(path)
    # rename may leave the temporary name if both already linked the same file.
    tmp.unlink(missing_ok=True)
    directory = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def write_room(
    folder: Path,
    data: bytes,
    *,
    seconds: float,
    log: list[Row],
    versions: list[Row],
    run: Row | None = None,
    checkpoint: Path | None = None,
    solid: bool = False,
) -> None:
    """Validate the very bytes being published, keeping UVs and transforms intact."""
    model = load_glb(data, final=True, solid=solid)
    model.geometry()
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("invalid elapsed time")
    report = json.dumps(
        {
            "objects": model.rows,
            **({"run": run} if run is not None else {}),
            "seconds": seconds,
            "tools": log,
            "versions": versions,
            "packages": {
                key: version(key)
                for key in ("worldops", "trimesh", "lpips", "torch", "coacd", "mujoco")
            },
        },
        indent=2,
        allow_nan=False,
    )
    folder.mkdir(mode=0o700, exist_ok=run is not None)
    atomic(folder / "room.glb", data, link=checkpoint)
    atomic(folder / "room.json", (report + "\n").encode())


def move_node(
    data: bytes, name: str, transform: np.ndarray[tuple[int, int], np.dtype[np.float64]]
) -> bytes:
    """Apply a world-space change to one GLB node, carrying its collision children.

    Only the JSON chunk changes. Preserve the original binary buffers, materials,
    texture seams, extras and transforms of all other objects.
    """
    doc = header(data)
    nodes = doc["nodes"]
    matches = [node for node in nodes if node.get("name") == name]
    if len(matches) != 1 or "mesh" not in matches[0]:
        raise ValueError("expected one named mesh node")
    node = matches[0]
    children = node.get("extras", {}).get("collision", [])
    if not isinstance(children, list):
        children = []
    if any(
        nodes[i].get("name") not in children or nodes[i].get("children")
        for i in node.get("children", [])
    ):
        raise ValueError("cannot move unrelated children")
    scene = trimesh.load_scene(io.BytesIO(data), file_type="glb", process=False)
    graph = scene.graph
    parent = graph.transforms.parents[name]
    world = graph[name][0]
    local = np.linalg.solve(graph[parent][0], transform @ world)
    for key in ("translation", "rotation", "scale"):
        node.pop(key, None)
    node["matrix"] = local.T.ravel().tolist()
    return _with_header(doc, data[20 + struct.unpack_from("<I", data, 12)[0] :])


def binary_chunk(data: bytes) -> bytes:
    start = 20 + struct.unpack_from("<I", data, 12)[0]
    if start + 8 > len(data):
        raise ValueError("missing GLB binary buffer")
    length, kind = struct.unpack_from("<I4s", data, start)
    if kind != b"BIN\0" or start + 8 + length != len(data):
        raise ValueError("expected one embedded GLB buffer")
    return data[start + 8 :]


def pack_glb(doc: Row, binary: bytes) -> bytes:
    binary += b"\0" * (-len(binary) % 4)
    return _with_header(doc, struct.pack("<I4s", len(binary), b"BIN\0") + binary)


def _with_header(doc: Row, rest: bytes) -> bytes:
    encoded = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode()
    encoded += b" " * (-len(encoded) % 4)
    return (
        struct.pack("<4sIII4s", b"glTF", 2, 20 + len(encoded) + len(rest), len(encoded), b"JSON")
        + encoded
        + rest
    )


class GlbEditor:
    """Append primitives or images without re-encoding existing scene data."""

    def __init__(self, data: bytes) -> None:
        self.doc = header(data)
        self.binary = bytearray(binary_chunk(data))

    def encode(self) -> bytes:
        self.doc["buffers"][0]["byteLength"] = len(self.binary)
        return pack_glb(self.doc, bytes(self.binary))

    def append(self, key: str, value: Row) -> int:
        rows = self.doc.setdefault(key, [])
        rows.append(value)
        return len(rows) - 1

    def view(self, payload: bytes) -> int:
        self.binary.extend(b"\0" * (-len(self.binary) % 4))
        offset = len(self.binary)
        self.binary.extend(payload)
        return self.append(
            "bufferViews", {"buffer": 0, "byteOffset": offset, "byteLength": len(payload)}
        )

    def accessor(self, values: NDArray[np.generic], kind: str) -> int:
        index = kind == "SCALAR"
        array = values.astype("<u4" if index else "<f4")
        row: Row = {
            "bufferView": self.view(array.tobytes()),
            "componentType": 5125 if index else 5126,
            "count": len(values),
            "type": kind,
        }
        if kind == "VEC3":
            row.update(min=array.min(0).tolist(), max=array.max(0).tolist())
        return self.append("accessors", row)
