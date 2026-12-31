"""Simulated JPEGs with spatially varying albedo for texture transfer tests.

The live simulator provides the room, camera, visibility labels and axial
depth. Only this fixture knows the patterns printed on its boxes.
"""

import io

import conftest  # noqa: F401 - add the live simulator path when run as a script.
import numpy as np
from agent.geometry import Frame
from noisy import noisy
from numpy.typing import NDArray
from PIL import Image
from sim.room import BASE, Box, look, render
from test_fit import example

from room_bench.fit import fit
from room_bench.inputs import decode
from room_bench.model import Row, load_glb
from room_bench.paint import paint, unseen

F = NDArray[np.float64]
TRAIN = [
    (0.0, 0.6, 2.7),
    (1.6, 1.1, 2.0),
    (2.8, 0.65, 0.0),
    (1.6, 1.2, -2.0),
    (0.0, 0.8, -2.7),
    (-2.8, 0.7, 0.0),
    (-1.6, 1.1, 2.0),
    (0.3, 2.7, 0.9),
]
TEST = [(1.3, 1.05, 2.65), (-1.25, 1.5, 2.3)]


def print_pattern(case: str, p: F, side: NDArray[np.int64]) -> F:
    x, y, z = p.T
    if case == "table":
        # An oak top with an inlaid runner.
        grain = np.sin(z * 180 + 2 * np.sin(x * 6 + z * 17)) + 0.6 * np.cos(z * 320 + x * 9)
        color = np.array([197, 128, 71]) + grain[:, None] * 7
        a = abs(x + 0.26)
        color[a < 0.24] = [27, 102, 106]
        color[(a < 0.212) & (a > 0.199)] = [242, 179, 76]
        color[(a < 0.18) & (a > 0.17)] = [233, 225, 192]
        diamond = np.abs((z * 5 + 0.5) % 1 - 0.5) + 5 * a
        color[(diamond < 0.49) & (diamond > 0.31)] = [244, 202, 129]
        return np.asarray(color, dtype=float)
    # Screen-printed travel chest, with a landscape on the front and back.
    color = np.tile([25.0, 89.0, 94.0], (len(p), 1))
    front = side == 2
    color[front] = [246, 201, 127]
    color[front & ((x - 0.24) ** 2 + (y - 0.17) ** 2 < 0.14**2)] = [235, 98, 48]
    color[front & (y < 0.22 - abs(x + 0.15) * 0.88)] = [70, 145, 148]
    color[front & (y < 0.105 - abs(x - 0.26) * 0.7)] = [38, 107, 119]
    color[front & (y < -0.13 + 0.075 * np.sin(7 * x))] = [19, 68, 84]
    for pos, h in ((-0.43, 0.31), (-0.34, 0.22), (0.36, 0.24), (0.44, 0.34)):
        dy = y + 0.225
        color[front & (dy > 0) & (dy < h) & (abs(x - pos) < 0.21 * (h - dy))] = [13, 51, 62]
    color[front & (y < -0.24)] = [25, 89, 94]
    color[(y > 0.31) & (side != 1)] = [25, 89, 94]
    color[(abs(y - 0.31) < 0.014) & (side != 1)] = [244, 179, 72]
    band = np.where(side == 0, abs(z), abs(x))
    color[(band > 0.48) & (band < 0.54)] = [216, 115, 55]
    color[(band > 0.49) & (band < 0.50)] = [252, 188, 102]
    color[(side == 0) & (abs(z) < 0.16) & (abs(y - 0.1) < 0.05)] = [12, 45, 55]
    color[(side == 1) & (abs(z) < 0.025) & (abs(x) < 0.2)] = [12, 45, 55]
    return color


