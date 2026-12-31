import json
from pathlib import Path

import numpy as np
import pytest
from agent.held_split import held
from agent.rendering import depth_errors, render
from conftest import scene_bytes
from PIL import Image

from room_bench.inputs import frames, manifest, prepare
from room_bench.model import header, load_glb, write_room


def test_split(room: Path, tmp_path: Path) -> None:
    (room / "unlisted.jpg").write_bytes(b"unlisted")
    a = prepare(room, tmp_path / "a", "A")
    c = prepare(room, tmp_path / "c", "C")
    assert (a.training / "room.json").read_bytes() == (c.training / "room.json").read_bytes()
    assert not (a.training / "drafts").exists()
    assert (c.training / "drafts/box.glb").read_bytes() == scene_bytes()
    assert not (a.training / "unlisted.jpg").exists()
    assert "private" not in (a.training / "room.json").read_text()
    train = frames(a.training)
    assert len(train) == 4 and len(manifest(a.judge)) == 2
    assert all(not held(f.stored_digest) and f.depth.dtype == np.uint16 for f in train)
    scene = load_glb((a.training / "scan.glb").read_bytes()).geometry()
    errors = [float(np.nanmedian(depth_errors(f, render(scene, f)[1]))) for f in train]
    print("split 4 train / 2 judge, training median errors mm", errors)
    assert max(errors) < 100


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("missing", "missing file"),
        ("pose", "camera"),
        ("zero", "camera"),
        ("intrinsics", "camera"),
        ("wrong_axes", "median depth"),
        ("raw", "raw depth"),
        ("png", "uint16"),
        ("empty", "no valid"),
        ("traversal", "unsafe"),
        ("symlink", "unsafe"),
        ("duplicate", "duplicate"),
        ("split", "split"),
        ("scan", "missing file"),
        ("jpeg", "cannot identify"),
    ],
)
def test_refuse(room: Path, tmp_path: Path, case: str, reason: str) -> None:
    path = room / "room.json"
    doc = json.loads(path.read_bytes())
    row = doc["frames"][0]
    if case == "missing":
        (room / row["image"]).unlink()
    elif case == "scan":
        (room / "scan.glb").unlink()
    elif case == "pose":
        row["pose"][0] = float("inf")
    elif case == "zero":
        row["pose"] = [0] * 7
    elif case == "intrinsics":
        row["fx"] = -1
    elif case == "wrong_axes":
        row["pose"][2] += 0.2
    elif case == "raw":
        for f in doc["frames"]:
            f["depthWidth"] = 81
    elif case in ("png", "empty"):
        Image.fromarray(np.zeros((60, 80), np.uint8 if case == "png" else np.uint16)).save(
            room / row["depth"]
        )
    elif case == "traversal":
        row["depth"] = "../other"
    elif case == "symlink":
        (room / "alias").symlink_to(room / row["depth"])
        row["depth"] = "alias"
    elif case == "duplicate":
        doc["frames"].append(row)
    elif case == "split":
        doc["frames"] = [row]
    elif case == "jpeg":
        (room / row["image"]).write_bytes(b"bad")
    path.write_text(json.dumps(doc))
    with pytest.raises((ValueError, OSError), match=reason):
        prepare(room, tmp_path / "job", "A")


def test_drafts(room: Path, tmp_path: Path) -> None:
    (room / "drafts/box.glb").unlink()
    with pytest.raises(ValueError, match="requires drafts"):
        prepare(room, tmp_path / "c", "C")
    prepare(room, tmp_path / "ablation", "C", without_drafts=True)


def test_output(tmp_path: Path) -> None:
    model = load_glb(scene_bytes(), final=True)
    del model.rows[0]["massSource"]
    data = model.encode()
    assert load_glb(data, final=True).rows[0]["massSource"] == "estimated"
    folder = tmp_path / "out"
    write_room(folder, data, seconds=12.5, log=[{"tool": "check"}], versions=[{"kept": True}])
    doc = json.loads((folder / "room.json").read_bytes())
    assert "simulated" not in doc
    assert (folder / "room.glb").read_bytes() == data
    assert doc["seconds"] == 12.5 and doc["tools"] and doc["versions"]
    nodes = {n["name"]: n for n in header(data)["nodes"]}
    for obj in doc["objects"]:
        assert obj == {"name": obj["name"], **nodes[obj["name"]]["extras"]}
    assert len(doc["objects"]) == len(load_glb(data).geometry()) == 2
    with pytest.raises(FileExistsError):
        write_room(folder, data, seconds=1, log=[], versions=[])


def test_refuse_output(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="convex"):
        write_room(tmp_path / "out", scene_bytes(collider=False), seconds=0, log=[], versions=[])
    for src, replacement in [(b'"shell"', b'"chair"'), (b'"estimated"', b'"fabricate"')]:
        with pytest.raises(ValueError):
            load_glb(scene_bytes().replace(src, replacement), final=True)
    with pytest.raises(ValueError, match="GLB"):
        load_glb(b"bad")


def test_external_resource_refused() -> None:
    import struct

    doc = json.dumps({"nodes": [{}], "images": [{"uri": "outside.jpg"}]}).encode()
    glb = struct.pack("<4sIII4s", b"glTF", 2, len(doc) + 20, len(doc), b"JSON") + doc
    with pytest.raises(ValueError, match="external GLB resource"):
        load_glb(glb)


@pytest.mark.parametrize("mark", [None, True, False, "ignore me"])
def test_origin_ignored(room: Path, tmp_path: Path, mark: object) -> None:
    path = room / "room.json"
    doc = json.loads(path.read_bytes())
    if mark is None:
        del doc["simulated"]
    else:
        doc["simulated"] = mark
    path.write_text(json.dumps(doc))
    job = prepare(room, tmp_path / "job", "C")
    assert set(json.loads((job.training / "room.json").read_bytes())) == {"frames"}
    assert len(frames(job.training)) == 4
