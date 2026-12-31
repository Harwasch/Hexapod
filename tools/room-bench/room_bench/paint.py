"""Bake an object's visible surface from simulated RGB-D training views."""

import io
from dataclasses import dataclass

import cv2
import numpy as np
import trimesh
import xatlas  # type: ignore[import-not-found]
from agent.geometry import Frame
from agent.rendering import Geometry, render
from numpy.typing import NDArray
from PIL import Image
from scipy.ndimage import distance_transform_edt
from scipy.spatial import cKDTree

from .model import Model, Row, binary_chunk, header, load_glb, pack_glb

F = NDArray[np.float64]
I = NDArray[np.int64]
RGB = NDArray[np.uint8]
Mask = NDArray[np.bool_]
MIN_COS = 0.5  # at most 60 degrees from the surface normal
DEPTH_MM = 15  # reject inconsistent surfaces even if missing from the draft


@dataclass
class Atlas:
    remap: I
    faces: I
    uv: F
    y: I
    x: I
    points: F
    normals: F
    size: int


def unwrap(mesh: trimesh.Trimesh, size: int) -> Atlas:
    """Rasterize padded, non-overlapping UV charts at texel centres."""
    if not np.isfinite(mesh.vertices).all() or not np.all(mesh.area_faces > 0):
        raise ValueError("expected finite, nondegenerate triangles")
    atlas = xatlas.Atlas()
    atlas.add_mesh(mesh.vertices, mesh.faces)
    pack = xatlas.PackOptions()
    pack.resolution = size
    pack.padding = 4
    atlas.generate(pack_options=pack)
    remap, faces, uv = atlas[0]
    if atlas.atlas_count != 1 or not np.array_equal(remap[faces], mesh.faces):
        raise ValueError("cannot unwrap mesh without changing triangles")
    uv = (uv.astype(float) * (size - 4) + 2) / size
    ids = np.full((size, size), -1, np.int64)
    xyz = np.zeros((size, size, 3))
    for i, tri in enumerate(uv[faces] * size):
        start = np.floor(tri.min(0)).astype(int)
        end = np.ceil(tri.max(0)).astype(int)
        y, x = np.mgrid[start[1] : end[1], start[0] : end[0]]
        xy = np.column_stack((x.ravel(), y.ravel())) + 0.5
        basis = tri[1:] - tri[0]
        if abs(np.linalg.det(basis)) < 1e-10:
            raise ValueError("collapsed UV triangle")
        ab = (xy - tri[0]) @ np.linalg.inv(basis)
        weights = np.column_stack((1 - ab.sum(1), ab))
        inside = (weights >= 0).all(1)
        u, v = x.ravel()[inside], y.ravel()[inside]
        ids[v, u] = i
        xyz[v, u] = weights[inside] @ mesh.triangles[i]
    yy, xx = np.nonzero(ids >= 0)
    triangles = ids[yy, xx]
    return Atlas(remap, faces, uv, yy, xx, xyz[yy, xx], mesh.face_normals[triangles], size)


def visibility(model: Model, name: str) -> list[Geometry]:
    """Draw the target in white. Other objects and the shell still write depth."""
    scene = []
    for row in model.rows:
        key = row["name"]
        mesh = model.meshes[key]
        attrs = np.full_like(mesh.vertices, float(key == name))
        scene.append(Geometry(np.column_stack((mesh.vertices, attrs)), mesh.faces))
    return scene


def focused(image: RGB, target: Mask) -> Mask:
    """Local edge sharpness, normalized by gradient energy for exposure invariance.

    A flat patch cannot establish focus. Borrow its nearest informative patch
    on the visible object, and reject the view if there is none.
    """
    grey = cv2.cvtColor(image, cv2.COLOR_RGB2GRAY).astype("f4")
    dx = cv2.Sobel(grey, cv2.CV_32F, 1, 0, scale=1 / 8)
    dy = cv2.Sobel(grey, cv2.CV_32F, 0, 1, scale=1 / 8)
    lap = cv2.Laplacian(grey, cv2.CV_32F)
    grad = cv2.boxFilter((dx * dx + dy * dy) * target, -1, (11, 11))
    high = cv2.boxFilter(lap * lap * target, -1, (11, 11))
    # Quantization noise can give a blurred edge a large Laplacian. Sharp
    # edges also lose substantial gradient energy after a second blur.
    smooth = cv2.GaussianBlur(grey, (0, 0), 1.5)
    sx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0, scale=1 / 8)
    sy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1, scale=1 / 8)
    coarse = cv2.boxFilter((sx * sx + sy * sy) * target, -1, (11, 11))
    informative = target & (grad > 4)
    if not informative.any():
        return np.zeros_like(target)
    nearest = distance_transform_edt(~informative, return_distances=False, return_indices=True)
    sharp = (high > 0.5 * grad) & (grad > 1.5 * coarse)
    # Isolated one-pixel responses do not demonstrate local focus.
    patch = cv2.medianBlur(sharp[tuple(nearest)].astype("uint8"), 5)
    return np.asarray(patch, dtype=bool)


@dataclass
class Samples:
    index: I
    color: F
    weight: F


