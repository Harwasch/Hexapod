# 0021 T5. Keep checked objects separate from the photo layer

A worker in `tools/live/agent` reads the existing room. Start it from `tools/live` with
`uv run python -m agent "$API/scenes/$SCENE" --local`, where `API` includes `/api/v1`.
Use `--once` for one observation window or `--outdoors` for terrain. The worker needs the
operator's `API_WRITE_TOKEN` when authentication is enabled. With `ANTHROPIC_API_KEY` set,
omitting `--local` sends fit frames and catalogue entries to the vision service. Holdouts stay local.

## Reconstruction

The worker associates v1 frames to nearby poses on each sensor clock and scales calibrated
intrinsics to the working image. Uncalibrated real sources are skipped. Only simulated sources
use the known synthetic lens. Run 1 has a frame timing hint and no exact decoded-frame identifier,
so frame association is approximate. Real intrinsics must correspond to the received resolution.

Fit support planes by area-weighted triangle sampling, axial depth unprojection and deterministic
RANSAC. Split wall panels around supported voids. Infer outdoor paths from elongated near-ground
mesh strips. A void can also be a scan gap. Segment connected geometry after removing supporting
triangles, join contacting parts, and associate colours and object detections in calibrated views.
A new visual detection without mesh needs independent rays and colour regions in two views.
The local classifier uses proportions and swatches. A symmetric footprint for unmeshed detections,
the compact body rig and class physics defaults are inferred priors. No trained human pose,
face identity or force estimator is assumed.

An observation window separates fitting from held-out renders. Geometry packets can update
tentative pose at 10 Hz and the inferred skeleton at 30 Hz where the sensor supplies that cadence.
Refresh body size per visit, clothing on motion, furniture geometry on change, close-up detail
on close views and physical properties on attributed `physics` events with `massKg` or `friction`.
The simulator refreshes individual anchors more slowly than the rate ceilings. A check evaluates
the prior and proposal on the same frames. It cannot change the source photos.

## Persistence and display

Scene-scoped class and instance revisions are append-only under the scene row lock. The class
holds an envelope, primitive, articulation and physical priors. Each instance names a class version
and keeps its UUID across moves and worker restarts. A score combines colour, shape, proximity
and an optional model suggestion. Ambiguous matches are deferred. Concurrent stale writes get 409. The API commits an accepted instance and its scene revision atomically. Only then does the
worker publish. The initial proxy is removed on rejection. During later checks the accepted object
stays visible.

The existing [v1](../live-protocol.md) state upsert and remove operations carry the ordinary
element schema. Layer strings are `agent/shell`, `agent/big`, `agent/small` and `agent/movers`.
The first evidence reference of a commit is a scene-relative immutable library path, followed by
frame IDs. Fetching that exact revision keeps history and thumbnails consistent without putting
images on the data channel. No new topics, packet fields or message kinds are required.
The web view keeps Photo and Mesh separate from Agent model and reads the same timeline.
See the [evaluation](../live-reality-measurements.md#t5--agent-model).
