"""Reuse a single EGL context for a sequence of views of an immutable scene."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import numpy as np
from agent.geometry import Frame
from agent.rendering import Geometry, _context
from numpy.typing import NDArray

Draw = Callable[[Frame], tuple[NDArray[np.uint8], NDArray[np.float32]]]


@contextmanager
def renderer(scene: list[Geometry]) -> Iterator[Draw]:
    """Match agent.rendering.render's projection, interpolation and rounding.

    Keep indices, attributes and textures resident. As in the kit, transform in
    double precision on the CPU before uploading camera-space positions.
    """
    ctx = _context()
    try:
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
        ctx.enable(ctx.DEPTH_TEST)
        parts = []
        for item in scene:
            if not len(item.faces):
                continue
            tex = item.texture
            image = (
                None if tex is None else ctx.texture(tex.shape[1::-1], 3, np.ascontiguousarray(tex))
            )
            positions = ctx.buffer(reserve=len(item.vertices) * 12, dynamic=True)
            attributes = ctx.buffer(np.ascontiguousarray(item.vertices[:, 3:], "f4"))
            indices = ctx.buffer(np.ascontiguousarray(item.faces, "i4"))
            vao = ctx.vertex_array(
                program,
                [(positions, "3f", "point"), (attributes, "3f", "attr")],
                index_buffer=indices,
            )
            parts.append((item.vertices[:, :3], positions, image, vao))
        fb: Any = None

        def draw(camera: Frame) -> tuple[NDArray[np.uint8], NDArray[np.float32]]:
            nonlocal fb
            w, h = camera.image.shape[1::-1]
            if fb is None or fb.size != (w, h):
                if fb is not None:
                    fb.release()
                fb = ctx.simple_framebuffer((w, h), components=4, dtype="f4")
                fb.use()
            fb.clear()
            program["k"].value = tuple(np.divide(camera.k, [w, h, w, h]))
            rotation = camera.rotation
            for vertices, buffer, texture, array in parts:
                xyz = (vertices - camera.pose[:3]) @ rotation
                buffer.write(np.ascontiguousarray(xyz, "f4"))
                program["photo"].value = texture is not None
                if texture is not None:
                    texture.use()
                array.render()
            result = np.frombuffer(fb.read(components=4, dtype="f4"), "f4").reshape(h, w, 4)
            return np.rint(result[:, :, :3] * 255).clip(0, 255).astype("uint8"), result[
                :, :, 3
            ] * 1000

        yield draw
    finally:
        ctx.release()
