"""Shared camera projection for the training tools, classical mesh and blind judge."""

import base64
import os
import sys
from dataclasses import dataclass
from threading import Lock
from typing import Any

import cv2
import moderngl as gl
import numpy as np
from scipy.spatial.transform import Rotation  # type: ignore[import-untyped]

from agent.geometry import Frame, Part, rgb
from agent.photo_patch import Patch


@dataclass
class Geometry:
    vertices: np.ndarray
    faces: np.ndarray
    texture: np.ndarray | None = None


def photo(f: Frame, mask: bytearray | None = None) -> Geometry:
    """Same triangulation and discontinuity rule as scene/layers/patch.ts."""
    if f.depth is None:
        raise ValueError("missing depth")
    h, w = f.depth.shape
    d = f.depth.ravel() / 1000
    y, x = np.indices((h, w))
    uv = (np.column_stack((x.ravel(), y.ravel())) + 0.5) / [w, h]
    xyz = f.rays(uv * f.image.shape[1::-1]) * d[:, None] + f.pose[:3]
    a = (y * w + x)[:-1, :-1].ravel()[:, None]
    triangles = np.vstack((a + [0, w, 1], a + [1, w, w + 1]))
    z = d[triangles]
    near, far = z.min(1), z.max(1)
    valid = (near >= 0.15) & (far <= 10) & (far - near < 0.08 * near)
    if mask is not None:
        bits = np.frombuffer(mask, np.uint8)
        selected = np.concatenate((bits & 1, bits & 2)) != 0
        if np.any(selected & ~valid):
            raise ValueError("Photo face crosses missing depth or a discontinuity")
        valid = selected
    return Geometry(np.column_stack((xyz, uv, np.zeros(len(uv)))), triangles[valid], f.image)