def sample(atlas: Atlas, scene: list[Geometry], f: Frame) -> Samples:
    if not f.simulated or f.depth is None or not f.depth.any():
        raise ValueError("simulated depth required")
    ids, front = render(scene, f)
    target = ids[:, :, 0] > 0
    sharp = focused(f.image, target)
    h, w = target.shape
    xy, z = f.project(atlas.points)
    eye = f.pose[:3] - atlas.points
    height = (eye * atlas.normals).sum(1)
    cosine = height / np.maximum(np.linalg.norm(eye, axis=1), 1e-9)
    x, y = np.floor(xy - 0.5).astype(int).T
    i = np.flatnonzero(
        (z > 0) & (cosine >= MIN_COS) & (x >= 0) & (x + 1 < w) & (y >= 0) & (y + 1 < h)
    )
    # All four taps must land on the nearest target surface. Compare the
    # z-buffer with the plane at each pixel centre to resolve self-occlusion
    # without requiring a whole pixel to lie within a single triangle.
    for dx, dy in ((0, 0), (1, 0), (0, 1), (1, 1)):
        u, v = x[i] + dx, y[i] + dy
        tap = f.rays(np.column_stack((u, v)) + 0.5)
        offset = height[i] * 1000 + front[v, u] * (tap * atlas.normals[i]).sum(1)
        i = i[target[v, u] & sharp[v, u] & (np.abs(offset) < 0.5)]
    # The depth and RGB grids may differ. Test the measured pixel centre
    # against the texel's tangent plane, accounting for oblique surfaces.
    ratio = np.divide(f.depth.shape[::-1], [w, h])
    pix = np.floor(xy[i] * ratio).astype(int)
    mm = f.depth[pix[:, 1], pix[:, 0]]
    rays = f.rays((pix + 0.5) / ratio)
    residual = height[i] * 1000 + mm * (rays * atlas.normals[i]).sum(1)
    i = i[(mm > 0) & (np.abs(residual) <= DEPTH_MM)]
    u, v = x[i], y[i]
    s, t = (xy[i] - 0.5 - np.column_stack((u, v))).T[:, :, None]
    colors = (1 - t) * ((1 - s) * f.image[v, u] + s * f.image[v, u + 1]) + t * (
        (1 - s) * f.image[v + 1, u] + s * f.image[v + 1, u + 1]
    )
    weight = cosine[i] ** 2 * f.k[0] * f.k[1] / z[i] ** 2
    return Samples(i, colors, weight)


