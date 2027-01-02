# Roadside

Use the same tools and versions as the [creek](../creek/README.md) from `apps/home`. The two places use the same seeded surface builder, sampling, vegetation primitives, field crew, Cycles lighting, atlas packer, export, grid encoding and geometry checks in [shared](../shared/).

```sh
export ROADSIDE_CACHE="$HOME/.cache/home-places/road"
export TMPDIR="$HOME/.cache/home-places/tmp"
mkdir -p "$TMPDIR"
heavy bash scripts/places/roadside/rebuild.sh
heavy hwpy scripts/places/roadside/check.py models/roadside
```

The builder downloads the [CC0 inputs](../../../concepts/new-places/SOURCES.md) on first use. Run one bake at a time. Pass dates such as `dec eve` and `--mode quick` for smaller lighting previews. Today and evening share geometry. To check repeatability, run a second full bake into scratch and compare the files.

```sh
export ROADSIDE_OUT="$ROADSIDE_CACHE/repeat"
export ROADSIDE_GRID="$ROADSIDE_CACHE/repeat-survey.json"
heavy bash scripts/places/roadside/rebuild.sh
diff -qr models/roadside "$ROADSIDE_OUT"
cmp src/places/roadside/survey.json "$ROADSIDE_GRID"
```

## Survey and equipment

The grid has 130 × 120 cells at 10 cm intervals. It samples the same triangle split as the rendered terrain. Heights in the file are signed little-endian millimetres. Runtime positions and heights use the page scale of 5/13. Row 0 is the asphalt cut. The codes are 0 for open, 1 for the highway and rail, 2 for slopes steeper than a 32% grade, 3 for the boundary and fence and 4 for the oak trunks and drainage works.

The 24 pieces of litter have individual indices. Pass a complete set of one-based indices to `Place.W.sim.restore(parts, completed)` to replace each collected piece with its native planting. An empty set resets the scene. Each simultaneous trial needs its own mutable parts array. The five movable objects are a collection bin, tool case, cone, pail and log. The `barrier` log sits across the span between the start and the drain, leaving about 80 cm between it and the closed shoulder. The open ground behind it is wider. Two workers and the maintenance truck appear in July. Today has one worker on a light round and swallowtails above the flowers. Simulate has no truck or crew. The litter and equipment can move without leaving fixed shadows.
