"""Make a small, local dry-run input from tools/live/sim. No external assets."""

import argparse
import io
import json
import sys
from pathlib import Path

import numpy as np
import trimesh
from PIL import Image

from .model import Model, Row, move_node

sys.path.append(str(Path(__file__).resolve().parents[2] / "live"))
from sim.lidar import reported, returns
from sim.room import BASE, Box, look, render


def build(folder: Path) -> None:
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
    draft = model.encode(draft=True)
    shift = np.eye(4)
    shift[:3, 3] = [0.06, 0, 0.08]
    draft = move_node(draft, "crate", shift)
    # A single, unsegmented scan. Only C receives the named displaced draft.
    scan = trimesh.util.concatenate(list(model.meshes.values()))
    assert isinstance(scan, trimesh.Trimesh)
    assert isinstance(scan.visual, trimesh.visual.ColorVisuals)
    scan.visual.vertex_colors[:, :3] = (
        scan.visual.vertex_colors[:, :3].astype(float) * 0.85
    ).astype("uint8")
    scene = trimesh.Scene()
    scene.add_geometry(scan, node_name="scan")
    folder.mkdir(parents=True)
    (folder / "scan.glb").write_bytes(scene.export(file_type="glb"))  # type: ignore[no-untyped-call]
    (folder / "drafts").mkdir()
    (folder / "drafts" / "objects.glb").write_bytes(draft)
    rng = np.random.default_rng(702)
    rows: list[Row] = []
    k = (184.32, 184.32, 128.0, 72.0)
    for i, x in enumerate(np.linspace(-2.4, 2.4, 16)):
        pose = look((float(x), 1.35 + 0.45 * (i % 2), 2.45), (0.0, 0.43, 0.0))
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
                "depthWidth": 80,
                "depthHeight": 60,
                **dict(zip(("fx", "fy", "cx", "cy"), k, strict=True)),
            }
        )
    (folder / "room.json").write_text(
        json.dumps({"simulated": True, "frames": rows}, indent=2) + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    build(parser.parse_args().folder)