def gains(samples: list[Samples], count: int) -> F:
    """Solve log exposure offsets from robust pairwise overlap ratios.

    The minimum-norm solution preserves geometric mean brightness independently
    within each connected group. A view without overlap keeps unit gain.
    """
    n = len(samples)
    system = np.zeros((n, n))
    rhs = np.zeros(n)
    # Subsample common atlas coordinates, keeping memory independent of photo size.
    stride = max(1, count // 8192)
    logs = np.full((n, (count + stride - 1) // stride), np.nan)
    for i, s in enumerate(samples):
        lum = s.color @ [0.299, 0.587, 0.114]
        ok = (s.index % stride == 0) & (lum > 8) & (s.color.max(1) < 250)
        logs[i, s.index[ok] // stride] = np.log(lum[ok])
        for j in range(i):
            diff = logs[j] - logs[i]
            good = diff[np.isfinite(diff)]
            if len(good) < 16:
                continue
            w = len(good)
            system[i, i] += w
            system[j, j] += w
            system[i, j] = system[j, i] = -w
            offset = w * np.median(good)
            rhs[i] += offset
            rhs[j] -= offset
    return np.exp(np.linalg.lstsq(system, rhs, rcond=None)[0])


def bake(atlas: Atlas, samples: list[Samples]) -> tuple[RGB, RGB, F]:
    count = len(atlas.points)
    factors = gains(samples, count)
    rgb = np.zeros((count, 3))
    weight = np.zeros(count)
    for s, g in zip(samples, factors, strict=True):
        rgb[s.index] += s.color * g * s.weight[:, None]
        weight[s.index] += s.weight
    seen = weight > 0
    if not seen.any():
        raise ValueError("no sharp, visible surface with matching depth at a fair angle")
    rgb[seen] /= weight[seen, None]
    # Use actual surface neighbours across UV cuts. Prefer similar normals,
    # so gaps inside a side do not inherit the colour of an adjacent face.
    radius = np.linalg.norm(np.ptp(atlas.points, axis=0))
    coords = np.column_stack((atlas.points, atlas.normals * radius * 0.1))
    tree = cKDTree(coords[seen])
    rgb[~seen] = rgb[seen][tree.query(coords[~seen])[1]]
    lookup = np.full((atlas.size, atlas.size), -1, np.int64)
    lookup[atlas.y, atlas.x] = np.arange(count)
    # Extend border colours through chart padding for bilinear filtering.
    nearest = distance_transform_edt(lookup < 0, return_distances=False, return_indices=True)
    texture = np.rint(rgb).clip(0, 255).astype(np.uint8)[lookup[tuple(nearest)]]
    mask = np.zeros(lookup.shape, np.uint8)
    mask[atlas.y[~seen], atlas.x[~seen]] = 255
    return texture, mask, factors


def png(pixels: RGB) -> bytes:
    out = io.BytesIO()
    Image.fromarray(pixels).save(out, format="PNG")
    return out.getvalue()


def store_texture(
    data: bytes, name: str, atlas: Atlas, color: RGB, mask: RGB, share: float
) -> bytes:
    """Append a private primitive for the target, even if the input mesh is instanced."""
    doc = header(data)
    node = next(n for n in doc["nodes"] if n.get("name") == name)
    source = doc["meshes"][node["mesh"]]
    primitives = source["primitives"]
    if len(primitives) != 1 or "skin" in node or "targets" in primitives[0]:
        raise ValueError("paint requires one rigid mesh primitive")
    binary = bytearray(binary_chunk(data))

    def append(key: str, value: Row) -> int:
        rows = doc.setdefault(key, [])
        rows.append(value)
        return len(rows) - 1

    def view(payload: bytes) -> int:
        binary.extend(b"\0" * (-len(binary) % 4))
        offset = len(binary)
        binary.extend(payload)
        return append(
            "bufferViews", {"buffer": 0, "byteOffset": offset, "byteLength": len(payload)}
        )

    def accessor(values: NDArray[np.generic], kind: str) -> int:
        index = kind == "SCALAR"
        array = values.astype("<u4" if index else "<f4")
        row: Row = {
            "bufferView": view(array.tobytes()),
            "componentType": 5125 if index else 5126,
            "count": len(values),
            "type": kind,
        }
        if kind == "VEC3":
            row.update(min=array.min(0).tolist(), max=array.max(0).tolist())
        return append("accessors", row)

    def image(label: str, pixels: RGB) -> int:
        return append(
            "images", {"name": label, "mimeType": "image/png", "bufferView": view(png(pixels))}
        )

    # Preserve the original scene graph, including fitted transforms and
    # collision children. xatlas split vertices reference the local mesh.
    scene = trimesh.load_scene(io.BytesIO(data), file_type="glb", process=False)
    local = scene.geometry[scene.graph[name][1]]
    if not isinstance(local, trimesh.Trimesh) or not np.array_equal(
        local.faces, atlas.remap[atlas.faces]
    ):
        raise ValueError("unsupported triangle orientation")
    attributes = {
        "POSITION": accessor(local.vertices[atlas.remap], "VEC3"),
        "TEXCOORD_0": accessor(atlas.uv, "VEC2"),
    }
    if "NORMAL" in primitives[0]["attributes"]:
        attributes["NORMAL"] = accessor(local.vertex_normals[atlas.remap], "VEC3")
    texture = append("textures", {"source": image(name, color)})
    material = append(
        "materials",
        {
            "pbrMetallicRoughness": {
                "baseColorTexture": {"index": texture},
                "metallicFactor": 0.0,
                "roughnessFactor": 1.0,
            }
        },
    )
    prim = {
        "attributes": attributes,
        "indices": accessor(atlas.faces.ravel(), "SCALAR"),
        "material": material,
    }
    node["mesh"] = append("meshes", {**source, "primitives": [prim]})
    node.setdefault("extras", {})["unseen"] = {
        "image": image("unseen", mask),
        "share": share,
        "surfaceTexels": len(atlas.x),
    }
    doc["buffers"][0]["byteLength"] = len(binary)
    return pack_glb(doc, bytes(binary))


def unseen(data: bytes, name: str) -> bytes:
    """Read the named object's embedded, UV-aligned unseen PNG."""
    doc = header(data)
    node = next(n for n in doc["nodes"] if n.get("name") == name)
    record = doc["images"][node["extras"]["unseen"]["image"]]
    view = doc["bufferViews"][record["bufferView"]]
    start = view["byteOffset"]
    return binary_chunk(data)[start : start + view["byteLength"]]


def paint(data: bytes, cameras: list[Frame], name: str, *, size: int = 512) -> tuple[bytes, Row]:
    model = load_glb(data)
    row = next((r for r in model.rows if r["name"] == name), None)
    if (
        row is None
        or not name
        or name.lower() == "shell"
        or row.get("class") == "shell"
        or sum(n.get("name") == name for n in header(data)["nodes"]) != 1
    ):
        raise ValueError("expected a unique named object, excluding shell and collision nodes")
    if not cameras or len({f.ref for f in cameras}) != len(cameras):
        raise ValueError("expected distinct training views")
    if size < 16:
        raise ValueError("texture too small for padding")
    atlas = unwrap(model.meshes[name], size)
    scene = visibility(model, name)
    samples = [sample(atlas, scene, f) for f in cameras]
    color, mask, factors = bake(atlas, samples)
    share = float(np.count_nonzero(mask) / len(atlas.points))
    result = store_texture(data, name, atlas, color, mask, share)
    return result, {
        "unseen": share,
        "surfaceTexels": len(atlas.points),
        "used": sum(bool(len(s.index)) for s in samples),
        "views": len(cameras),
        "gainRange": [float(factors.min()), float(factors.max())],
    }
