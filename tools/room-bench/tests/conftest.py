"""Small, independently rendered fixtures from tools/live/sim."""

import io
import json
import sys
from pathlib import Path

import numpy as np
import pytest
import trimesh
from agent.held_split import digest, held
from PIL import Image

from room_bench.model import Row

sys.path.append(str(Path(__file__).resolve().parents[2] / "live"))
from sim.room import Box, look, render

BOXES = [
    Box("shell", (0, 1, -1), (8, 5, 0.2), 0xDED5C4),
    Box("box", (0, 1, 0), (1.4, 1.0, 0.8), 0xAC4526),
]


def scene_bytes(*, bad_color: bool = False, delta: float = 0, collider: bool = True) -> bytes:
    scene = trimesh.Scene()
    for box in BOXES:
        mesh = trimesh.creation.box(extents=box.size)
        mesh.apply_translation(np.array(box.center) + [0, 0, delta])
        color = np.array([(box.color >> bit) & 255 for bit in (16, 8, 0)])
        mesh.visual.face_colors = np.array(
            [*(color * (0 if bad_color else 0.9)), 255], dtype=np.uint8
        )
        moving = box.name == "box"
        extra = {
            "class": box.name,
            "movable": moving,
            "material": "wood",
            "massKg": 3 if moving else 0,
            "massSource": "estimated",
            "collision": ["hull"] if moving else "static",
        }
        scene.add_geometry(mesh, node_name=box.name, metadata=None if bad_color else extra)
        if moving and collider and not bad_color:
            scene.add_geometry(mesh.copy(), node_name="hull", parent_node_name="box")
    return bytes(scene.export(file_type="glb"))  # type: ignore[no-untyped-call]


@pytest.fixture
def room(tmp_path: Path) -> Path:
    source = tmp_path / "source"
    source.mkdir()
    (source / "scan.glb").write_bytes(scene_bytes(bad_color=True))
    (source / "drafts").mkdir()
    (source / "drafts/box.glb").write_bytes(scene_bytes())
    rows: list[Row] = []
    sides = {True: 0, False: 0}
    for i in range(100):
        pose = look((-0.6 + 0.04 * i, 1.1, 3.0), (0.0, 1.0, 0.0))
        rgb, depth = render(BOXES, pose, 72)
        jpeg = io.BytesIO()
        Image.fromarray(rgb).save(jpeg, "JPEG", quality=95)
        data = jpeg.getvalue()
        side = held(digest(data))
        if sides[side] >= (2 if side else 4):
            continue
        sides[side] += 1
        name = f"frame-{i}"
        ext = "png" if sides[side] % 2 else "raw"
        row = {
            "id": name,
            "pose": pose,
            "fx": 92.16,
            "fy": 92.16,
            "cx": 64,
            "cy": 36,
            "image": name + ".jpg",
            "depth": name + "." + ext,
            "depthWidth": 80,
            "depthHeight": 60,
        }
        (source / row["image"]).write_bytes(data)
        if ext == "png":
            Image.fromarray(depth).save(source / row["depth"])
        else:
            (source / row["depth"]).write_bytes(depth.tobytes())
        rows.append(row)
        if len(rows) == 6:
            break
    assert len(rows) == 6
    (source / "room.json").write_text(
        json.dumps({"simulated": True, "frames": rows, "private": "omit"})
    )
    return source
