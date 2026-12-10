"""Small helpers to build shader and geometry node trees from Python without the noise."""

from __future__ import annotations

from pathlib import Path

import bpy


class Tree:
    """Wrap a node tree: `n(type, inputs..., **props)` adds a node, `link(a, b)` connects sockets."""

    def __init__(self, tree: bpy.types.NodeTree):
        self.tree = tree
        self.nodes = tree.nodes
        self.links = tree.links
        self._x = 0

    def n(self, kind: str, inputs: dict | None = None, **props):
        node = self.nodes.new(kind)
        node.location = (self._x, 0)
        self._x += 200
        for k, v in props.items():
            setattr(node, k, v)
        for k, v in (inputs or {}).items():
            sock = node.inputs[k]
            if isinstance(v, bpy.types.NodeSocket):
                self.links.new(v, sock)
            else:
                sock.default_value = v
        return node

    def link(self, a, b):
        self.links.new(a, b)

    def math(self, op: str, a, b=None, c=None, clamp: bool = False):
        node = self.n("ShaderNodeMath", operation=op, use_clamp=clamp)
        for i, v in enumerate((a, b, c)):
            if v is None:
                continue
            if isinstance(v, bpy.types.NodeSocket):
                self.links.new(v, node.inputs[i])
            else:
                node.inputs[i].default_value = v
        return node.outputs[0]

    def fmath(self, op: str, a, b=None, c=None):
        """FunctionNodeMath is not a node: geometry trees share ShaderNodeMath."""
        return self.math(op, a, b, c)

    def vmath(self, op: str, a, b=None, c=None, out: int = 0):
        node = self.n("ShaderNodeVectorMath", operation=op)
        for i, v in enumerate((a, b, c)):
            if v is None:
                continue
            if isinstance(v, bpy.types.NodeSocket):
                self.links.new(v, node.inputs[i])
            else:
                node.inputs[i].default_value = v
        return node.outputs[out]

    def mix(self, fac, a, b, data_type: str = "RGBA", blend: str = "MIX"):
        node = self.n("ShaderNodeMix", data_type=data_type, blend_type=blend)
        idx = {"FLOAT": (2, 3), "VECTOR": (4, 5), "RGBA": (6, 7)}[data_type]
        out = {"FLOAT": 0, "VECTOR": 1, "RGBA": 2}[data_type]
        for sock, v in (
            (node.inputs[0], fac),
            (node.inputs[idx[0]], a),
            (node.inputs[idx[1]], b),
        ):
            if isinstance(v, bpy.types.NodeSocket):
                self.links.new(v, sock)
            else:
                sock.default_value = v
        return node.outputs[out]

    def map_range(
        self, v, a, b, c=0.0, d=1.0, interp: str = "LINEAR", clamp: bool = True
    ):
        node = self.n("ShaderNodeMapRange", interpolation_type=interp, clamp=clamp)
        for i, x in enumerate((v, a, b, c, d)):
            if isinstance(x, bpy.types.NodeSocket):
                self.links.new(x, node.inputs[i])
            else:
                node.inputs[i].default_value = x
        return node.outputs[0]


def new_material(name: str) -> tuple[bpy.types.Material, Tree]:
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.use_nodes = True
    mat.node_tree.nodes.clear()
    return mat, Tree(mat.node_tree)


def image(path: Path, non_color: bool = False) -> bpy.types.Image:
    img = bpy.data.images.load(str(path), check_existing=True)
    if non_color:
        img.colorspace_settings.name = "Non-Color"
    return img


def geo_group(name: str) -> tuple[bpy.types.NodeTree, Tree]:
    ng = bpy.data.node_groups.new(name, "GeometryNodeTree")
    ng.interface.new_socket(
        "Geometry", in_out="INPUT", socket_type="NodeSocketGeometry"
    )
    ng.interface.new_socket(
        "Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry"
    )
    return ng, Tree(ng)


def group_input(
    ng: bpy.types.NodeTree, name: str, socket_type: str, default=None, lo=None, hi=None
):
    s = ng.interface.new_socket(name, in_out="INPUT", socket_type=socket_type)
    if default is not None:
        s.default_value = default
    if lo is not None:
        s.min_value = lo
    if hi is not None:
        s.max_value = hi
    return s


def mesh_object(name: str, verts, faces, collection=None) -> bpy.types.Object:
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.validate(clean_customdata=False)
    me.update()
    ob = bpy.data.objects.new(name, me)
    (collection or bpy.context.scene.collection).objects.link(ob)
    return ob


def collection(name: str, parent=None, linked: bool = True) -> bpy.types.Collection:
    """A collection under `parent` (the scene by default). `linked=False` keeps it out of the scene:
    a source for instancing, pulled into the depsgraph only through what instances it (an excluded
    view-layer collection would not be evaluated at all, and its instances would come out empty)."""
    col = bpy.data.collections.get(name) or bpy.data.collections.new(name)
    if not linked:
        col.use_fake_user = True
        return col
    par = parent or bpy.context.scene.collection
    if col.name not in par.children:
        par.children.link(col)
    return col
