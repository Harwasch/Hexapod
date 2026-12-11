"""The hillside world for the film, built headless with bpy: terrain, sky, grass, oaks, broom.

    from world import build_world
    parts = build_world(world_data, timeline, assets_dir)

Each part lives in its own module; data.py reads the timeline exporter's JSON (or the stand-in).
"""

from __future__ import annotations

from pathlib import Path

import bpy

from . import albedo, broom, fielddetail, grass, lod, oaks, scatter, sky, terrain
from .data import Timeline, World, load_timeline, load_world
from .nodes import collection

__all__ = ["build_world", "load_timeline", "load_world", "set_pulled"]

set_pulled = broom.set_pulled


def build_world(
    world: World, tl: Timeline, assets: Path, haze: bool = True, step: int = 1
) -> dict:
    root = collection("world")
    src = collection("world_sources", linked=False)
    samples = lod.camera_samples(tl.frames, step=step)
    print(
        f"[world] {len(samples)} camera samples, standin world={world.standin} timeline={tl.standin}"
    )
    parts: dict = {}
    parts.update(sky.build(tl, collection("sky", root)))
    walk = fielddetail.walk_map(world, tl)
    maps = albedo.load(world.albedo, assets)
    parts["terrain"] = terrain.build(
        world, samples, assets, collection("terrain", root), walk, maps
    )
    tuft_src = collection("grass_tufts", src)
    parts["grass"] = grass.build(
        parts["terrain"], samples, collection("grass", root), tuft_src, walk, maps
    )
    parts["oaks"] = oaks.build(world, samples, assets, collection("oaks", root), src)
    parts["scatter"] = scatter.build(
        world, world.terrain.sample, collection("scatter", root), src
    )
    parts["broom"] = broom.build(world, tl, collection("broom", root), src)
    grass.set_input(parts["grass"], "Clearings", parts["broom"].pop("_clearings"))
    # The ranch layout the infestation followed; props.build places the road and fence from it.
    parts["layout"] = parts["broom"].pop("_layout")
    parts["broom_infestation"] = parts["broom"].pop("_infestation")
    parts["forbs"] = parts["broom"].pop("_forbs")
    for p in tl.pulls:
        plant = parts["broom"].get(p["plant"])
        if plant is not None and p["lift"] > 0:
            set_pulled(plant, p["lift"])
    if haze:
        print(
            f"[world] aerial perspective in {sky.apply_aerial(tl, bpy.data.materials)} materials"
        )
    bpy.context.view_layer.update()
    return parts
