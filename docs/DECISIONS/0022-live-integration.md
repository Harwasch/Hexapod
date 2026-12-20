# 0022. Use one scene clock and commit changes before scheduling photo work

Accepted for the local simulation on 2026-12-19.

## Ownership

The API assigns monotonically increasing scene versions. The migration path is
`0041 → 0042_t2 → 0042_t3 → 0042_t4 → 0042_t5`. Branch databases that already ran a
sibling revision need a fresh development database. A deployed divergent history
would require a separate migration plan.

Stop leaves the raw archive alone. A build choice and Keep improving have separate
meanings. A simulated High choice stores the decision without a paid job. During
observation, movers, checked agent instances, the room geometry and photo previews
share scene elements, clock and provenance. The observer commits the moved compound, event and live tracks together.
An unambiguous matching agent element gets its own conditional write.
Conflicts retry against the latest library evidence. A superseded move
cannot roll back the observations. The first library
reference continues to identify the original checked instance. Its visual parts
translate with the revised scene pose. A static upright fragment alone cannot
establish a person in an uncoloured scan.

## Recovery and replay

A committed move carries both geometries and references to the observations. The
worker reads those events into the in-process scheduler, also on startup. With
Keep improving enabled it leases the overlapping SPZ tiles, conditionally writes
new versions and records the event IDs. Retry can recognize work already applied.
A revision conflict preserves the newer result. Old preview URLs remain immutable.
The local correction translates points in the source volume. It cannot invent newly
visible surfaces or recover a deforming object. It currently runs inline after
the move commit and can delay the next observation.

A scrub loads one snapshot for the requested world time and optional knowledge
cutoff. The photo renderer and agent inspector share that snapshot. The transient
camera path, recent video thumbnails and mesh use local buffers. Video thumbnails
cover about one minute in the current tab. Durable history after a reload includes
only persisted evidence and calibration. Offline access to the room history still
requires the scene API or an already loaded snapshot.

## Evidence boundaries

The scan simulator projects noisy depth into metre cells and shares only identical
vertices in a packet. Consumers follow triangle indices. Spatial chunks can cross
object boundaries. The phone reports drift and partial map corrections. Camera
registration matches independent compressed bursts to a textured mesh projected
from the phone sweep. The simulated source mesh supplies images and evaluation
truth. The solve still needs approximate mount candidates and intrinsics.

The observation replay uses an authored floor and rigid box compounds as its
expected scene. The replay omits the central table and its books. A successful
chair move demonstrates correction of an existing prior. It does not establish
automatic construction of that prior from a new room. The agent infers its own
objects from unlabelled triangles and projected colour. The deterministic local
E1 test supplies a catalogue of swatches. Field acceptance still needs surveyed
cameras, a real phone scan and a separate model run.

## Reproduction

From the repository root, with the local LiveKit tools and development database
available, run the full scripted flow in an isolated room.

```sh
export HEAVY_CPUS=8 TMPDIR="$HOME/.cache/live-reality-tools/tmp/r6"
mkdir -p "$TMPDIR"
E2E_PORT=5301 heavy pnpm --filter @twin/web exec playwright test e2e/scene-product.spec.ts --workers=1
```

Set `PRODUCT_SHOTS=1` for 2× screenshots. For a movie, set `PRODUCT_MOVIE`
to an existing empty directory outside the repository in a separate 1× run.
The browser records timestamped JPEGs for variable-rate playback. The test
starts `scripts/dev-up.sh --demo`, routes the viewer to the temporary API,
signals `play`, picks High and Keep improving, verifies the versioned rebuild,
scrubs twice and shuts down the stack. The test uses the same scan frames in
the local builder and registration reference. Separate room benchmarks measure
transport and the subscribed photo worker without demo pacing.
