# Draw this view

## Capture and replay

An owner requests one 1280×720 picture at the stage camera or withholds one
placed sensor for a real-photo wipe. The stage and HTTP pose are OpenGL
camera-to-place [x, y, z, qx, qy, qz, qw]. In `tools/live/draw/contract.py`,
`Camera.from_pose7` converts to OpenCV right/down/forward in Y-up place metres.
Pixel centres start at (0.5, 0.5). Add 0.5 to OpenCV principal coordinates
before scaling. Depth is planar Z in metres, zero unknown.

At claim the server sets `instant` to claim time plus four seconds for video
republish and the first key frame. It is null before claim. The worker requests
six seconds of [Watch](live-protocol.md#dial) from each connected sensor,
including the held one. The browser and Tapo publishers already default to
Watch. Native iPhone ignores boost and keeps its current mode. A lower-resolution
frame still works. The worker drains video continuously, converting to RGB only
from claim through instant + 1 second. It releases the 192 MiB ring after
collection. The ring picks the nearest sharp frame
within ±1 second, earlier on ties. It uses clock-corrected sender timestamps,
capture-time calibration and, for moving cameras, the matching tracked pose.
A phone uses that frame’s normalized lens, place-space pose and available depth.
Only registered or relocalized tracking with measured placement qualifies.
Each photo records its signed offset. Exclude held evidence before selection,
geometry and depth inference.

Rotate RGB, depth and camera together by quarter turns to put gravity closest
to down. Every context photo has one focal length and square pixels. Use the
largest 16:9 window between outer sample centres. Centre the single held
comparison. Slide live windows evenly from end to end along the excess axis,
using the fewest windows covering the rectified field. A scan can offer up to
five positions, including the centre and both ends. Two windows from one
photo can win if they show different parts of the view. They share a pose,
sensor and timestamp. For radial lenses invert the four axial edge rays,
then take the largest common scale keeping every edge inside the sensor and
all rays before the first radial fold. This loses the curved fringe. Remap
once, bilinear RGB and nearest depth, without border extension.

## Choosing photos

Exclude held evidence before reading previews, and every scan the place could
only position by GPS and compass (`approximate`). Consider every remaining
scan keyframe in revision order. Element rows give the pose, but the lens
and scan depth are in the preview. Ask for the 320-pixel version in batches
of 32 with at most four requests at once. Fetch and decode the original
once for each winning photo, even when several windows win.

Each place worker keeps one scan in memory. It renders the nearest mesh
surface for each scan camera once, across the whole photo, at up to 240
pixels on the long side. A new target can reuse these depth maps. Without
a mesh, use the scan’s own depth. Changes to visible photo or mesh
revisions, poses or evidence invalidate the cache. The worker skips caching
if the mesh, depth maps and preview data exceed 256 MiB.

Sample the target surface on a 160×90 grid. Count a point only if it falls
inside the window and the mesh does not block it. Live depth never affects
coverage or ranking. Prefer views with enough pixels per metre for the target.
Extra detail above that earns no more credit. The angle between the two
rays at the point reduces its score by a factor of `exp(-(degrees / 50)²)`.
A blurry scan gets half credit so it can still supply a missing surface.

Pick the scan window with the largest remaining gain. Successive views of
a point earn 100%, 50%, 25%, 8%, 3%, then 1% each. Below 10 degrees from
the nearest chosen scan ray at that point, reduce credit in proportion to
the separation. Stop when the best gain falls below 1% of the first gain
or the slots are full. Send the strongest scan last among scans, then the
live windows.

Atlas takes at most 16 photos and respects any smaller adapter limit. With
live cameras it first chooses up to eight live windows. Each scan must add
at least 1% of all known target points beyond what is already covered and
see at most 5% of the points covered by the selected live windows. Without
known surfaces it sends only live views in this case. Without live cameras
all slots are available for scans. WorldVerse uses its own limit, splits
slots evenly, gives live views the odd slot and passes unused slots across,
with at most eight live windows. Only a sensor with no selected live window
is `over_limit`. When all live windows fit their guaranteed share, depth
can overlap reading after the privacy check covers all possible sources.

## Preparing the inputs

`DrawBundle.save` and `.load` replay private JSON and numeric NPZ data. Record
one exposure gain (1) and depth scale per photo. Use measured depth, filling
scan holes from geometry. For RGB-only live views, the existing GPU lease buys
anonymous dense DA3METRIC samples scaled by mean focal at that grid divided
by 300. The only live-to-scan comparison allowed is one global scale per
estimated photo. Project mesh or scan depth at that camera. Where both
depths exist, take the median of geometry depth divided by estimated depth.
Require at least 10% of the photo to avoid anchoring scale to a small patch.
Apply a finite factor in [1/3, 3] uniformly and record the combined scale in
`depth_scale`. Otherwise keep the model’s metres. Never rescale sensor depth,
infer changes, select photos or adjust individual pixels from this comparison.
No content crops, object masks or room tuning. Only anonymous re-encoded
model inputs leave the worker.

## First pictures

Simulated rooms only. Both adapters accept up to 16 photos.

- Atlas got 1/4 base rooms right with scans first and 0/4 with live views
  first or interleaved. On held-out rooms the half-scan mix got 1/6 right.
  Limiting scans to gaps and including earlier live photos got 6/6.
  The product lacks earlier photos. Without them Atlas missed both moves
  outside current coverage. Initial runs took 6–18 s at $0.04 each.
- [WorldVerse](WORLDVERSE.md) on H200 took about 14 s warm ($0.02 of GPU time)
  and 60–120 s cold ($0.10–0.19). The nearest live view anchors the path. Live
  RGB and depth alone guide it, leaving unseen pixels transparent. Bundles
  without live photos require a textured mesh. Modal blocks internet and Modal
  API access for the model container. The adapter deletes photos from the private
  inbox volume after each call. Modal does not document erasure timing.

## Job and money

Under `/api/v1/scenes/{scene_id}/draw`, owners use `GET /status`, idempotent
`POST` with a camera, model and UUID key, and `GET /jobs` or `/jobs/{draw_id}`.
The job provides protected picture URLs, cancellation and scoring. The live
service posts `/claim`, then sends its lease with progress, heartbeat and finish
or fail. In preparation the worker supplies the held `realPhotoCamera`,
`realPhotoOffsetMs` and, for cameras with a stored lens, `calibrationVersion`.
The API checks the calibration at capture or the phone’s place registration.
Use the returned camera for the held PNG, generation and overlay.

Enqueue reserves the request cap across all places for that model and UTC
day. Atlas and WorldVerse each have $5 per day. Status reports balances in
`remainingByModelUsd`, with `remainingUsd` for the first enabled model. Only
the transition to drawing authorizes a call, on the reservation day and
within the cap. A five-second heartbeat permits reclaim after 30 seconds
of silence only before authorization. A new claim gets a new instant.
Before authorization, the worker reports source sensors privately. Purging a
scan removes related draws and both stored images. A lost finish response can
be retried on the same lease until the deadline.
Both adapters take job ID and deadline. Never retry an ambiguous paid job.
Settlement stays on the original day across midnight. Confirmed unbilled
failure, early cancellation or expiry before authorization releases the
reservation. Unknown Atlas billing, lost authorized jobs, paid WorldVerse
timeouts or provider errors and cancellation after authorization retain it.
A cancelled lease cannot finish.

Preparation has a four-minute budget including depth startup. Reading has two minutes. Selection and
photo assembly each get 90 seconds. From creation, queued jobs expire after
120 seconds with `unavailable` and unprepared jobs after five minutes with
`timeout`, both at zero cost. Drawing keeps the original deadline.
The worker reports `step` and elapsed `stepSeconds` on step changes and
heartbeats. Failed jobs retain `failedStage` alongside the usual failed
status and stage. Old workers can omit diagnostics. A new worker retries
a refused report against an older API with just the lease.

## Atlas privacy

By default, every sensor supplying a photo, depth geometry or the target
camera must be marked simulated. Unknown sources and older bundles count as
real. Only exact `ATLAS_REAL_PHOTOS=on` on services allows real inputs.
Both types accept non-transient uploads. Request purge only when every
upload is transient. Reject mixed uploads. Free signup credits lack the
training opt-out, even when assets are deleted.

After success, failure or cancellation, delete every input and output and
confirm each with GET 404. After five seconds, retry outstanding assets in
the background for up to another minute. The picture shows the unconfirmed
count until cleared. Shutdown cancels retries. Final errors log the count
only. Asset IDs stay in memory and retries do not resume after restart.
From `tools/live`, `python -m draw.atlas BUNDLE OUTPUT.png` reports time,
cost and leftovers.

## Turn it on / undo

1. Deploy the API with `DRAW_VIEW=off` and Alembic head `0075_draw_views`
   after re-parenting this unreleased migration onto the newest head at
   hand-over. Verify that Alembic reports a single head. Keep
   existing room, private storage and wake settings. Verify `LIVE_GPU_DAILY_SECONDS`
   allows dense depth.
2. Deploy `infra/modal/live_vision.py` for its additive dense option. For
   WorldVerse, follow the [weight checks and fill](WORLDVERSE.md) before
   deploying `infra/modal/worldverse.py`. Match `WORLDVERSE_APP` on both sides.
3. Roll out the scene-room services image with the supervisor and workers.
   Keep `API_BASE_URL`, the live service `API_WRITE_TOKEN`, `VISION_MODAL_TOKEN_ID`,
   `VISION_MODAL_TOKEN_SECRET` and matching `VISION_MODAL_APP`. The scene-room
   workflow stages optional `WORLDLABS_API_KEY` (include asset read and delete
   scopes) and `ATLAS_USD_PER_PICTURE=0.04` only on services. Staging uses
   `STAGING_WORLDLABS_API_KEY`. Omitting the key removes both settings on
   the next services deploy. Omit Atlas from `DRAW_MODELS` in that case.
   For production services, set `atlas_real_photos=true` in scene-room or
   Deploy with target `scene-room`. This requires the key. The default
   `false` removes prior permission. Staging always disables real uploads.
4. Update the Tapo bridge and deploy the web bundle. Neither needs a new
   setting. The LiveKit server and native app need no change.
5. On the API set `DRAW_DAILY_CAP_CENTS=500`, `DRAW_REQUEST_CAP_CENTS`
   to at least 69 for WorldVerse, and `DRAW_MODELS=atlas,worldverse`.
   Verify both workers before setting `DRAW_VIEW=owner`. The API cannot
   inspect worker credentials. `DRAW_TIMEOUT_SECONDS` defaults to 600.

To undo, clear `DRAW_MODELS`, drain or cancel jobs, then set `DRAW_VIEW=off`.
Restore the prior web and bridge builds and scene services image, remove
draw-only worker settings, restore live vision and stop the new WorldVerse
app. Remove its `<app name>-inbox` volume and keep the weights for rollback.
Restore prior API settings and image.
Leave the additive table in place to retain history. Downgrading past 0075
drops it and requires a backup first.

## Offline proof

From `tools/live`, time a cold draw and a second draw on the same worker.
The default uses 320,000 triangles, 400 simulated scan photos, no live
cameras, a five-second capture wait and 150 ms per preview request. It
checks that both draws pick the same windows and the warm draw requests
no thumbnails. Times overlap. The run stops before generation.

```sh
heavy uv run python -m sim.draw_bench
heavy systemd-run --user --scope -p CPUQuota=30% uv run python -m sim.draw_bench
```

Add `--live 3` to exercise the gap rule, `--worldverse --live 3` to include
offline WorldVerse packaging, or `--no-mesh` to use 1,400 TSDF chunks.
Remote depth is simulated.

From `tools/live`, run `heavy uv run python -m sim.draw OUTPUT_DIRECTORY`.
Each of 0, 1, 3 and 8 simulated live sensors gets a case with a replay bundle,
contact sheet, held image and simulated output. `report.json` records counts,
skips, reprojection and depth errors, exact chair samples and held exclusion.
The simulator projects the moved chair's own geometry into each live window
and samples that sensor's RGB. Live depth simulates a 0.55× estimate
after bounded ±5 mm noise.
This checks the input geometry. It does not measure provider image quality.

## Simulated Atlas context bench

From `tools/live`, use an output directory outside the repository. Each seed
places 6–10 fixed furnishings and moves one or two objects. Each old and new
silhouette needs 12,000 exclusive target pixels and at least 85% visibility.
`S` is scan, `L` current and `P` earlier after the move. `gaps` keeps scans
adding at least 1% of target samples beyond current coverage, scans first.
Selection uses scan geometry. Live depth uses the fitted estimate except
in the depth comparison.

```sh
out=~/.cache/draw-view/context
lp=~/.cache/bench-lpips-env/bin/python
heavy uv run python -m sim.context "$out" build  # new cases only
heavy uv run python -m sim.context "$out" walk
heavy uv run python -m sim.context "$out" study
heavy uv run python -m sim.context "$out" check
heavy uv run python -m sim.context "$out" archive ~/.cache/draw-view/atlas/cases --lpips-python "$lp"
heavy uv run python -m sim.context "$out" plan
heavy uv run python -m sim.context "$out" run --dry-run
heavy uv run python -m sim.context "$out" summary --dry-run --lpips-python "$lp"
```

Inspect `scorer-check.json`, `archive.json`, `plan.json` and the sheets.
Dry runs save stale JPEG simulations and `simulated.json` in `dry/`.
For authorized runs use `run --paid`
with the Atlas service settings above. Filter with `--test 3 --layout hard-1 --variant strict`.
All paid runs share `~/.cache/draw-view/context/ledger.json` and stop on
unresolved reservations or deletions. Preserve the ledger. Omit `--dry-run`
from `summary` for paid pictures. After choosing a recipe, rerun `plan` with
`--winner` and ordered letters, `gaps` or e.g. `strict+pgaps+L8` to add test 7.
`strict` allows 5% overlap with current coverage. `pgaps` adds earlier views
gaining at least 1% of the target beyond current coverage. Allow for the
holdout in the 80-picture cap. Run only `--test 7` for the holdout.
