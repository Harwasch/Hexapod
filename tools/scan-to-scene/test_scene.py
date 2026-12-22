"""Offline tests. Blender integration runs when the executable is on PATH."""

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from materials import decompose
from PIL import Image
from refine import loop, score


def test_overlaps_preserve_color_and_linear_roughness():
    color = (201, 91, 37)
    source = Image.new("RGB", (855, 790), color)

    def predict(tile):
        return np.asarray(tile) / 255, np.full((tile.height, tile.width, 3), 0.6)

    albedo, rough = decompose(source, predict)
    assert albedo.tobytes() == source.tobytes()
    assert rough.getextrema() == (153, 153)


def test_stop_at_first_regression(tmp_path):
    file = tmp_path / "real.png"
    Image.new("RGB", (64, 64), (128, 128, 128)).save(file)

    def evaluate(i, path):
        render = path / "render.png"
        Image.new("RGB", (64, 64), ([100, 118, 114][i],) * 3).save(render)
        return score([(file, render)], lambda a, b: np.abs(a - b).mean())

    dest = tmp_path / "check"
    best = loop(dest, 5, evaluate)
    rows = [
        json.loads(line)
        for line in (dest / "iterations.jsonl").read_text().splitlines()
    ]
    assert [v["accepted"] for v in rows] == [True, True, False]
    assert best["psnr"] == rows[1]["psnr"]
    assert (dest / "best.txt").read_text().strip() == "step-01"
    baseline = tmp_path / "baseline"
    loop(baseline, 0, evaluate)
    assert not (baseline / "best.txt").exists()
    assert len((baseline / "iterations.jsonl").read_text().splitlines()) == 1


@pytest.mark.skipif(not shutil.which("blender"), reason="requires Blender 4.2")
def test_headless_bake_and_repair(tmp_path):
    for suffix in ("", "albedo.", "roughness."):
        Image.new("RGB", (128, 128), (180, 100, 70)).save(
            tmp_path / f"tile.{suffix}png"
        )
    (tmp_path / "atlas.mtl").write_text("newmtl tile\nKd 1 1 1\nmap_Kd tile.png\n")
    # Two disconnected, front-facing patches on opposite sides of the sensor axis.
    obj = ["mtllib atlas.mtl", "usemtl tile"]
    for x in (-0.7, 0.2):
        for a, b in ((0, 0), (1, 0), (1, 1), (0, 1)):
            obj.append(f"v {x + 0.5 * a} {b - 0.5} -2")
            obj.append(f"vt {0.5 * a + (0 if x < 0 else 0.5)} {b}")
    for n in (1, 5):
        obj.append("f " + " ".join(f"{i}/{i}" for i in range(n, n + 4)))
    (tmp_path / "atlas.obj").write_text("\n".join(obj) + "\n")
    frame = {
        "transform": np.eye(4).ravel().tolist(),
        "imageWidth": 160,
        "imageHeight": 120,
        "intrinsics": [140, 0, 81, 0, 130, 57, 0, 0, 1],
    }
    (tmp_path / "cameras.json").write_text(json.dumps([frame]))

    def run(script, *args):
        subprocess.run(
            [
                "blender",
                "-b",
                "-t",
                "3",
                "--factory-startup",
                "--disable-autoexec",
                "--python-exit-code",
                "1",
                "-P",
                str(Path(__file__).with_name(script)),
                "--",
                *args,
            ],
            check=True,
        )

    run("bake.py", tmp_path / "atlas.obj", tmp_path)
    glb = tmp_path / "native.glb"
    assert glb.read_bytes()[:4] == b"glTF"
    assert b"normalTexture" in glb.read_bytes()
    assert (tmp_path / "scene.blend").stat().st_size
    for step in ("0", "1"):
        out = tmp_path / step
        out.mkdir()
        run("render.py", glb, tmp_path / "cameras.json", out, step)
        with Image.open(out / "00000.png") as image:
            assert image.size == (160, 120)
            assert len(image.getcolors(maxcolors=20000)) > 1
        assert (out / "scene.glb").stat().st_size
    if pack := shutil.which("gltfpack"):
        compressed = tmp_path / "web.glb"
        subprocess.run(
            [pack, "-i", glb, "-o", compressed, "-cc", "-tc", "-tu", "-tj", "3"],
            check=True,
        )
        data = compressed.read_bytes()
        assert b"meshopt_compression" in data and b"KHR_texture_basisu" in data
