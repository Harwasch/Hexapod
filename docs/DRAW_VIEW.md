# Draw this view

## Capture and replay

An owner requests one 1280×720 picture at the stage camera or withholds one
placed sensor for a real-photo wipe. The stage and HTTP pose are OpenGL
camera-to-place [x, y, z, qx, qy, qz, qw]. In `tools/live/draw/contract.py`,
`Camera.from_pose7` converts to OpenCV right/down/forward in Y-up place metres.
Pixel centres start at (0.5, 0.5). Add 0.5 to OpenCV principal coordinates
before scaling. Depth is planar Z in metres, zero unknown.

Fixed cameras register against place-space keyframes. Phones contribute live
poses only with measured registration or relocalization. When one is present,
open the place frame unless the newest scan is still recording. Use the
snapshot's recent room discovery when available, including for a gallery
render. In the room, the first fresh placed camera can still select the place
until the viewer interacts. Losing a stream leaves that choice alone.

An approximate group, even when laid over the place for alignment, disables
both submission modes. A group change ends Auto. The browser sends the shown
group as the optional `sceneGroup` query parameter on submission. Old APIs
ignore it. The reservation lock query also checks the supplied group against
current scans. A pose alone from an older client cannot
identify a group. Without a measured anchor, a visible approximate scan
also blocks Draw when registration ended as `unregistered`. Fixed cameras
alone still qualify.

After a queued response the browser sends `{}` on the reliable
`draw-ready` topic in the existing place room. Viewer grants already
allow data. A notice carries no job information or authority. The worker
accepts only that exact payload from a viewer, coalesces notices and
makes at most one extra claim per second. The ordinary API claim decides
what can run. A disconnected browser or missed notice leaves the
four-second poll in place, warm or cold. No claims run during a job.
Finish, failure and cancellation each trigger one immediate check for
waiting work.

After settling a claimed job the worker sends `{}` on the reliable
`draw-settled` topic to viewers. Only that exact payload from a worker
can wake the browser. It reads the current job once with the owner's
credentials, at most one extra read per second. There is no idle read.
While Online the fallback interval is four seconds. Without the room
it is 1.5 seconds. A missed notice or cancellation before claim is
picked up by the next read.

