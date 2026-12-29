# Draw this view

## Cameras and replay

`tools/live/draw/contract.py` is the adapter boundary. `Camera.c2w` maps OpenCV local axes
(right, down, forward) to Y-up place metres. `project` and `unproject` exchange XYZ and
(u, v, planar Z in metres). Pixel centres start at (0.5, 0.5). A centred 1280×720 camera has
(cx, cy) = (640, 360). Multiply normalized keyframe intrinsics by the image dimensions.
For OpenCV calibrations add 0.5 to each principal coordinate **before** resizing.

The API's `camera.pose` is the stage's OpenGL camera-to-place [x, y, z, qx, qy, qz, qw].
Use `Camera.from_pose7(pose, width=..., height=..., fx=..., fy=..., cx=..., cy=...)` and
`to_pose7()`. `to_atlas("rub" | "rdf")` returns (position, XYZW quaternion). RUB flips local
Y and Z. World coordinates stay fixed. The overlay uses the returned job camera.

`DrawBundle(target, photos, instant, skipped, guide, mesh)` validates on construction and
before `save(folder)`. `DrawBundle.load(folder)` replays the private JSON and numeric NPZ
files. Context is ordered and shares one grid. RGB is uint8, planar depth float32 with
zero unknown. `captured_at = instant + offset_ms` in UTC Unix milliseconds, including
scan frames. Only a single depth scale and exposure gain per photo may be applied.
Pixels and depths already include these recorded factors. Never compare live images to
the scan to find changes, select content crops, mask objects or people, or tune by room.

`guide` is the optional target render. With a textured `register.mesh.Mesh`,
`bundle.render(camera)` also returns RGB, depth and float32 coverage [0, 1] along a path.
Missing mesh raises unbilled `no_guide`. Adapters expose `name`, `max_photos`,
`estimate_usd(bundle)` and async `draw(bundle)` returning `Picture` or raising `DrawError`.
Send only anonymous model inputs. Keep identifiers, capture times, repository references,
names, metadata and original image headers out of provider requests.

For `Atlas(job.id, job.deadline)`, enable account purging and set `WORLDLABS_API_KEY` on the worker. Set `ATLAS_USD_PER_PICTURE` there to the current rate card's credits for one 1280×720 RGB view divided by 1,000. Atlas requires both a key and a positive price.

## HTTP

Under `/api/v1/scenes/{scene_id}/draw`, `DRAW_VIEW=off` (default) gives 404.
`owner` admits the founder's sign-in or operator on founder places. Set `DRAW_MODELS`
(comma-separated `atlas,worldverse`, initially empty), `DRAW_REQUEST_CAP_CENTS` and
`DRAW_DAILY_CAP_CENTS` (both initially zero). The generated types define the JSON fields.

- `GET /status` returns models, USD limits, UTC reset and placed sensors.
  `POST` at the root takes `camera`, `model`, optional `hiddenSensorId` and UUID
  `idempotencyKey`. A retry returns the same job (202). A different body conflicts.
- `GET /jobs` lists newest first. `GET /jobs/{draw_id}` polls one. Append `/score`
  for PUT with `score` good, bad or null. Fetch `pictureUrl` and `realPhotoUrl` with
  the owner's authorization. Soft deletion hides them. Place purge removes rows and blobs.

## Room worker

Only the live service bearer can POST these operations. `/claim` returns null or
`{lease, job}`. Include the lease on every subsequent POST under `/jobs/{draw_id}`.

1. Collect around `job.instant`. Withhold the hidden sensor entirely. POST `/progress`
   with stage `preparing`, including signed `realPhotoOffsetMs` only for a hidden sensor.
   Use the returned camera. The server resolves the calibration at capture time and
   scales its pinhole to 1280×720. Rectify the held photo onto that same grid.
2. POST `/progress` with stage `drawing`, `skipped` and `estimateUsd`. Only a successful
   transition authorizes one call within `reservedUsd` and `deadline`. Never retry a
   paid call on an ambiguous reply. Stage `saving` is optional.
3. POST `/finish` with base64 PNG/JPEG `picture`, matching `realPhoto` if hidden,
   `modelVersion`, `seconds` and `costUsd`. Or POST `/fail` with `errorCode`, `billed`
   and optional known cost.

Enqueue reserves the request ceiling against all places in one locked transaction.
Start paid work on that UTC day. Settlement rounds up to microdollars. Unbilled failure
releases the debit. Unknown billed cost or timeout retains it. `DRAW_TIMEOUT_SECONDS`
defaults to 600 from enqueue. Reads, claims and the retention sweep expire lost jobs.

