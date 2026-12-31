"""Make a local dry-run input from tools/live/sim. No external assets."""

import argparse
import io
import json
import sys
from pathlib import Path

import numpy as np
import trimesh
from agent.geometry import FACES, Frame, rgb
from agent.rendering import render as zbuffer
from PIL import Image
from trimesh.visual.texture import TextureVisuals

from .model import Model, Row, move_node

sys.path.append(str(Path(__file__).resolve().parents[2] / "live"))
from sim.lidar import reported, returns
from sim.room import BASE, Box, look, render


def textured(boxes: list[Box], divisions: int = 167, tile: int = 1440) -> trimesh.Trimesh:
    """Regular quad grids on each plane with a seeded, grainy RGB atlas."""
    rng = np.random.default_rng(44)
    pixels = np.zeros((3 * tile, 4 * tile, 3), dtype=np.uint8)
    vertices, faces, uv = [], [], []
    offset = 0
    columns = (len(boxes) + 2) // 3
    for i, box in enumerate(boxes):
        y, x = divmod(i, columns)
        width = 4 * tile // min(columns, len(boxes) - columns * y)
        patch = pixels[y * tile : (y + 1) * tile, x * width : (x + 1) * width]
        patch[:] = rng.integers(0, 64, patch.shape, dtype=np.uint8)
        patch += (rgb(box.color) * 0.85 - 32).astype(np.uint8)
        n = divisions if box.name in ("wall", "floor") else 1
        grid = np.linspace(0, 1, n + 1)
        st = np.stack(np.meshgrid(grid, grid), axis=-1).reshape(-1, 2)
        index = np.arange(len(st)).reshape(n + 1, n + 1)[:-1, :-1].reshape(-1, 1)
        triangles = np.vstack([index + [0, 1, n + 2], index + [0, n + 2, n + 1]])
        for a, b, _, d in np.array(box.vertices())[FACES]:
            vertices.append(a + st @ np.stack([b - a, d - a]))
            faces.append(triangles + offset)
            uv.append(
                ([x * width + 1, y * tile + 1] + st * [width - 2, tile - 2]) / [4 * tile, 3 * tile]
            )
            offset += len(st)
    coords = np.vstack(uv)
    coords[:, 1] = 1 - coords[:, 1]
    visual = TextureVisuals(uv=coords, image=Image.fromarray(pixels))  # type: ignore[no-untyped-call]
    return trimesh.Trimesh(np.vstack(vertices), np.vstack(faces), visual=visual, process=False)


def build(folder: Path, *, large: bool = False) -> None:
    boxes = [b for b in BASE if b.name in ("floor", "wall", "table", "rug")]
    boxes.append(Box("crate", (1.0, 0.389, 0.0), (0.60, 0.70, 0.46), 0xAE6029))
    groups: dict[str, list[trimesh.Trimesh]] = {}
    for box in boxes:
        name = "shell" if box.name in ("floor", "wall") else box.name
        part = trimesh.creation.box(extents=box.size)
        part.apply_translation(box.center)
        color = [(box.color >> shift) & 255 for shift in (16, 8, 0)]
        part.visual.face_colors = [*color, 255]
        groups.setdefault(name, []).append(part)
    model = Model({}, [])
    for name, parts in groups.items():
        mesh = trimesh.util.concatenate(parts)
        assert isinstance(mesh, trimesh.Trimesh)
        model.meshes[name] = mesh
        mobile = name in ("crate", "table")
        model.rows.append(
            {
                "name": name,
                "class": name,
                "movable": mobile,
                "material": {"shell": "stone", "rug": "fabric"}.get(name, "wood"),
                "massKg": {"crate": 5, "table": 20}.get(name, 0),
            }
        )
    folder.mkdir(parents=True)
    truth = model.geometry() if large else []
    if large:
        model.meshes["shell"] = textured(boxes[:3])
    draft = model.encode(draft=True)
    shift = np.eye(4)
    shift[:3, 3] = [0.06, 0, 0.08]
    draft = move_node(draft, "crate", shift)
    # A single, unsegmented scan. Only C receives the named displaced draft.
    if large:
        scan = textured(boxes)
    else:
        combined = trimesh.util.concatenate(list(model.meshes.values()))
        assert isinstance(combined, trimesh.Trimesh)
        scan = combined
        assert isinstance(scan.visual, trimesh.visual.ColorVisuals)
        scan.visual.vertex_colors[:, :3] = (
            scan.visual.vertex_colors[:, :3].astype(float) * 0.85
        ).astype("uint8")
    scene = trimesh.Scene()
    scene.add_geometry(scan, node_name="scan")
    (folder / "scan.glb").write_bytes(scene.export(file_type="glb"))  # type: ignore[no-untyped-call]
    (folder / "drafts").mkdir()
    (folder / "drafts" / "objects.glb").write_bytes(draft)
    rng = np.random.default_rng(702)
    rows: list[Row] = []
    k = (184.32, 184.32, 128.0, 72.0)
    if large:
        k = (850.0, 850.0, 384.0, 512.0)
    for i, x in enumerate(np.linspace(-2.4, 2.4, 161 if large else 16)):
        pose = look((float(x), 1.35 + 0.45 * (i % 2), 2.45), (0.0, 0.43, 0.0))
        if large:
            # Centre-crop the landscape renderer. Sample the exact portrait
            # depth grid before adding the live LiDAR noise and pose drift.
            wide, _ = render(boxes, pose, 1024, intrinsics=(*k[:2], 910.0, 512.0))
            image = wide[:, 526:1294]
            sensor = Frame(str(i), pose, tuple(v / 4 for v in k), np.empty((256, 192, 3), np.uint8))
            depth = zbuffer(truth, sensor)[1].round().astype("<u2")
        else:
            image, depth = render(boxes, pose, 144, intrinsics=k)
        mm, _ = returns(depth, image, rng)
        jpeg = io.BytesIO()
        Image.fromarray(image).save(jpeg, "JPEG", quality=95)
        ref = f"view-{i:02}"
        (folder / f"{ref}.jpg").write_bytes(jpeg.getvalue())
        (folder / f"{ref}.raw").write_bytes(mm.astype("<u2").tobytes())
        rows.append(
            {
                "id": ref,
                "pose": reported(pose, i * 0.32),
                "image": ref + ".jpg",
                "depth": ref + ".raw",
                "depthWidth": mm.shape[1],
                "depthHeight": mm.shape[0],
                **dict(zip(("fx", "fy", "cx", "cy"), k, strict=True)),
            }
        )
    (folder / "room.json").write_text(
        json.dumps({"simulated": True, "frames": rows}, indent=2) + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument(
        "--large",
        action="store_true",
        help="161 portrait frames and a textured million-triangle scan",
    )
    args = parser.parse_args()
    build(args.folder, large=args.large)
