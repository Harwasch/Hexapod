# Hub notes

## The carrier (round 2)

The real carrier (`carrier/`, merged from claude/film-carrier) replaced round 1's stand-in box. It is 1.58 m wide, too
wide to share the box with the bays, so it parks outside along the −y wall under the −y wing and charges from a wall
coupler (DESIGN.md, "Where the carrier lives"). One function places it: `carrier()` in `hub/layout.py`, which calls
`carrier.build_carrier(scene, ..., payload="hexapods", load=2, lift="ramp")` and parents the root to the hub at
`spec.carrier_park()`. Its size, mast height, rated grade, ramp angle, energy day and robot figures are read from
`carrier/spec.py` in `hub/spec.py`, so a change there flows into the hub's tests.

## API

    from hub.model import build_hub
    root = build_hub(scene, location=(x, y, z), heading=rad, variant="container", deployed=1.0,
                     cut=False, fleet=True, site=True, docked=None, coll=None, name="Hub")

- `deployed` 0..1 runs the setup in order (`spec.STAGES`): doors, ramp, wings, mast, dish. At 1 the site kit
  (perimeter, e-stop, shelf, mat, swap cabinet, carrier coupler), the carrier and the drone appear.
- `cut=True` takes off the roof, the −y wall above 0.6 m (with the parts wall on it) and the −y wing, so the bays can be
  seen. The carrier is left out: it would stand in front of the cut.
- `docked` sets how many bays have a parked robot (all five by default).
- `hub.layout.place_robot(coll, root, name, xy, yaw, pose="parked"|"walking")` puts a robot outside, in the hub frame.
- The weathered box paint grades its dust by world height, so it assumes the hub stands on ground at z ≈ 0.

## Stills

    heavy blender -b --python tools/film/blender/hub/lookdev.py -- OUT_DIR 16 50 [turntable|cutaway|doors|all]
    heavy blender -b --python tools/film/blender/basecamp/scene_basecamp.py
    heavy blender -b ~/.cache/hex-film/blend/basecamp.blend -P tools/film/blender/urban/qa_render.py -- \
        --crop basecamp_wide --samples 32 --percent 50 --out basecamp_wide.png