On a cold claim the server sets `instant` to claim time plus four seconds for video
republish and the first key frame. It is null before claim. The worker requests
six seconds of [Watch](live-protocol.md#dial) from each connected sensor,
including the held one. The browser and Tapo publishers already default to
Watch. Native iPhone ignores boost and keeps its current mode. A lower-resolution
frame still works. The worker drains video continuously, converting to RGB only
from claim through instant + 1 second. It releases the 192 MiB ring after
collection.

Only viewer tokens with the API’s immutable `draw=1` attribute can start
or renew preparation. It uses the same owner check as the Draw routes.
Older tokens still support draws on demand.

Opening the view starts the same bounded ring before a claim. It renews
the six-second Watch boost every four seconds and keeps up to two seconds
of frames in the same 192 MiB budget. A claim with `warm: true` puts the
instant one second before claim, so the full matching window has elapsed.
The API stores `lead_ms` in the request JSON. Missing fields on workers or
rows mean +4000 ms. Cooling discards the ring and prepared live inputs
and ends boost renewals. At first fill, wait on frame arrivals for up to
two seconds before claiming. The warm window ends at claim, so a later
exposure cannot be substituted. Follow the returned instant even if an
older API ignores the hint. Workers without the hint still get +4 s.
Without presence notices, Auto retains the previous 60 s cooldown.

An unknown sensor joining or publishing video triggers a shared roster read.
During selection the worker pauses the ring through calibration reads.
It keeps raw planes and a sharpness score, converting on one separate
thread and converting selected frames again for use.

On either path the ring picks the nearest sharp frame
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

## Reading ahead

Opening the enabled photo view sends [room notices](live-protocol.md#control-and-memory).
The first active viewer starts one snapshot and its previews. Renewals keep
the scan for all viewers without HTTP polling. Reopens coalesce within 20 s.
No extra claims or job reads. Opening also starts Watch and can buy an
empty depth call. It cannot submit a picture.

A draw shares an outstanding snapshot GET or checks the current snapshot.
It joins the preview read if the filtered cache key matches. Hiding a fixed
camera usually leaves that key unchanged. Otherwise exclude its evidence,
reuse only unchanged previews and rebuild visibility. With no room the
draw reads on demand.

Use one dedicated thread at Linux nice 19. Yield 4 ms between photos. When a draw joins, hand the remaining
batches to one normal thread. Both threads exit after the read. Skip or interrupt
speculation below 768 MiB available to the host or cgroup. The last viewer
leaving, going idle or expiring cancels unused work and frees the cache.
An active draw finishes first. With no viewer, automatic draws keep their
scan through cooldown.

### Depth readiness and cost

Use the existing 20 s viewer notices to stay inside the 30 s scale-down
window. Two manual draws saw starts of 6.5 s from a memory snapshot
and 19.5 s loading from disk and writing a new snapshot. The GPU is
already paid through the next notice after a successful touch.
Opening alone would leave the next change after 30 s cold. The notices
do not distinguish movement from resting. Coalesce viewers within 18 s,
skip during a draw or for 9 s after real depth, and stop on last close,
disconnect, inactivity or 60 s notice expiry. Close returns a pending grant
unused. An empty call already dispatched finishes and settles normally.
For a lost reply, timeout or cancellation after dispatch, charge at least
60 s from dispatch plus the 30 s tail, using elapsed time if longer.
This applies to live 3D calls too.

Require a recent RGB frame notice for a registered non-phone camera
without depth in the existing roster and no local scan. The empty call
uses a separate one-shot lease on the same meter. It reserves once and
settles immediately, at most three pairs of budget writes per normal
open minute. A refusal stops speculative requests until a reopen or real
depth succeeds. The optional `background=true` query on `POST /live/gpu`
makes admission yield to any outstanding reservation and protects the
last 180 s of the daily allowance. All four foreground slots remain available.
Older APIs ignore `background=true` and count the start against the shared slots and cap.
A draw joins the running GPU start for up to the deployed call limit
of 60 s. It authorizes and settles independently, so it skips the
speculative budget round trips (each limited to 5 s).

At [Modal list rates](https://modal.com/pricing) recorded in
[providers.py](../tools/pipeline/providers.py) in September 2026,
$0.000222/s L4 + 2 × $0.0000131/s CPU + 16 × $0.00000222/s memory
is $0.00028372/s or **$0.0170 per open minute** at reserved resources.
A simulated disk start with immediate close after completion costs about
$0.0142 including the call and idle time (19.5 + 0.5 + 30 s). For a single
unattended opening, 15 normal touches through 280 s cost about $0.088.
In the worst case a final call starts at the five-minute boundary and
runs the full 60 s before the 30 s tail. That gives 300 + 60 + 30 = 390 s
of continuous occupancy, or 390 × $0.00028372 ≈ **$0.111**.
Activity extends the opening indefinitely.
There is no fixed maximum for an active viewer across days. The default
shared daily allowance is 7,200 estimated seconds (about $2.04).
A lost settlement can debit the whole 180 s reservation. Estimates
assume one container and exclude Atlas.

## Choosing photos

Exclude held evidence before reading previews, and every scan the place could
only position by GPS and compass (`approximate`). Consider every remaining
scan keyframe in revision order. The worker reads `/draw/snapshot`, which
pairs each photo with the visible whole-scan surface in one database snapshot.
It omits rejected frames. Where a correction exists, the response carries the
camera in place coordinates and the lens at its calibration size. Otherwise
the element pose and preview lens still apply. Depth comes from the preview.
Ask for the 320-pixel version in batches
of 32 with at most four requests at once. Fetch and decode the original
once for each winning photo, even when several windows win.

Each place worker keeps one scan in memory. It renders the nearest mesh
surface for each scan camera once, across the whole photo, at up to 240
pixels on the long side. A new target can reuse these depth maps. Without
a mesh, use the scan’s own depth. Changes to visible photo or mesh
revisions, poses, lenses or evidence invalidate the cache. The worker skips caching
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
see at most 5% of the points covered by the selected live windows. For
these two tests alone, coverage includes points inside a chosen window
up to 2 m behind the first known surface along planar Z. Someone can sit
behind a couch back. A room farther behind a wall stays eligible. Live
ranking, visibility and scan tie breaks still use ordinary occlusion. Without
known surfaces it sends only live views in this case. Without live cameras
all slots are available for scans. WorldVerse uses its own limit, splits
slots evenly, gives live views the odd slot and passes unused slots across,
with at most eight live windows. Only a sensor with no selected live window
is `over_limit`. When all live windows fit their guaranteed share, depth
can overlap reading after the privacy check covers all possible sources.

The fixed prompt identifies the last _n_ photos as current and asks to
keep each person once in the same place, pose and clothing. It mentions
earlier photos only when scans are present. Scan-only draws keep their
original prompt. Automatic draws use at most six photos on either path.

## Recovering scan cameras

Migration `0091_photo_poses` adds a row per build, capture and archive time in
microseconds. The quick and final stages each write `photo-poses.json.gz` next
to `real.json`. Publication replaces the quick rows of that job only when
the final surface replaces it. A later photo pass uses the original trajectory
to fill gaps between solved cameras. The reader applies the current scan pose
once. Switching surfaces or moving the scan does not rewrite cameras.

For a scan built before, run **Production corrections** with `photo-poses` and the build's job
id (docs/DEPLOYMENT.md). It reads the build's files from storage, is a dry run unless `apply`
is ticked, and `undo` removes one build's rows.

Older builds need `normalize/frames_meta.json`, the chosen stage's `trueScale`
metrics and, for a final surface, `pose/poses/poses.json` or its image and
camera binaries. The photo pass's `photo.json` restores the original time
origin. If it is absent, `manifest.json` and `frames.jsonl` are read out of the
scan's archive by their offsets. No video decode is needed for this step.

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

While warm the worker retains the scan index and the last automatic
draw’s fixed-camera windows. Identical pixels reuse rectification. New
pixels replace the colour even when the depth still fits. Reuse an estimate
only for the same calibration version, resolution and window when the
whole-frame change from the original estimate stays below the threshold
used by Auto. A different scan invalidates the scale fit. Moving cameras
and measured depth bypass this cache.

Send all windows needing estimates in selection order in one dense call,
with one lease and one meter entry. DA3METRIC runs separately for each
JPEG because equal input sizes do not establish equality under joint
inference. Each numbered array (`metric_raw_0`, `metric_raw_1`, …) keeps
its own native resolution. A single JPEG still returns `metric_raw`.
An older server returns that same key for a joint prediction across
several JPEGs. Discard it, request each window separately and stay
on single-window calls for that connection. Live 3D uses the separate
`dense=False` path.

Auto reads the target, roster and scan concurrently. With all fixed live
windows guaranteed to fit, the same exact target, projections and scan
can reuse the guide, visibility and winning scan windows. Rank current
live pixels and check sources again. Reuse assembled scan pixels only
for the same revision, geometry and window. Fit live scales while decoding
and filling scans. Pack Atlas locally while waiting for the slot and
authorization. Submission still requires both.

## Auto

Auto starts off on every visit. Choosing a hidden camera hides it. After
half a second at rest, request the current view. Orbit stays live. Show
the decoded picture over the matching 3D view without a flight or wipe.
Movement clears it, cancels pending preparation and discards a late result.
Wait for settlement and confirmed deletion before the next request. A score
belongs to the displayed picture. Opening history leaves Auto.

While resting, sample the existing video elements at most once per second.
Compare each 32×18 grey thumbnail with the same camera at the last request.
Subtract each image’s mean, then average the absolute differences. Require
at least six grey levels in two successive checks on the same camera.
A new stream establishes a baseline. Keep the current picture until its
replacement decodes, then fade over 300 ms unless motion is reduced.

Auto stops at the limit, on Back, on hiding the tab, after two consecutive
draw failures, on unconfirmed deletion or after five minutes without view input. A lost response
stops requests. The browser never buys a replacement for an unknown outcome.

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

`automatic` defaults to false. A place can have one automatic draw in
collection or drawing and one waiting. A new automatic request replaces
the waiter under the reservation lock and releases its reservation. A
retry with the same key reads the original job, including on old rows.
Deleting a source scan hides the picture from history, reads, cancellation
and retries. The key stays reserved until purge.
The API rejects automatic requests with a hidden camera. Cancellation
before authorization costs zero. An authorized automatic draw finishes
and settles normally even if its viewer leaves.

Enqueue reserves the request cap across all places for that model and UTC
day. Atlas and WorldVerse each have $5 per day. Status reports balances in
`remainingByModelUsd`, with `remainingUsd` for the first enabled model. Divide the balance by
`pictureUsd` for that model and round down for the displayed count.
Atlas uses `DRAW_ATLAS_PICTURE_CENTS` (default 4). WorldVerse uses the mean
of today’s completed draws or the request cap before the first. A null
price omits the count. The server still needs a full reservation. Only
the transition to drawing authorizes a call, on the reservation day and
within the cap. Manual jobs renew the lease every five seconds and
automatic jobs every ten. Only before authorization can another worker
reclaim after 30 seconds of silence. A new claim gets a new instant.
Before authorization, the worker reports source sensors privately. Purging a
scan removes related draws and both stored images. A lost finish response can
be retried on the same lease until the deadline.
Both adapters take job ID and deadline. Never retry an ambiguous paid job.
Settlement stays on the original day across midnight. Confirmed unbilled
failure, early cancellation or expiry before authorization releases the
reservation. Unknown Atlas billing, lost authorized jobs, paid WorldVerse
timeouts or provider errors and manual cancellation after authorization retain it.
A cancelled lease cannot finish.

Preparation has a four-minute budget including depth startup. Reading has two minutes. Selection and
photo assembly each get 90 seconds. From creation, queued jobs expire after
120 seconds with `unavailable` and unprepared jobs after five minutes with
`timeout`, both at zero cost. Drawing keeps the original deadline.
Job reads check the loaded row first. Only an overdue active job triggers
the expiry update, which checks the deadlines again in the database.
Manual draws report `step` and elapsed `stepSeconds` on step changes and
heartbeats. A refused report against an older API retries with just the
lease. Auto sends only the lease on heartbeats and includes step timings
in authorization and settlement. Failed jobs retain `failedStage` alongside the failed status
and stage.

## Picture context

A claim with `recordContext` accepts up to 128 photo references at authorization.
The existing job JSON holds the ordered references and counts. Each window gets
a slot with its source kind, sensor ID and either a scan revision or a signed
live offset in milliseconds. Atlas places scans before live photos. WorldVerse
keeps reference file order even when the path starts at a later photo.
The picture bar shows live in green and scan in amber. Older jobs have no bar.

An older worker can omit the record. A worker with an older claim leaves out
both the record and the new timings. If a rollout switches API versions and
rejects these fields with 400 or 422, retry just the refused write on the same
lease. A purge removes the record if the job survives deletion of a source.

## Atlas privacy

By default, every sensor supplying a photo, depth geometry or the target
camera must be marked simulated. Unknown sources and older bundles count as
real. Only exact `ATLAS_REAL_PHOTOS=on` on services allows real inputs.
Free signup credits lack the training opt-out, even with deletion.

Send one request with inline JPEGs (quality 90, 4:4:4), log depth and
base64 output. Measure the first encode and adjust the common scale once,
targeting 1 MB before base64. Never enlarge. Scale intrinsics and sample
depth by nearest neighbour. Reject above 1.3 MB. Always request purge.
A 412 ends the job. A 429 costs nothing. Respect Retry-After or back off
with jitter until the deadline. Never replay a lost answer.

Authorization records the start time and frame count in the job JSON.
Only one generation runs across places. Save its operation ID on receipt.
After handing over the picture or settling a failure, cancel unfinished
work and wait for it to end. Read inputs from the trace and outputs from
the operation. Delete each file and check for 404. Retry with backoff for
up to a minute. An unreadable trace counts as an unconfirmed deletion.

At startup each place resumes open deletions once, including expired jobs.
For a missing ID require a unique match on time window, exact target camera
and frame count. Retain unresolved records for the next restart. Operations
remain at the provider.

From `tools/live`, `python -m draw.atlas BUNDLE OUTPUT.png` reports time,
cost and leftovers.

## Turn it on / undo

1. Deploy the API with `DRAW_VIEW=off` and Alembic head `0075_draw_views`
   after re-parenting this unreleased migration onto the newest head at
   hand-over. Verify that Alembic reports a single head. Keep
   existing room, private storage and wake settings. Verify `LIVE_GPU_DAILY_SECONDS`
   allows dense depth.
2. Deploy `infra/modal/live_vision.py` for independent dense estimates in one call. For
   WorldVerse, follow the [weight checks and fill](WORLDVERSE.md) before
   deploying `infra/modal/worldverse.py`. Match `WORLDVERSE_APP` on both sides.
3. Roll out the scene-room services image with the supervisor and workers.
   Keep `API_BASE_URL`, the live service `API_WRITE_TOKEN`, `VISION_MODAL_TOKEN_ID`,
   `VISION_MODAL_TOKEN_SECRET` and matching `VISION_MODAL_APP`. The scene-room
   workflow stages optional `WORLDLABS_API_KEY` (include operation list, read, trace and cancel
   plus asset read and delete scopes) and `ATLAS_USD_PER_PICTURE=0.04` only on services. Staging uses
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
Finish running pictures before undoing the API. Older versions can reject retries with saved context.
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

For automatic latency, run `heavy uv run python -m sim.draw_bench --auto`.
The same script works on the prior worker. From the repository root,
export just the old source into a temporary directory and use the current
environment and benchmark script.

```sh
export TMPDIR="$HOME/.cache/draw-view/tmp"
mkdir -p "$TMPDIR"
before=$(mktemp -d)
git archive 1be9dda4d tools/live tools/captures | tar -x -C "$before"
cd tools/live
PYTHONPATH="$before/tools/live" heavy uv run python -P sim/draw_bench.py --auto
```

The simulation measures claim through finish with three fixed 1280×720
cameras, 400 scan photos, 320,000 triangles and 150 ms per preview.
The depth stand-in now waits 0.5 s for one call plus 0.08 s per extra
window. The historical runs below used 250 ms per window. The picture
stand-in waits 5 s. HTTP controls and settlement stay in memory. Step durations overlap.
For request-to-claim time add either 50 ms for a simulated room notice
or two seconds for arrival halfway between polls. Both totals use the
same measured work. Neither includes browser rest, result polling or decode.

One shared-host run, seconds from request. The first draw spent 27.43 s
reading the scan. The repeat used the ring and made no depth calls.
The pre-Auto comparison comes from an earlier run on this host.

| Worker    | Draw   | Delivery | Claimed | Bundle ready | Finish | Photos | Depth calls |
| --------- | ------ | -------- | ------: | -----------: | -----: | -----: | ----------: |
| 1be9dda4d | First  | Poll     |    2.00 |        33.64 |  38.74 |      4 |           3 |
| 1be9dda4d | Repeat | Poll     |    2.00 |        11.87 |  16.92 |      4 |           3 |
| Auto      | First  | Poll     |    2.00 |        31.91 |  36.99 |      3 |           3 |
| Auto      | First  | Notice   |    0.05 |        29.96 |  35.04 |      3 |           3 |
| Auto      | Repeat | Poll     |    2.00 |         3.24 |   8.26 |      3 |           0 |
| Auto      | Repeat | Notice   |    0.05 |         1.29 |   6.31 |      3 |           0 |

At one CPU (`HEAVY_CPUS=1 heavy ...`), 2026-12-30, request to bundle and
finish: first draw 25.57/30.61 s before and 26.23/31.25 s with Auto, mostly
reading the scan. Repeat 9.03/14.07 s before and 1.36/6.38 s with Auto.
Repeats reuse live depth because the simulated cameras do not change. When
they do, live depth took about 0.8 s for three cameras.

### First manual picture with six fixed-camera windows

Run `heavy uv run python -m sim.draw_bench --profile --manual --scans 200 --live 6`.
The default models a 19.5 s disk start. Use `--cold 6.5` for snapshot restore
and `--lead 0` to click immediately instead of waiting 12 s after opening.
Both starts were observed in production. Their relative frequency is unknown.

Simulated seconds on a shared host, one run per case, with the scan already
indexed. Totals run from enqueue through the settlement notice. The empty
start overlaps other work. With a disk start, the previous 15 s timeout
forced the simulated first real call to start over.

| Start    | Open before click | Depth before | Depth after | Total before | Total after |
| -------- | ----------------: | -----------: | ----------: | -----------: | ----------: |
| Snapshot |              12 s |         3.40 |        1.28 |        22.99 |       17.12 |
| Disk     |              12 s |        24.70 |        8.02 |        40.53 |       23.63 |
| Disk     |               0 s |        36.66 |       20.06 |        52.27 |       35.44 |

The simulation uses 0.5 s per call (`--modal`) and 0.08 s for each extra
inference, based on observed ranges of 0.4–0.6 s per single-window call and
0.06–0.1 s of GPU work. Six calls become one, so simulated warm service
time falls from 6 × 0.5 = 3 s to 0.5 + 5 × 0.08 = 0.9 s. The larger
reply's transfer time has not been measured. Compare `live_depth` directly.
In the snapshot runs, scan photo assembly alone varied from 5.20 to 1.52 s.
The bench excludes budget requests, browser display and subsequent cleanup.

### Draw latency with inline pictures (historical, before grouped depth calls)

Three 2304×1296 simulated fixed cameras, 320k triangles, scan already
indexed, 12 s open before requesting. The repeat changes low colour bits
at the same target. Steps overlap, especially selection and depth.

| Worker | Draw        | Photos | Capture | Read | Depth | Choose | Assemble | Model | Finish | Total |
| ------ | ----------- | -----: | ------: | ---: | ----: | -----: | -------: | ----: | -----: | ----: |
| Before | Manual      |     10 |    5.80 |  .41 | 11.52 |   1.12 |     1.86 | 12.34 |    .79 | 33.06 |
| Before | Auto first  |      6 |    5.62 |  .15 |  3.53 |   1.77 |     1.31 |  6.03 |    .66 | 17.80 |
| Before | Auto repeat |      6 |     .28 |  .15 |   .06 |   1.49 |      .25 |  5.39 |    .64 |  8.52 |
| After  | Manual      |     10 |     .40 |  .40 |  1.07 |    .69 |      .60 | 12.33 |    .77 | 15.92 |
| After  | Auto first  |      6 |     .19 |  .19 |   .88 |    .93 |     1.18 |  5.50 |    .64 |  9.06 |
| After  | Auto repeat |      6 |     .28 |  .28 |   .05 |   .002 |      .01 |  5.31 |    .65 |  6.78 |
| After  | Auto moved  |      6 |     .17 |  .17 |   .04 |    .60 |      .26 |  5.33 |    .66 |  7.52 |

These are single shared-host runs with simulated services. Production
reported 33 s with nine photos and 7–8 s for repeat Auto. The model
column includes transport and local work. **Guesses** are 125 ms API
round trip, 50 ms per notice, 250 ms per warm depth call, 10.4 s extra
cold (2.6 s for partially warm Auto), 25 Mbit/s, a 1.2 MB padded JPEG
response and 11 s manual or 4.2 s Auto generation. Production bandwidth,
slot contention and time available before clicking are unknown.
No calibration history was needed.
The prior manual run had a longer scan read in production (1.3 s).
The bench excludes the budget round trips, provider deletion and display.
Use `--api`, `--modal`, `--cold`, `--mbps`, `--picture-kb`, `--atlas`,
`--lead`, `--live` and `--camera` to vary these inputs.

Before, repeat Auto spent 1.49 s choosing and .25 s assembling.
After, of 6.78 s, Atlas generation took **4.23 s**, input upload .40 s,
response .52 s and finish .65 s. Enqueue, claim, authorization and the
operation ID took .13 s each, both notices .10 s together. The roster,
target and snapshot overlapped (.28 s), rectification took .03 s and
encoding .16 s (.08 s log depth, overlapping authorization). No slot wait.
Output decode took .007 s. The 10 s manual and 4–5 s repeat targets
are outside this scenario even before local processing. Moving the target
reruns selection. Opening late can add the unfinished startup time.

### Opening the view early (historical, before video and GPU warm-up)

Run `HEAVY_CPUS=1 HEAVY_MEM=4G heavy uv run python -m sim.draw_bench --early ready`
from `tools/live`. Repeat with `joining`, `alone`, `normal` and `low`. Each run
uses a fresh process. One pinned CPU, a 4 GB cgroup, 2026-12-30.

| First request  | Bundle (s) | Finish (s) | Peak read RSS (MiB) | After drop (MiB) |
| -------------- | ---------: | ---------: | ------------------: | ---------------: |
| Scan ready     |       7.18 |      12.24 |                 589 |              364 |
| 3 s after open | 21.2, 26.8 | 26.2, 31.8 |                 624 |              377 |
| Never opened   | 27.9, 25.1 | 33.0, 30.1 |                   - |                - |

All include cold video capture (5 s) and simulated services. Two values are
runs on two CPUs. The ready run read for 29 s before the request. Each run
fetched 400 thumbnails and seven meshes once. The cache held 255.2 MiB.
RSS includes the simulated inputs (about 288 MiB before opening). Sample
every 20 ms during the read and once 200 ms after dropping.

| Concurrent load   | Processed fps | Median (ms) | p95 (ms) |
| ----------------- | ------------: | ----------: | -------: |
| Fusion alone      |  44.91, 44.91 |     99, 104 | 178, 200 |
| Normal scan read  |  44.83, 44.94 |     104, 99 | 187, 178 |
| Low-priority read |  44.80, 44.91 |     102, 98 | 183, 175 |

Three simulated scanning cameras supply staggered 80×60 depth at 15 Hz each
for 35 s. A separate process runs the production buildup queue, native fusion
and mesh packet generation. Latency runs from scheduled exposure through
the batch's publication step. Storage and transport are stubs. Fixed RGB
feeds do not enter this fusion path. Video decoding, remote vision and
network jitter are outside this test. Two runs on two CPUs show no difference
beyond noise. On a CPU busy with other loads normal priority cost 11% of the
frames (39.3 of 44.0 fps). Low priority was not repeated there. It took
25 s and peaked at about 590 MiB, 302 MiB above the simulated inputs.

`/draw/snapshot` takes 11 queries. Photo poses add one.

Opening the photo view adds one snapshot (11 queries) and the selected
scan's previews once per cold open. The table excludes that initial read.

Historical Atlas traffic per minute before depth readiness and scan-window reuse using measured Postgres queries per
API call. Assume one warm draw every 12 seconds with notices, one visible
thumbnail, one deletion check and one idle poll between draws. The timing
bench uses a stand-in and excludes provider cleanup.

| State            | Draws | Browser requests | Worker requests | Browser queries | Worker queries | Total queries |
| ---------------- | ----: | ---------------: | --------------: | --------------: | -------------: | ------------: |
| Idle, Auto off   |     0 |                0 |              15 |               0 |             45 |            45 |
| Idle, Auto on    |     0 |                0 |              15 |               0 |             45 |            45 |
| Drawing, notices |     5 |               35 |              50 |             165 |            220 |           385 |

The 6.31 s repeat costs **16 API requests and 74 queries** before idle
polls. Browser 7/33 covers submit, the four-second read, settlement,
status, picture, thumbnail and deletion check. Worker 9/41 covers claim,
sensors, snapshot, preparation, authorization, operation ID, finish,
cleanup and the immediate empty claim. Each extra job read adds 1/4.
Without the room, six reads through finish instead of two give 20/90.
A heartbeat adds 1/3. Startup recovery costs 1/2 per place before retries.
Idle Auto adds zero requests and zero queries.

Separately, three photos with depth and one output take 17 provider
requests when complete inline. Submit once, read the operation and trace,
then delete and check seven files.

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