def encode_photo(f: Frame) -> bytes:
    """Preserve the judge's exact camera, depth, full RGB and triangle order."""
    if f.depth is None:
        raise ValueError("missing depth")
    h, w = f.depth.shape
    faces = photo(f).faces
    second = faces[:, 2] - faces[:, 0] == w
    top = faces[:, 0] - second
    mask = np.zeros((h - 1) * (w - 1), np.uint8)
    np.bitwise_or.at(mask, top - top // w, 1 + second.astype(np.uint8))
    return Patch(
        w,
        h,
        f.image.shape[1],
        f.image.shape[0],
        f.pose,
        f.k,
        f.depth.ravel().tolist(),
        bytearray(mask),
        f.image.tobytes(),
    ).pack()


def asset(obj: dict) -> Geometry:
    kind = obj.get("meshFormat", "triangles-v1")
    if kind == "triangles-v1":
        return triangles(obj["meshBase64"])
    if kind != "photo-v1":
        raise ValueError("Unknown mesh format")
    patch = Patch.unpack(base64.b64decode(obj["meshBase64"], validate=True))
    frame = Frame(
        obj["key"],
        patch.pose,
        patch.k,
        np.frombuffer(patch.rgb, np.uint8).reshape(patch.height, patch.width, 3),
        np.array(patch.depth, np.uint16).reshape(patch.h, patch.w),
    )
    return photo(frame, patch.mask)


def boxes(parts: list[Part]) -> Geometry:
    vertices: list[list[float]] = []
    faces: list[tuple[int, int, int]] = []
    for p in parts:
        for face in p.faces():
            n = len(vertices)
            vertices.extend([*pt, *(rgb(p.color) / 255)] for pt in face)
            faces.extend((n, n + i, n + i + 1) for i in range(1, len(face) - 1))
    return Geometry(np.array(vertices), np.array(faces))


_context_lock = Lock()
_software = {"LIBGL_ALWAYS_SOFTWARE": "1", "EGL_PLATFORM": "surfaceless"}


def _context() -> gl.Context:
    # Mesa reads process-wide settings at initialization. Serialize only that step.
    with _context_lock:
        if sys.platform != "linux":
            return gl.create_context(standalone=True)
        try:
            return gl.create_context(standalone=True, backend="egl")  # type: ignore[arg-type]
        except Exception as exc:  # glcontext raises plain Exception on eglInitialize failure.
            previous = {key: os.getenv(key) for key in _software}
            if "eglInitialize failed" not in str(exc) or previous == _software:
                raise
            try:
                os.environ.update(_software)
                return gl.create_context(standalone=True, backend="egl")  # type: ignore[arg-type]
            finally:
                for key, value in previous.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value


def render(scene: list[Geometry], camera: Frame) -> tuple[np.ndarray, np.ndarray]:
    """Use a real z-buffer and perspective interpolation. Output RGB8 and axial mm."""
    ctx = _context()
    try:
        w, h = camera.image.shape[1::-1]
        fb = ctx.simple_framebuffer((w, h), components=4, dtype="f4")
        fb.use()
        fb.clear()
        ctx.enable(gl.DEPTH_TEST)
        program: Any = ctx.program(
            vertex_shader="""#version 330
            in vec3 point, attr;
            uniform vec4 k;
            out vec3 c;
            out float z;
            void main(){
              z=point.z;
              gl_Position=vec4(2.0*(point.xy*k.xy+z*k.zw)-z,1.001*z-0.05,z);
              c=attr;
            }""",
            fragment_shader="""#version 330
            in vec3 c;
            in float z;
            uniform bool photo;
            uniform sampler2D tex;
            out vec4 value;
            void main(){value=vec4(photo ? texture(tex,c.xy).rgb : c,z);}""",
        )
        program["k"].value = tuple(np.divide(camera.k, [w, h, w, h]))
        for obj in scene:
            if not len(obj.faces):
                continue
            xyz = (obj.vertices[:, :3] - camera.pose[:3]) @ camera.rotation
            values = np.column_stack((xyz, obj.vertices[:, 3:])).astype("f4")
            program["photo"].value = obj.texture is not None
            if obj.texture is not None:
                ctx.texture(obj.texture.shape[1::-1], 3, obj.texture.tobytes()).use()
            vao = ctx.simple_vertex_array(
                program,
                ctx.buffer(values.tobytes()),
                "point",
                "attr",
                index_buffer=ctx.buffer(obj.faces.astype("i4").tobytes()),
            )
            vao.render()
        result = np.frombuffer(fb.read(components=4, dtype="f4"), "f4").reshape(h, w, 4)
        return (
            np.rint(result[:, :, :3] * 255).clip(0, 255).astype("uint8"),
            result[:, :, 3] * 1000,
        )
    finally:
        ctx.release()


def depth_errors(f: Frame, depth: np.ndarray) -> np.ndarray:
    if f.depth is None or not f.depth.any():
        raise ValueError("no depth reference")
    target = cv2.resize(f.depth, depth.shape[::-1], interpolation=cv2.INTER_NEAREST_EXACT)
    # A missing surface pays the full 10 m range, never a smaller evaluation mask.
    return np.where(target > 0, np.where(depth > 0, np.abs(depth - target), 10000), np.nan)


def overlays(
    f: Frame, image: np.ndarray, depth: np.ndarray
) -> tuple[np.ndarray, np.ndarray, list[dict]]:
    err = depth_errors(f, depth)
    edges = [cv2.Canny(cv2.cvtColor(i, cv2.COLOR_RGB2GRAY), 60, 120) for i in (f.image, image)]
    edge = np.stack([edges[0], edges[1], np.zeros_like(edges[0])], axis=-1)
    heat = cv2.applyColorMap(np.nan_to_num(err).clip(0, 255).astype("uint8"), cv2.COLORMAP_INFERNO)
    worst = []
    for y in range(0, len(err), 64):
        for x in range(0, err.shape[1], 64):
            block = err[y : y + 64, x : x + 64]
            if np.isfinite(block).any():
                worst.append({"x": x, "y": y, "depthMm": float(np.nanmean(block))})
    return heat[:, :, ::-1], edge, sorted(worst, key=lambda e: e["depthMm"], reverse=True)[:5]


def triangles(encoded: str) -> Geometry:
    raw = base64.b64decode(encoded, validate=True)
    if not raw or len(raw) % 48 or len(raw) > 1_000_000:
        raise ValueError("invalid triangle file")
    records = np.frombuffer(raw, dtype=[("point", "<3f"), ("rgba", "4u1")])
    if not np.isfinite(records["point"]).all():
        raise ValueError("nonfinite vertex")
    return Geometry(
        np.column_stack((records["point"], records["rgba"][:, :3] / 255)),
        np.arange(len(records)).reshape(-1, 3),
    )


def placed(surface: Geometry, offset: list[float] | None) -> Geometry:
    """The owner's edit: a rigid move in the place frame, after the object as built."""
    if offset is None:
        return surface
    turn = Rotation.from_quat(offset[3:]).as_matrix()
    vertices = surface.vertices.copy()
    vertices[:, :3] = vertices[:, :3] @ turn.T + offset[:3]
    return Geometry(vertices, surface.faces, surface.texture)


def geometry(objects: list[dict]) -> list[Geometry]:
    """What the viewer draws: hidden objects are left out and moved ones are moved."""
    shown = [o for o in objects if not o.get("hidden")]
    still = [o for o in shown if not o.get("meshBase64") and o.get("offset") is None]
    moved = [o for o in shown if not o.get("meshBase64") and o.get("offset") is not None]

    def built(rows: list[dict]) -> Geometry:
        return boxes([Part.load(p) for obj in rows for p in obj["parts"]])

    return [
        built(still),
        *(placed(built([o]), o["offset"]) for o in moved),
        *(placed(asset(o), o.get("offset")) for o in shown if o.get("meshBase64")),
    ]
