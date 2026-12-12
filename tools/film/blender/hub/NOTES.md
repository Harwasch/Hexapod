# Hub notes

## Swapping in the real carrier (after claude/film-carrier merges)

The carrier is a stand-in box, `carrier_STANDIN` (2.0 × 1.2 × 1.5 m), built in one place: `carrier()` in
`hub/layout.py`. To swap in the real one:

1. In `carrier()`, replace `_standin_box(...)` with the carrier package's builder, for example
   `root = carrier.build_carrier(scene, location=(0, 0, 0), heading=0.0, payload=...)`. Then attach the root it
   returns with `_attach(root, hub_root, mid, yaw=0.0, pitch=theta)`, as the stand-in is attached now. The maths that
   puts it part way up the ramp (`mid`, `theta`) stays as it is. `_attach` expects the carrier's origin on the ground
   under its middle, nose along +x; if the real model's origin is elsewhere, offset it there.
2. Replace `CARRIER_SIZE` and `CARRIER_MAX_RAMP_DEG` in `hub/spec.py` with the values from `carrier/spec.py`. The
   tests then check the real carrier against the lane, the door, the ramp width and the ramp angle.
3. `carrier()` takes the hub's collection, not the scene. Pass `bpy.context.scene` to `build_carrier` if it needs one.
4. Delete `_standin_box` and the `HUB_standin` material.

Nothing else refers to the stand-in. The base-camp still gets the carrier through `build_hub(fleet=True)`.

## API

    from hub.model import build_hub
    root = build_hub(scene, location=(x, y, z), heading=rad, variant="container", deployed=1.0,
                     cut=False, fleet=True, site=True, docked=None, coll=None, name="Hub")

- `deployed` 0..1 runs the setup in order (`spec.STAGES`): doors, ramp, wings, mast, dish. At 1 the site kit
  (perimeter, e-stop, shelf, mat, swap cabinet) and the carrier and drone appear.
- `cut=True` takes off the roof, the −y wall above 0.6 m and the −y wing, so the bays can be seen.
- `docked` sets how many bays have a parked robot (all five by default).
- `hub.layout.place_robot(coll, root, name, xy, yaw, pose="parked"|"walking")` puts a robot outside, in the hub frame.

## Stills

    heavy blender -b --python tools/film/blender/hub/lookdev.py -- OUT_DIR 16 50 [turntable|cutaway|doors|all]
    heavy blender -b --python tools/film/blender/basecamp/scene_basecamp.py
    heavy blender -b ~/.cache/hex-film/blend/basecamp.blend -P tools/film/blender/urban/qa_render.py -- \
        --crop basecamp_wide --samples 32 --percent 50 --out basecamp_wide.png
