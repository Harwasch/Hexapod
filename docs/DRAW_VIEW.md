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
