# Site clean-up

Run from `apps/home` with the [Creek toolchain](../creek/README.md). Blender 4.2.3 runs Cycles on the CPU. The first bake fetches the [CC0 inputs](../../../concepts/new-places/SOURCES.md#site-clean-up) and every bake verifies their hashes.

```sh
export CLEANUP_CACHE="$HOME/.cache/home-places/cleanup"
export TMPDIR="$HOME/.cache/home-places/tmp"
mkdir -p "$TMPDIR"
heavy bash scripts/places/cleanup/rebuild.sh
heavy hwpy scripts/places/cleanup/check.py models/cleanup src/places/cleanup/survey.json
```

The date keys `mar`, `jul`, `dec` select 2023, 2025 and Today. Use `dec eve --mode quick` for preview light. Evening uses the same mesh as Today. The atlas contains the lit ground, section, face charts and sixteen plant masks. The two distance ranges share vertices, UVs and lighting. Only the full view adds clusters of flowers. At close range each spike or flower head has individual geometry.

To check determinism, run the following after the first bake finishes.

```sh
export CLEANUP_OUT="$CLEANUP_CACHE/repeat"
export CLEANUP_GRID="$CLEANUP_CACHE/repeat.json"
heavy bash scripts/places/cleanup/rebuild.sh
diff -qr models/cleanup "$CLEANUP_OUT"
cmp src/places/cleanup/survey.json "$CLEANUP_GRID"
```

## Layout

The 13 × 11.96 m plot uses metres with Z up, scaled by 5/13 on the page. The same second bay of the works survives on all three dates. In 2023 the tank and pipe bridge stand in front of it. In 2025 the enclosure contains the covered stockpiles and the worker with a probe. The perimeter sampler, reclaimed brick, steel and broken concrete are outside it. The restored plot has an open well with a sample line. The retained bay uses the same brick seed in every date. The three saplings have stakes, flexible ties and mulch rings. The technician's hands, nozzle and bottle move together. The line runs from the well mouth to the back of the nozzle.

Simulate uses the restored land with the well shut. It has no site-specific collection job. The four existing jobs use the mown strip and five movable objects. The basket, cooler, instrument case, pail and chest are lit off the ground so they leave no marks after a move. The floor remains under all five. The 130 × 120 survey samples the same triangles at 10 cm centres, starting at the front edge. Heights are signed little-endian millimetres. Code 0 admits machines. Code 1 closes the perimeter and unmown ground, 2 the well and posts, and 3 the retained masonry. The obsolete bridge and tank have been removed by the date used in Simulate.

## Comparisons

The sun enters from the front left to light the remaining wall. The shadow direction in the place definition matches the horizontal components in the scene builder. Omitting this setting selects the original sun in Creek and Roadside.

From `apps/home`, compare every pre-existing place with the baseline. The last argument adds Roadside to the shared comparison list. The script builds both versions in scratch and fulfils requests from those builds.

```sh
heavy node scripts/places/shared/pixels.mjs "$CLEANUP_CACHE/pixels" e250445d7c4866c9f42d622d984bcf301707db8c roadside
```

For the animation benchmark, start this worktree's Home preview on port 5298. Run the shared script in a separate shell.

```sh
heavy taskset -c 2-5 node scripts/places/shared/timing.mjs cleanup farm farm cleanup cleanup farm
```