## Core worker and capture policy

The supervisor starts `python -m draw <scene URL>` for a draw-enabled owner's active
room so it has frames from before a click. The API marks these rooms in the live
service's discovery response. A queued job also wakes the supervisor without sensor
presence. In that case only the draw process starts. The model modules load on
demand via `draw.atlas.Atlas()` and `draw.worldverse.WorldVerse()`. For a local API,
`--simulate` labels the result Simulated, uses unknown depth for RGB-only feeds and
makes no model calls.

The common instant is the server's enqueue millisecond. The receiver uses sender
timestamps and the lowest round-trip ping sample under one second to remove clock
skew. Video metadata or the existing frame pairing supplies the sender timestamp.
Fixed cameras can use the frame notice. A moving camera needs a matched frame and
its own pose packet at the same sender millisecond. An unplaced session estimate
cannot stand in for a tracked pose. The worker never runs moving registration.

The decoded ring holds up to five seconds and 192 MiB of RGB and depth across the
room. Under pressure it thins closely spaced frames in the densest history. Collection
waits through the positive side of a ±1 s window, one Idle publishing period. It takes
the nearest sharp frame, earlier on ties, using the live builder's Laplacian variance
cutoff of 12. Disconnection clears the ring. A collected job keeps its snapshot.
Only a registered calibration valid at that frame applies. A same-aspect resize
scales the lens after converting the principal point to half-pixel centres.
An incompatible grid yields `aspect_mismatch`, a missing tracked pose `no_pose`.

The worker sets the held frame aside before building context. It removes the sensor
from both the live roster used for ranking and the scan evidence used for photos and
geometry. Only the job record lists the hidden skip. Other skips concern live frames
alone. The worker sends the held frame's `calibrationVersion` and, for a moving
sensor, its `trackedPose` at preparation. The API checks the version at capture.
The returned pinhole governs both the target and the lossless real-photo PNG.

## Geometric selection and depth

The scan window is the newest 128 visible keyframes after exclusion, following
`place_frames`. The target guide uses the placed coarse photo meshes, otherwise the
fused triangle chunks. Colourless chunks take the nearest scan RGB-D sample per face.
The renderer returns RGB, planar Z and binary opacity. Without a mesh the worker
z-buffers scan depth samples for selection and leaves the guide absent.

The worker samples the target on a 160×90 grid, projects visible surface points into
each camera and tests occlusion against the scan geometry. The depth allowance is
one sample footprint at that distance for slanted surfaces. Live depth never enters
this calculation. Each source gets half the slots, live gets an odd slot, and unused
slots pass to the other source. Live goes first. Greedy selection maximizes newly
covered points, then total coverage, sharpness and viewpoint diversity. Remaining
live cameras get `over_limit`. Scan frames therefore favor gaps in live coverage.

Each context image uses a 640×360 pinhole, its own scaled intrinsics and a single
inverse warp for radial k1 and k2. Depth uses nearest samples to preserve edges.
Exposure gain stays at 1 to preserve the scene's lighting, including the held photo.
Scan depth uses stored millimetres converted to metres, filling unknowns from the
mesh where available. Measured live depth takes precedence. These scales are 1
after unit conversion.

For RGB-only live photos the worker sends a fresh anonymous JPEG through the existing
live GPU lease to DA3METRIC-LARGE. The dense option returns native raw samples only.
`depth_scale` is the mean placed focal length at that grid divided by 300. We use the
metric model's own conversion because fitting to the scan could bias the scale when
the room changes. Every sample receives the same factor. There is no residual test,
pixel rejection or photo rejection based on depth agreement.

## Recovery and offline proof

The worker posts a lease heartbeat every five seconds. After 30 seconds without
one, a new claim may replace an abandoned collecting lease, including preparation.
An authorized draw can never be reclaimed. Owner POST `/jobs/{draw_id}/cancel`
ends an active job with `failed` and `cancelled`. The next lease check stops local
work. Cancellation releases the reservation before authorization and retains it
afterwards because an external call may already be running.

From `tools/live`, run `heavy uv run python -m sim.draw OUTPUT_DIRECTORY` for the
four simulated runs. Each folder has a replay bundle, a contact sheet, a held photo
and a simulated result. The JSON reports source-specific pixel and metre errors.
The simulator reprojects points from the original integer-centred camera and checks
the full RGB frames and projected chair seats against their respective simulated
worlds. Half a pixel is the rounding boundary. Simulated live depth adds bounded
uniform ±5 mm noise, so the error bound is that amplitude plus a float32 rounding
unit. This exercises geometry and data handling without evaluating model accuracy.
