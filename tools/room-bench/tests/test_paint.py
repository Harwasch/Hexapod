import io
import json
import sys
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest
from agent.rendering import render
from conftest import scene_bytes
from noisy import noisy, perturb_training
from paint_scene import TEST, TRAIN, painted, photo
from PIL import Image
from test_fit import example

from room_bench import __main__ as cli
from room_bench.inputs import prepare
from room_bench.model import header, load_glb
from room_bench.paint import focused, paint, sample, unseen, unwrap, visibility
from room_bench.scores import distance, training_scores


@pytest.mark.parametrize("case", ["crate", "table"])
def test_new_views(case: str) -> None:
    fitted, baked, report = painted(case)
    # Only now generate reference JPEGs from two additional camera positions.
    assert set(TRAIN).isdisjoint(TEST)
    cameras = [photo(case, eye, f"evaluation-{i}") for i, eye in enumerate(TEST)]
    cameras = noisy(cameras, 6300)
    metric = distance()
    before, after = [training_scores(data, cameras, metric) for data in (fitted, baked)]
    print(case, "paint", report, "new views", before, "->", after)
    assert report["used"] == len(TRAIN)
    assert report["gainRange"] == pytest.approx([0.8, 1.25], abs=0.04)
    assert after["psnr"] > before["psnr"] and after["lpips"] < before["lpips"]
    original, output = load_glb(fitted, final=True), load_glb(baked, final=True)
    assert original.rows == output.rows
    assert np.array_equal(original.meshes["hull"].vertices, output.meshes["hull"].vertices)
    assert np.array_equal(original.meshes["target"].triangles, output.meshes["target"].triangles)
    # Also measure on just the object so the floor and sky cannot hide a bad bake.
    for f in cameras:
        errors = []
        for model in (original, output):
            rgb, depth = render([model.geometry()[1]], f)
            errors.append(float(np.abs(rgb.astype(float) - f.image)[depth > 0].mean()))
        print(case, f.ref, "target MAE / 255", errors)
        assert errors[1] < errors[0] / 2


def test_visibility_and_fill() -> None:
    data, cameras, _ = example("half", displaced=False)
    cameras = noisy(cameras, 6400)
    # Remove the depth clue about the panel. The scene z-buffer must still hide it.
    camera = replace(cameras[0], depth=np.full_like(cameras[0].depth, 1650))
    model = load_glb(data)
    atlas = unwrap(model.meshes["target"], 128)
    observations = sample(atlas, visibility(model, "target"), camera)
    assert len(observations.index) > 0
    assert np.all(atlas.points[observations.index, 0] < 0)
    baked, report = paint(data, [camera], "target", size=128)
    mask = np.asarray(Image.open(io.BytesIO(unseen(baked, "target"))))
    assert set(np.unique(mask)) == {0, 255}
    actual = np.count_nonzero(mask) / report["surfaceTexels"]
    assert actual == report["unseen"] and 0.8 < actual < 1
    node = next(n for n in header(baked)["nodes"] if n["name"] == "target")
    assert node["extras"]["unseen"]["share"] == actual
    texture = load_glb(baked).geometry()[1].texture
    assert texture.shape == (*mask.shape, 3)
    # Even the unseen side is filled from the warm crate, never the blue panel.
    assert np.all(texture[mask > 0, 0] > texture[mask > 0, 2])


def test_focus_angle_and_depth() -> None:
    data, _, _ = example("crate", displaced=False)
    model = load_glb(data)
    atlas = unwrap(model.meshes["target"], 128)
    scene = visibility(model, "target")
    frame = photo("crate", (2.8, 0.65, 0.0), "side")
    frame = noisy([frame], 6401)[0]
    obs = sample(atlas, scene, frame)
    assert len(obs.index) > 0
    # Top is in frame but too oblique, and the opposite face is hidden.
    assert np.all(atlas.normals[obs.index, 0] > 0.99)
    blurred = replace(frame, image=cv2.GaussianBlur(frame.image, (0, 0), 3))
    assert not len(sample(atlas, scene, blurred).index)
    mismatched = replace(frame, depth=np.full_like(frame.depth, 500))
    assert not len(sample(atlas, scene, mismatched).index)
    # One locally blurred region must not inherit focus from a sharp neighbour.
    pattern = np.zeros((96, 192, 3), np.uint8)
    pattern[:, ::12] = 255
    pattern[:, 96:] = cv2.GaussianBlur(pattern[:, 96:], (0, 0), 2.0)
    sharp = focused(pattern, np.ones(pattern.shape[:2], bool))
    assert sharp[:, 20:76].all() and not sharp[:, 116:172].any()


def test_refusals() -> None:
    data, cameras, _ = example("crate")
    cameras = noisy(cameras, 6402)
    for name in ("unknown", "hull", "shell"):
        with pytest.raises(ValueError, match="named object"):
            paint(data, cameras, name, size=64)
    with pytest.raises(ValueError, match="training"):
        paint(data, [], "target")
    with pytest.raises(ValueError, match="simulated"):
        paint(data, [replace(cameras[0], simulated=False)], "target", size=64)
    with pytest.raises(ValueError, match="no sharp"):
        paint(data, [replace(cameras[0], image=np.zeros_like(cameras[0].image))], "target", size=64)


def test_command(
    room: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    job = prepare(room, tmp_path / "job", "C")
    perturb_training(job.training)
    monkeypatch.chdir(job.work)
    monkeypatch.setattr(cli, "TRAINING", job.training)
    monkeypatch.setattr(sys, "argv", ["room-bench", "paint", "box"])
    monkeypatch.setenv("ROOM_ROUTE", "A")
    with pytest.raises(SystemExit):
        cli.main()
    monkeypatch.setenv("ROOM_ROUTE", "C")
    original = scene_bytes()
    Path("room.glb").write_bytes(original)
    assert cli.main() == 0
    report = json.loads(capsys.readouterr().out)
    output = Path(report["output"])
    baked = output.read_bytes()
    assert report["used"] > 0 and unseen(baked, "box").startswith(b"\x89PNG")
    assert cli.main() == 1
    assert "exists" in json.loads(capsys.readouterr().out)["error"]
    assert output.read_bytes() == baked and Path("room.glb").read_bytes() == original
    win, refused = [json.loads(s) for s in Path("tools.jsonl").read_text().splitlines()]
    assert win["tool"] == "paint" and win["result"]["unseen"] == report["unseen"]
    assert set(win["before"]) == set(win["after"]) == {"psnr", "lpips", "depthMm"}
    assert refused["error"] and refused["before"] == refused["after"]


def test_visibility_across_coplanar_triangles() -> None:
    data, _, _ = example("crate", displaced=False)
    model = load_glb(data)
    atlas = unwrap(model.meshes["target"], 128)
    camera = photo("crate", (0.0, 0.0, 2.7), "front")
    camera = noisy([camera], 6403)[0]
    initial = sample(atlas, visibility(model, "target"), camera)
    assert len(initial.index) > 0
    for _ in range(4):
        model.meshes["target"] = model.meshes["target"].subdivide()
    dense = sample(atlas, visibility(model, "target"), camera)
    # The same plane occludes exactly the same texels after subdivision.
    assert np.array_equal(initial.index, dense.index)
