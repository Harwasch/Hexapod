# Camera estimates for moved objects

[ADR 0025](DECISIONS/0025-live-object-poses.md) defines the object and event
formats. This feature defaults to off. It requires a committed agent model,
a measured or fitted floor and the [people detector](live-people.md).

Set `LIVE_MOVED` on the API. The values are `off`, `owner` (founder places)
and `on` (places with a known owner). Other values disable the feature.
The place also needs owner consent and must pass the API's `LIVE_PEOPLE`
scope. The uncached sensor roster supplies `X-Live-Moved`, and on a grant
supplies `X-Live-Moved-Model` and `X-Live-Moved-Consent`. The change worker
needs both positive grants and both positive version numbers. A missing
model, revoked grant or failed refresh drops its comparison buffers.
There is no worker switch, separate model download or schema migration.

Select a modeled object in Simulator to see its age on the scene clock.
An uncertain estimate stays put with an old label. The Events list links
to the observation time. A new owner edit or rebuilt element retires the
estimate. New observations start from the new baseline. Turning the agent
off retires live rows without purging history. The raw scan stays as captured.

## Measurement

The worker compares only clear views from the same fixed registration. It
keeps a recent background, first clear arrival and settled sample in memory.
The occupied source provides colors. Pixels newly occupied in the settled
view must previously have been empty of that object. The projected compound
must also lose occupancy at the source. A repeated clear view can confirm
an unchanged pose. The solver fits part silhouettes over X, Z and yaw at
the original floor contact height, compensating for lens distortion. It
abstains on clipped, symmetric, ambiguous or poorly matched silhouettes.

Run in `tools/live` with the existing Nano cache and web dependencies installed.

- `uv run python -m sim.moved` renders development seats and benches.
  All 20 correct center/key matches gave a single smoothed confidence
  estimate of 21/22 with a uniform prior. This is preliminary simulation
  calibration. The largest development center and absolute wrapped angle
  errors were 0.81 cm and 0.62°. Motion needs more than 3.5 cm or 0.10 rad.
- `uv run python -m sim.moved_holdout` runs the frozen evaluation. The split
  uses different room dimensions, camera poses, intrinsics, object sizes,
  colors and poses from development. It uses the same procedural families.
  Four trials turn in place, four translate 13 cm, and twelve combine motion
  and rotation. There is a stationary shelf candidate. Each trial starts
  with warm CPU detection credit and one 640 × 360 camera sampled at 2 Hz.
  A local pipe delivers serialized worker deltas to the web scene store
  with fixture revision metadata. Latency includes the settling window and
  processing through store receipt. It excludes video transport, database,
  production room latency and screen rendering.

The frozen run scored **20/20** within 5 s and 5.08 cm with zero abstentions.
Median / maximum latency was 1.204 / 1.219 s, center error 0.30 / 0.80 cm
and absolute wrapped yaw error 0.23 / 0.72°. The same inputs without objects
produced zero object operations. One simulated day produced zero false moves
with 24 upserts. That day samples 12 seconds per hour at 2 Hz, alternating
people traffic, occlusion, exposure changes and model rebuilds. Quiet gaps
advance the scene clock without inference.

Keep disabled pending review and real-camera validation. The split does
not establish performance on textured or similarly colored furniture,
inaccurate model parts, shadows, hidden feet, multiple simultaneous moves,
camera drift, IR changes, compression, detector misses or sustained CPU
debt. An object already displaced on cold start can lack a usable before
view. A person present for much of the day can prevent comparisons.