def photo(case: str, eye: tuple[float, float, float], ref: str, exposure: float = 1.0) -> Frame:
    floor = Box("floor", (0, -0.05, 0), (8, 0.1, 8), 0xC7C7C7)
    if case == "crate":
        objects = [Box("crate", (0, 0.5, 0), (1.2, 1.0, 0.7), 0xBA7632)]
        center = np.array([0.0, 0.5, 0.0])
    else:
        objects = [b for b in BASE if b.name == "table"]
        center = np.array([-0.75, 0.27, -0.04])
    pose = look(tuple(center + eye), tuple(center))
    labels = np.zeros((252, 448), np.int32)
    k = (322.56, 322.56, 224.0, 126.0)
    image, depth = render([floor, *objects], pose, 252, intrinsics=k, ids=labels)
    camera = Frame(ref, pose, k, image, depth, simulated=True)
    # Resolve the frontmost box analytically for the print. The simulator's
    # painter order alone can draw legs through the top near a silhouette.
    v, u = np.nonzero(labels > 1)
    box = objects[0]
    rays = camera.rays(np.column_stack((u, v)) + 0.5)
    distances = []
    for part in objects:
        origin = np.subtract(pose[:3], part.center)
        with np.errstate(divide="ignore"):
            a = (-np.array(part.size) / 2 - origin) / rays
            b = (np.array(part.size) / 2 - origin) / rays
        entry = np.minimum(a, b)
        t = entry.max(1)
        distances.append(np.where(t <= np.maximum(a, b).min(1), t, np.inf))
        if part is box:
            side = entry.argmax(1)
    top = np.isfinite(distances[0]) & (np.argmin(distances, axis=0) == 0)
    xyz = np.subtract(pose[:3], box.center) + rays[top] * distances[0][top, None]
    v, u, side = v[top], u[top], side[top]
    shade = np.choose(side, [0.78, 1.0, 0.94])
    image[v, u] = (print_pattern(case, xyz, side) * shade[:, None]).astype("uint8")
    encoded = io.BytesIO()
    Image.fromarray(np.clip(image * exposure, 0, 255).astype("uint8")).save(
        encoded, "JPEG", quality=96, subsampling=0
    )
    row = {
        "id": ref,
        "image": "sample.jpg",
        "pose": list(map(float, pose)),
        "depth": "sample.raw",
        "depthWidth": 80,
        "depthHeight": 60,
        **dict(zip(("fx", "fy", "cx", "cy"), k, strict=True)),
    }
    return decode(row, encoded.getvalue(), depth.tobytes())


def painted(case: str, *, clean: bool = False) -> tuple[bytes, bytes, Row]:
    data, depth_views, _ = example(case)
    draft = load_glb(data)
    draft.meshes["shell"].visual.face_colors = [199, 199, 199, 255]  # type: ignore[union-attr]
    if not clean:
        depth_views = noisy(depth_views, 6100)
    fitted, _ = fit(draft.encode(), depth_views, "target")
    cameras = [
        photo(case, eye, f"source-{i}", gain)
        for i, (eye, gain) in enumerate(
            zip(TRAIN, (1.0, 0.8, 1.0, 1.25, 0.8, 1.0, 1.25, 1.0), strict=True)
        )
    ]
    if not clean:
        cameras = noisy(cameras, 6200)
    result, report = paint(fitted, cameras, "target")
    return fitted, result, report


def figure(case: str, data: bytes, *, tint: bool = False) -> Image.Image:
    """A new camera on the actual baked triangles with a neutral studio floor."""
    import cv2
    from agent.rendering import render as draw

    from room_bench.model import surface

    mesh = load_glb(data).meshes["target"]
    center = mesh.bounds.mean(0)
    crate = case == "crate"
    eye = (1.60, 1.16, 3.15) if crate else (1.65, 1.45, 3.35)
    pose = look(tuple(center + eye), tuple(center))
    focal = 885 if crate else 770
    f = Frame(
        "figure",
        pose,
        (2 * focal, 2 * focal, 512.0, 382.0 if crate else 370.0),
        np.empty((800, 1024, 3), np.uint8),
        simulated=True,
    )
    geom = surface(mesh)
    if tint:
        mask = np.asarray(Image.open(io.BytesIO(unseen(data, "target")))) > 0
        texture = geom.texture.copy()
        texture[mask] = 0.35 * texture[mask] + 0.65 * np.array([255, 0, 210])
        geom.texture = texture
    rgb, z = draw([geom], f)
    # A projected shadow plus contact darkening at the feet.
    v, u = np.indices(z.shape)
    background = np.array([246, 242, 233]) - ((u + v) / 180.0)[:, :, None]
    base = mesh.bounds[0, 1]
    for height, softness, alpha in ((2.0, 20.0, 0.17), (0.055, 6.0, 0.4)):
        shadow = np.zeros_like(z)
        for part in mesh.triangles:
            if part[:, 1].max() > height:
                continue
            projected = part - (part[:, 1, None] - base) * [-0.3, 1.0, 0.05]
            corners = np.rint(f.project(projected)[0]).astype(np.int32)
            cv2.fillConvexPoly(shadow, corners, 1.0)
        background *= (1 - alpha * cv2.GaussianBlur(shadow, (0, 0), softness))[:, :, None]
    rgb[z == 0] = background[z == 0].round().astype("uint8")
    return Image.fromarray(rgb).resize((512, 400), Image.Resampling.LANCZOS)


if __name__ == "__main__":
    from pathlib import Path

    folder = Path(__file__).resolve().parents[1] / "figures"
    folder.mkdir(exist_ok=True)
    for subject in ("crate", "table"):
        _, output, info = painted(subject, clean=True)
        figure(subject, output).save(folder / f"simulated-{subject}.png", optimize=True)
        if subject == "crate":
            figure(subject, output, tint=True).save(
                folder / "simulated-crate-unseen.png", optimize=True
            )
        print(subject, info)
