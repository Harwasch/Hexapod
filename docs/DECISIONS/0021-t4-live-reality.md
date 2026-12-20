# T4. Keep high-rate observations separate from persistent geometry

A camera can supply frames directly at the hub or through the LiveKit worker.
The CPU renderer and both paths use the same calibrated camera model, scene
coordinates and [versioned tile interface](../live-protocol.md). No model
weights are required.

## Tracking

Cache a rendered background by tile generation, pose and intrinsics. Subtract
the median colour shift and combine colour, local contrast and axial depth
residuals. Lift connected components to the floor, classify by metric size
and aspect ratio, and triangulate centre rays from agreeing sensors. A clipped
torso can use foreground depth for range. A single remaining view can correct
lateral motion during an occlusion. New small tracks must move before being
labelled as pets.

Use gated minimum-cost assignment and a constant-velocity Kalman filter in XZ.
A swept disc stops at the floor boundary or a padded furniture box. Stationary
objects remain at rest. Observations correct the filter, while predictions
retain their source references and expire after 900 ms without evidence.

## Local rebuild

Each calibrated ray votes in 10 cm voxels by inverse projection. Suppress
mover volumes and require two sensors, three samples and 450 ms of persistence.
A visible baseline surface disappearing behind nearer depth cannot vote for
removal in that view. For a missing tile, match shaded appearance across views,
initialise a translation from the voxel intersections and refine the fit of
its compound silhouette. Keep its ID on a successful match. For an addition,
fit a new box against silhouette extents in the cameras. Commit only the
affected tile and its event in one transaction.

The [integration decision](0022-live-integration.md) adds T2 splat tiles and T3 scheduling. The local backend
stores rigid box compounds in scene elements, with Y rotation and planar
translation. A new shape starts as an axis-aligned box. This works for a
registered room with a horizontal floor at Y = 0. It does not reconstruct
deformations or arbitrary rotations. The scheduler can pass a callback to
`Reality(tiles, notify=...)` in `tools/live/change/worker.py` to receive
`ChangeSignal` (old and new bounds, kind, observation time and evidence) or
read committed events after a restart. The callback reports the detection
before persistence. The room broadcasts only committed revisions.

## Time travel

A revision's commit time controls knowledge. Its effective time controls
geometry and event validity. Postgres resolves each ID's intervals after
filtering by knowledge time, including tombstones and breaking ties by version.
A revision can restore an earlier interval without overwriting subsequent
observations. Event corrections form a single chain per event. The browser
keeps ingesting live state while a separate set of layer instances renders the
selected snapshot. The replay is durable for versioned elements, events and
calibration. Raw camera paths and scan mesh packets use a bounded tab-local
journal. Video replay uses one minute of in-memory thumbnails at 2 Hz. Empty
history for those streams is displayed blank. Photo and Agent model are the
run-1 plug-in stubs on this branch.

## Reproduction

Use a private directory under the track's TMPDIR and port 5284. In
`tools/live`, start the simulated scene with the following commands.

```sh
export E2E_PORT=5284
export LIVE_STATE="$TMPDIR/t4-room"
scripts/dev-up.sh --reality
```

Open the scene view with the printed API origin and scene ID. Run
`touch "$LIVE_STATE/play"` to begin, and `scripts/dev-down.sh` to stop.
The Playwright test does the setup and API routing automatically.

For an existing calibrated scene with box tiles, run
`uv run python -m change "$SCENE_URL"` in `tools/live`, where the URL ends
in `/api/v1/scenes/<id>`. Use the existing server-side write credential if
required. The worker expects centred 16:9 calibration and uses the latest
clock-aligned frame stamp and recent pose/depth packets. Video and the
frame clock arrive on separate channels, so decoded timestamps are approximate.
The timed test uses the original hub frames and timestamps before preview
encoding. It never passes trajectory data to the tracker.
