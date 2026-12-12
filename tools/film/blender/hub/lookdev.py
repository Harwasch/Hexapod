"""Low-fidelity look-dev stills of the Hub on the CPU: a packed/deployed turntable sheet, a
cutaway into the bays, and a view in through the open doors.

    heavy blender -b --python tools/film/blender/hub/lookdev.py -- OUT_DIR [samples] [percent]

Cheap on purpose (Harrison, 2026-12-11): 16-32 samples, OIDN, half-size frames, robot/stage.py's
sky and straw ground; the film's own world comes in the base-camp scene.
"""

from __future__ import annotations

import math
import os
import sys
import time

import bpy

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from robot import stage

from hub import model


def _setup(samples: int, percent: int):
    scene = stage.reset()
    stage.render_settings(scene, width=1920 * percent // 100, height=1080 * percent // 100, samples=samples)
    scene.cycles.adaptive_threshold = 0.05
    stage.ground(scene, size=80.0)
    return scene


def _hubs(scene):
    model.build_hub(scene, (0, 0, 0), 0.0, deployed=0.0, fleet=False, site=False, name="Hub_packed")
    model.build_hub(scene, (0, 0, 0), 0.0, deployed=1.0, name="Hub_deployed")
    return bpy.data.collections["Hub_packed"], bpy.data.collections["Hub_deployed"]



def turntable(out: str, samples: int, percent: int) -> str:
    scene = _setup(samples, percent)
    sun = stage.sky(scene, 24, 200, strength=0.9, sun_strength=3.8, warm=0.35)
    hidden = {ob.name for ob in bpy.data.objects if ob.hide_render}
    packed, deployed = _hubs(scene)
    hidden |= {ob.name for ob in bpy.data.objects if ob.hide_render}
    paths = []
    views = (35, 125, 215, 305)
    for state, col, other in (("packed", packed, deployed), ("deployed", deployed, packed)):
        for ob in other.objects:
            ob.hide_render = True
        for ob in col.objects:
            ob.hide_render = ob.name in hidden
        for k, az in enumerate(views):
            a = math.radians(az)
            r = 15.5
            cam = stage.camera(scene, f"tt_{state}_{k}", (r * math.cos(a), r * math.sin(a), 4.2), (0.4, 0, 1.6), 35)
            sun.rotation_euler.z = math.radians(200 + 90)
            t0 = time.monotonic()
            paths.append(stage.render_still(scene, cam, os.path.join(out, f"tt_{state}_{k}.png")))
            print(f"[hub] {state} view {k} in {time.monotonic() - t0:.0f} s")
    return stage.contact_sheet(paths, 4, os.path.join(out, "hub_turntable_sheet.png"))


def cutaway(out: str, samples: int, percent: int) -> list[str]:
    scene = _setup(samples, percent)
    stage.sky(scene, 35, 240, strength=0.9, sun_strength=3.0, warm=0.2)
    model.build_hub(scene, (0, 0, 0), 0.0, deployed=1.0, cut=True, site=False, name="Hub_cut")
    # The roof is off: a soft fill so the bays read like the lit interior they are.
    light = bpy.data.lights.new("cut_fill", "AREA")
    light.size, light.energy = 6.0, 900.0
    ob = bpy.data.objects.new("cut_fill", light)
    ob.location = (0, 0, 6.5)
    scene.collection.objects.link(ob)
    paths = []
    cam = stage.camera(scene, "cutaway", (0.9, -6.4, 4.6), (0.2, 0.55, 0.6), 30)
    paths.append(stage.render_still(scene, cam, os.path.join(out, "hub_cutaway_bays.png")))
    return paths


def doors(out: str, samples: int, percent: int) -> str:
    scene = _setup(samples, percent)
    stage.sky(scene, 14, 160, strength=0.8, sun_strength=3.5, warm=0.55)
    model.build_hub(scene, (0, 0, 0), 0.0, deployed=1.0, name="Hub_doors")
    cam = stage.camera(scene, "doors", (7.6, 2.9, 1.5), (0.0, 0.45, 0.85), 30)
    return stage.render_still(scene, cam, os.path.join(out, "hub_open_doors.png"))


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    out = argv[0] if argv else os.path.expanduser("~/.cache/hex-film/hub-lookdev")
    samples = int(argv[1]) if len(argv) > 1 else 16
    percent = int(argv[2]) if len(argv) > 2 else 50
    which = argv[3] if len(argv) > 3 else "all"
    if which in ("all", "turntable"):
        turntable(out, samples, percent)
    if which in ("all", "cutaway"):
        cutaway(out, samples, percent)
    if which in ("all", "doors"):
        doors(out, samples, percent)


if __name__ == "__main__":
    main()
