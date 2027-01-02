"""Assemble the scene, light in Blender, then pack the GPU streams and opaque atlas."""

import argparse
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.sparse import coo_matrix

from .atlas import H, W, atlas, twig_uv
from .exporter import export, normals
from .geometry import Model


@dataclass(frozen=True)
class Scene:
    populate: Callable
    create: Callable
    dirt: Callable
    silhouettes: Callable
    movable: tuple[str, ...]
    wakes: Callable | None = None
    pavement: Callable | None = None
    finish: Callable | None = None
    sun: tuple[float, float] | None = None


def bake(m, folder, time, mode, scene):
    p = np.asarray(m.verts)
    ground = np.asarray(m.parts["rug"])
    first = min(m.parts["stones"][0])
    faces = np.concatenate(
        [v for k, v in m.parts.items() if k not in ("rug", "section", "water")]
    )
    f = faces - first
    loose = np.zeros(len(p), bool)
    if time == "sim":
        for key, tri in m.parts.items():
            if key in scene.movable or key.startswith(("native_", "weed_", "litter_")):
                loose[np.asarray(tri)] = True
        p[loose, 2] -= 5
        p[loose, 0] += 18
    uv, mask = twig_uv(m)
    local = uv[first:]
    tile = np.floor(local[:, 0] / 8) % 16
    coords = (local % 8 - 1) / 6
    coords += np.c_[tile % 4, tile // 4]
    scene.silhouettes().save(folder / "mask.png")
    np.savez(
        folder / "geometry",
        coords=coords / 4,
        mask=mask[first:],
        land=p[: ground.max() + 1],
        bed=ground,
        v=p[first:],
        f=f,
    )
    blender = os.getenv(
        "BLENDER", "/home/harrison/hw-tools/blender-4.2.3-linux-x64/blender"
    )
    log = folder / (time + ".log")
    with log.open("w") as out:
        subprocess.run(
            [
                blender,
                "-b",
                "-t",
                "4",
                "--factory-startup",
                "--python-exit-code",
                "1",
                "-P",
                Path(__file__).with_name("light.py"),
                "--",
                folder,
                time,
                mode,
                *map(str, scene.sun or ()),
            ],
            stdout=out,
            stderr=subprocess.STDOUT,
            check=True,
        )
    light = np.load(folder / "light.npy")
    # Filter within each object along edges. Samples on the tip of a blade do
    # not cross to a neighbouring island or a surface hidden behind it.
    i, j = f.ravel(), np.roll(f, 1, axis=1).ravel()
    graph = coo_matrix(
        (np.ones(i.size), (i, j)), shape=(len(light), len(light))
    ).tocsr()
    graph = graph + graph.T
    avg = graph @ light / np.maximum(graph.sum(axis=1).A, 1)
    light = 0.62 * light + 0.38 * avg
    print("light percentiles", np.percentile(light, [10, 50, 90]))
    shade = np.ones_like(p)
    # A thin leaf passes skylight from the other side. Keep a little of
    # that light on back-facing normals instead of baking black silhouettes.
    shade[first:] = np.sqrt(
        ([0.24, 0.26, 0.34] if time == "eve" else [0.39, 0.4, 0.36]) + light * 1.28
    )
    shade[loose] = np.maximum(shade[loose], 0.82)
    shade[mask] = np.sqrt(
        light[mask[first:]] * 0.72
        + ([0.37, 0.34, 0.39] if time == "eve" else [0.73, 0.71, 0.64])
    )
    if time in ("dec", "sim"):
        # Slightly stronger warm key on leaf tips facing the sun.
        for start, rows, cols, mat, _ in m.charts:
            if mat in ("leaf", "twig"):
                sl = slice(start, start + rows * cols)
                key = np.clip(
                    light[sl.start - first : sl.stop - first].mean(axis=1), 0, 1
                )
                shade[sl] *= 1 + (0.61 + key[:, None]) * np.array([0.35, 0.283, 0.123])
    ground = np.asarray(
        Image.open(folder / "ground.png").convert("RGB").resize((W, H)), float
    )[::-1]
    return np.sqrt(0.098 + ground / (255 * 0.46)), shade


def build(folder, out, date, mode, scene):
    m = Model()
    scene.populate(m, "dec" if date == "eve" else date)
    print("lighting", date, len(m.verts), flush=True)
    light, shade = bake(m, folder, date, mode, scene)
    uv, pic = atlas(
        m,
        folder,
        date,
        light,
        shade,
        scene.dirt,
        scene.silhouettes,
        scene.wakes,
        scene.pavement,
        scene.finish,
    )
    if date != "eve":
        export(m, out / (date + ".mesh"), uv)
    name = out / (date + "-2048.webp")
    for q in (66, 57, 47, 38, 30):
        pic.save(name, quality=q, method=4)
        if name.stat().st_size < 695000:
            break
    print(name.name, name.stat().st_size, "bytes at quality", q, flush=True)


def main(scene):
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("dates", nargs="*")
    parser.add_argument("--mode", choices=["quick", "final"], default="final")
    args = parser.parse_args()
    args.folder = args.folder.resolve()
    args.out.mkdir(exist_ok=True, parents=True)
    for date in args.dates or ("mar", "jul", "dec", "eve", "sim"):
        build(args.folder, args.out, date, args.mode, scene)
    gear = scene.create()
    export(gear, args.out / "gear.mesh", normals=normals(gear))
