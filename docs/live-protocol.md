# Scene room v1.10

All scene and library HTTP reads use the same operator bearer credential as
writes, including the index, previews and historical evidence. Room grants
are for LiveKit. In the installed SDK, data publication is a single permission
for all topics. Check the authenticated sender on **every** packet. Accept
only `pin`, `ping` and the draw notices below from viewers. Ignore viewer state,
sensor reports, changes and scheduler messages.

A scene UUID selects LiveKit room `scene-<sceneId>`. Obtain a short-lived grant from
`POST /api/v1/scenes/{sceneId}/token` with role and, for a sensor, sensorId. The
server assigns identity `sensor:<sensorId>`, `worker:<uuid>` or `viewer:<uuid>`.
Use the authenticated participant identity for routing, never a payload's claim.
Sensors publish one camera track named `video`. Workers subscribe and write derived
state. Viewers subscribe and publish control data only. No microphone. Times are
Unix milliseconds. Use the lowest round-trip clock sample to align remote frames.

Sections v1.1 through v1.10 are cumulative. The binary version byte stays at 1.
TypeScript, Python and Swift share the [room vectors](../packages/live/fixtures/v1.json)
and [observe vectors](../packages/live/fixtures/observe.json). Apply optional
fields by topic. Independent tracks can join a room at different times.

## Sensor packets

Bare topic names below. Packed little endian, no padding. All start with u8 version
1, u8 kind and u64 send time. Coordinates in scene metres, right handed +Y up,
camera looks down local -Z. RGB is sRGB. Stay below 15 KiB per packet.

| Topic | Kind             | Body                                                                                                              | Delivery |
| ----- | ---------------- | ----------------------------------------------------------------------------------------------------------------- | -------- |
| pose  | 0                | 7 f32, camera-to-scene translation xyz then unit quaternion xyzw                                                  | lossy    |
| mesh  | 1 add, 2 replace | u32 anchor, u32 0xRRGGBB, u16 vertex count, u16 index count, f32 xyz triples in scene frame, u16 triangle indices | reliable |
| mesh  | 3 remove         | u32 anchor                                                                                                        | reliable |
| depth | 4                | u16 width, u16 height, row-major u16 axial mm (0 missing), typically 80 × 60                                      | reliable |

Mesh keys are participant plus anchor. Both add and replace are idempotent upserts.
Split large anchors into independent parts with stable ids. Refresh active parts
for late joiners. Raw data stays in the phone archive.

A zero mesh colour indicates uncoloured spatial geometry. A mesh anchor
identifies a replaceable chunk. Vertices may be shared across triangles.
Only the index order defines the faces. No object identity or material is
implied by the anchor ID. Low-confidence or missing depth can use zero.
The v1 depth packet has no separate confidence plane.

## Control and memory

UTF-8 JSON, one object per message, reliable except video timing and ping/pong.
Unknown topics are ignored. The following keys define v1.

| Topic  | Sender          | Fields                                                         |
| ------ | --------------- | -------------------------------------------------------------- |
| frame  | sensor          | ms (frame time on sensor clock)                                |
| ping   | viewer / worker | sent                                                           |
| pong   | sensor          | sent (echo), remote (local ms at reply), directed to requester |
| pin    | viewer          | sensorId, level (preset string or null for auto)               |
| boost  | worker          | sensorId, ms (positive integer)                                |
| budget | sensor          | level, pin (preset or null), simulated (boolean)               |
| change | sensor          | ms, difference (mean absolute 8-bit luma change)               |
| state  | worker          | version (increasing scene revision), ms, op and payload below  |

The draw notices are reliable. Require exactly the two bytes `{}` and the
authenticated participant role. They carry no authority or job data.

- A viewer sends `draw-open` on opening the photo view and every 20 seconds
  while visible and active. Hide, close or five minutes without input sends
  `draw-close`. Resume on return or input. The worker tracks viewers separately.
  Disconnect removes that viewer and a lost close expires after 60 seconds.
  The first viewer can start one scan read. Renewals never refresh it. The last
  viewer leaving releases it when no draw is using it.
- A viewer's `draw-ready` can wake the normal claim. A worker's `draw-settled`
  can wake the viewer's authenticated job read. Coalesce each to at most one
  extra request per second. See [Draw this view](DRAW_VIEW.md).

Clock offset (remote minus local) is remote − (sent + received) / 2.
State op `upsert` carries `element`, `remove` carries `id`, `event` carries
`event`, `version` is a bare bump. Payload shapes match the API snapshot,
with element `provenance` observed / inferred / predicted / unknown. Persist
before broadcasting. Bootstrap or recover gaps with the snapshot endpoint.
Element validity is [createdAt, supersededAt). Event time is inclusive.

## Dial

| Level | Preview kbit/s | Pose Hz | Height | FPS | Depth Hz | Mesh | Raw |
| ----- | -------------- | ------- | ------ | --- | -------- | ---- | --- |
| Idle  | 100            | 10      | 360    | 1   | 0        | 0    | 0   |
| Watch | 1000           | 30      | 720    | 10  | 1        | 0    | 0   |
| Live  | 5000           | 30      | 1080   | 30  | 15       | 1    | 0   |
| Scan  | 5000           | 30      | 1080   | 30  | 15       | 1    | 1   |

At difference ≥12, hold Live for 8000 ms after the last crossing. Scan stays
Scan. A viewer pin overrides preview until cleared. Pins never start, stop or
downgrade a local recording. Fixed RGB cameras lack depth, mesh and raw.
[Golden vectors](../packages/live/fixtures/v1.json) use table column order.
Steps are time, difference, pin (empty for auto), expected level.
`boostSteps` replaces difference with boost duration in ms (zero means no request).

Accept `boost` only from an authenticated `worker:` for this sensor. For at most
15 seconds from receipt, raise automatic Idle to Watch. Keep the later expiry
on overlap. Pins take precedence. Motion, Scan and local recording are unchanged.
Expiry is local and needs no restore message. Older publishers, including native
iPhone, ignore the topic and continue at their current quality.

Control vectors use sorted object keys with no whitespace. Receivers accept
any JSON key order. Calibration intrinsics are [fx, fy, cx, cy] in pixels at
the calibrated resolution. Bounds are [minX, minY, minZ, maxX, maxY, maxZ].
For persistent updates POST the op and payload to the scene's `/versions`,
omitting server-assigned fields. Broadcast the committed revision number and
creation timestamp with the resulting element or event. The snapshot and
`/elements?at=<ISO instant>` share these wire types.

## v1.1 · Photo previews (additive)

The optional `frame.k` is [fx/width, fy/height, cx/width, cy/height] for the
aligned RGB and axial depth images, measured from the top left. A depth sample
(i, j) lies at ((i + 0.5)/width, (j + 0.5)/height). Match by sensor and frame
ms. When present, LiveKit video user_timestamp is the same ms. The packed v1
packets are unchanged. See the second frame control in the shared vectors.

Photo uses existing `state` upserts. POST `/versions` with `previewBase64`
(up to 3 MiB decoded) and `expectedVersion` (0 for new, otherwise the current
**element** version). A 409 means discard stale work. Only broadcast the
committed element. GET `/previews/{version}` with the operator token for the
immutable bytes in that scene. Snapshot and time queries carry metadata only.

- `layer: photo`, `class: keyframe`, observed. Camera pose, world bounds and
  sensor ID in evidenceRefs. Bytes are ASCII T2KF, u16 width and height of
  depth, four f32 normalized intrinsics, row-major u16 axial mm, then JPEG.
  Little endian. ID `kf:<sensor>:<frame ms>`.
- `layer: photo`, `class: spz`, inferred. SPZ v2 in scene coordinates with
  identity pose. One bounded group of neighbouring views per additive tile,
  with world bounds and keyframe IDs in evidenceRefs. Reuse the same ID and
  evidence when refining a tile. New IDs add coverage. Distinct versions of
  one ID never draw together.

### v1.2 · Scan startup

Retry `POST /scenes/phone` with the original `scanId`. An authorised retry
gets a new 201 grant for the original sensor. A phone key cannot resume an
operator-owned room or reactivate a retired sensor. New phone rooms count
recent phone captures and unlinked phone scans against the daily limit.
The archive retains its own upload path and budget. The iOS preview retries
transport errors, 408, 429 and server errors after 0.5, 1, 2 and 4 seconds.

`still` is optional reliable sensor JSON, sent immediately after the matching
depth (same ms) on up to two Scan frames at least 500 ms apart on current phones. Fields are `ms`,
`k` as above, `pose` as in the pose packet and `jpeg` (base64, sRGB). Skip
if the message would reach 15 KiB. The worker applies the same sharpness
and viewpoint filters as for video. This lets the first observation land
while WebRTC negotiates and decodes. The shared control vector uses three
opaque bytes for the base64 field. The worker tests JPEG decoding separately.

## v1.3 · Scan to observe

Additive JSON controls. Binary framing remains v1. [Vectors](../packages/live/fixtures/observe.json).

- After raw admission stops, the phone posts `/scenes/phone/{scanId}/stop`. Repeat to recover
  the scene id and the winning decision. `stoppedAt` with null `quality` opens Quality on
  either client. POST `/scenes/{sceneId}/build` with `quality` (fast, high, max) and
  `keepImproving` (boolean). First quality wins. Resubmit the same quality to change the switch.
  Fast runs on the phone. High and Max wait for the complete archive. `buildJobId` links
  the committed cloud job. No paid action is authorized by a room packet.
- Reliable topic `refine`, trusted worker only. One changed tile per message, with
  `tileId`, increasing committed scene `version` and `reason` (coverage or disagreement).
  Each revision includes all outstanding evidence for that tile. The scheduler replies
  directly to the sender on reliable `refine.ack` with the exact same bytes (same
  `refine` golden vector) after committing or recognizing a replay. Only trust worker
  receipts. T4 can `await refine.publish_change(room, signal)` to retry until confirmed
  for up to eight seconds. On false, recheck the switch and replay outstanding evidence
  from scene memory when connected and enabled. T4 may also call the same interface in process. Use one
  `tools/live/refine.py` Scheduler database per scene. Await `refresh(session, scene_url)`
  before each batch to read the switch, then `submit(Signal.decode(body))`. Only claim while
  enabled, rebuild just the leased tile and call `finish(lease, committed=...)` after the
  version write. Lease expiry retries abandoned work. Choose a TTL covering the rebuild.
  Disabling pauses the queue and drops incoming signals. No full-scene training.
- Fixed sensor calibration adds `resolution` [width,height], OpenCV `distortion`,
  `inliers`, `residualPx` (RMS reprojection) and `registration` (registered, drift, lost).
  Use only registered poses for fusion. Preserve failed checks in calibration history.
  A [manual placement](../tools/live/sim/placement.md#requesting-another-attempt)
  survives automatic checks. Confirmed motion marks it `drift` while preserving
  the manual pose and lens. Only a new manual save replaces those values.

## v1.4 · Live elements and beliefs (additive)

T4 reuses reliable worker `state` packets and v1 binary packets. The shared v1
vectors include the following optional fields. Unknown fields can be ignored.

- `effectiveAt` is an ISO instant. Element `createdAt` is the start of validity.
  Revision `createdAt` and packet `ms` record when evidence was committed.
  The two clocks coincide by default for element writes. An event uses its
  `time` for validity. `version` with `refresh: true` requests a snapshot
  when a committed tile exceeds the room packet budget.
- Layer `live` uses classes `person` and `pet`, a stable track ID, foot pose
  and world bounds. Evidence strings are `<sensor UUID>:<frame ms>`.
  Predictions retain the last observation's references.
- The local CPU tile interface uses layer `tiles`. Each element ID names one
  independently replaceable compound. Its revision is the tile version.
  Optional `parts` carry world-space box poses (Y rotation), positive XYZ
  sizes in metres and integer RGB colours. A baseline needs a `floor` tile.
  A move upserts the same ID, an addition creates an ID and a removal
  tombstones it. Other tile IDs keep their versions.
- `POST /versions/batch` accepts 1–128 v1 writes in one transaction.
  Results in request order include `effectiveAt` and the assigned `eventId`
  for events. Broadcast in order after commit. Change events carry
  `label`, `provenance`, `evidenceRefs`, `affected` world bounds and the
  previous geometry when present. A move also carries the replacement in
  `current`. Conditional SPZ corrections record `change:<event UUID>` in
  their evidence and retain the old version for historical reads. `revises` on an event points to the
  currently accepted event at the same time in the same scene.
- `/snapshot`, `/events` and `/elements` accept `at` (world time) and
  `as_believed_at` (knowledge cutoff), both timezone-aware ISO instants.
  The default is the latest belief. To correct a removal, batch an
  `occluded` event referencing the removal and a restored element with
  `effectiveAt` equal to the removal time. Later observations keep their
  intervals. `/versions?as_believed_at=...` lists the original decisions
  through the cutoff, including superseded ones.

## v1.5 · Object library

Library placements use IDs `library:<uuid>` and layers `library/<stage>`.
The first evidence reference identifies the immutable instance at
`library/instances/<version>/<id>`. A scan transfer preserves this namespace.
Library data remains available to the builder as a prior.

## v1.6 · Places and repeated scans

The scene identifier names a lasting place. A scan identifier names one
recording in it. This revision extends HTTP only. Binary packets, data
topics and the shared golden vectors remain at v1. All paths below use
the existing `/api/v1` prefix.

1. POST `/scenes/phone` with `name` and `scanId`. Old builds still get a
   distinct place and a 201 grant per UUID. A new phone adds
   `provisional: true`, an optional fresh `location` with `latitude` and
   `longitude` rounded to four decimal degrees, and the first available
   keyframe. A simulator also sets `simulated: true`. The API evaluates
   this evidence and retains a candidate seed. Hold publication while
   `result` is `pending`. No SSID, BSSID or world map is collected.
2. POST `/scenes/phone/{scanId}/match` with `keyframes` and an optional
   refreshed location. The phone samples up to three tracking views at
   approximately 0, 1.3 and 2.6 seconds. Each has a local camera `pose`
   (metres, xyzw unit quaternion) and `patch` (base64 of the existing T2KF
   preview, at most 300000 decoded bytes). The API accepts up to seven.
   A caller with a complete burst may also send it on the initial POST
   without requesting a provisional grant.
3. A 200 response may replace the provisional `sceneId` and room grant.
   If it includes `suggestion`, show the base64 JPEG `thumbnail` and **New**.
   Repeat the match with the evidence and `choice` equal to the offered
   `sceneId` or `"new"`. The server rechecks the candidate. A changed
   candidate or an already occupied provisional room returns 409. A retry
   with the same recording UUID after resolution returns the committed
   identity and transform.
4. Connect with the final grant. Its `pose` maps scan space to place space.
   Pre-multiply the local camera and anchor transforms before sending poses,
   stills and mesh. Keep depth camera-relative. A `new` grant uses identity.
   `matched`, `confirmed` and `moved` describe the accepted registrations.
   An empty provisional place disappears after a successful switch.
5. Stop by scan UUID. Include that `scanId` with the build decision. The
   compatibility fields on a scene describe the latest visit, or the
   specific visit returned by Stop, Build or a capture lookup. The snapshot
   includes ordered `scans` with registration and build information.
   `thumbnailVersion` on an index row selects the authenticated
   `/scenes/{sceneId}/thumbnail/{version}` JPEG.
6. The operator can POST `/scenes/{sceneId}/scans/{scanId}/move` with the
   destination `sceneId`. A 409 leaves both heads unchanged if a stopped
   scan cannot register. Reload the snapshot after success. The reserved
   `departed` and `arrived` revisions record the correction. The original
   membership remains available through `as_believed_at`.

See [decision 0024](DECISIONS/0024-lasting-places.md) for ownership,
migration and device constraints.

## v1.7 · Devices, registration prompts, reload and retention (R13)

HTTP and element fields only. Binary packets and the golden vectors stay v1.

**Device identity.** The phone sends `X-Hex-Phone-Instance` (a random UUID
per install and API origin, from its Keychain) on `POST /scenes/phone` and
`/places/phone`, `/match`, `/stop`, `/build`, the suggestion thumbnail,
every bundle control request (`PUT /captures/bundles/{id}`, `bundle-upload`,
`parts`, `complete`, `process-bundle`, `GET /captures/{id}` with the key),
history and the upload diff, never on signed part uploads. The API stores
only a salted SHA-256 and never echoes or logs the value. A bundle is bound
to the installation that created it, in the same transaction. Every other
installation, and a phone-key request with no header, gets 404 on its
control routes, so the shared key and a known UUID cannot restart or
complete another phone's upload. A bundle created without the header stays
unbound (today's origin-only rule) until the first request that names an
installation claims it; that binding never changes. The write token is not
bound. Sensor ids stay per scan. In the
snapshot roster one row stands for one device: `deviceId` is an opaque
per-place label and `aliases` lists that device's earlier sensor ids in the
place. Map trails, keyframes and participants through `aliases`.

**Registration.** A fit records `tiltDeg`, the angle it turns +Y. Both ARKit
frames are gravity aligned, so a candidate needs `tiltDeg` ≤ 5 and an
automatic join ≤ 2, plus 300 inliers, fraction ≥ 0.5, RMS ≤ 17.5 mm, spread
≥ 0.5 m and a 20% inlier lead over the next candidate. Anything weaker
returns 200 with `result: "pending"` and `suggestion`:

| Field          | Meaning                                                                                                                                                                  |
| -------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `sceneId`      | offered place                                                                                                                                                            |
| `thumbnail`    | base64 JPEG ≤ 480 × 320, the place cover                                                                                                                                 |
| `thumbnailUrl` | phone-auth GET `/places/phone/{scanId}/suggestion/thumbnail`, the same cover ≤ 320 px                                                                                    |
| `overlay`      | base64 JPEG, same size as `thumbnail`: the new scan's coloured depth seen from the cover camera through `pose`, black elsewhere. Draw at half opacity over the thumbnail |
| `points`       | ≤ 1500 place surface points, flat x, y, z in the phone's own scan frame (metres)                                                                                         |
| `pose`         | proposed scan-to-place transform                                                                                                                                         |
| `confidence`   | 0–1 display score, a heuristic                                                                                                                                           |
| `outcome`      | `ask`. `join` is reserved; strong fits merge on the server with no suggestion                                                                                            |

Answer with `choice` = `sceneId` (accepts that fit, `confirmed`) or `"new"`.
A visit that names `placeId` and has no automatic fit gets
`result: "unregistered"` and identity `pose`. Its views stay in its own scan
frame, publish no start keyframes and never seed matching. A pending direct
visit that stops unmatched is also `unregistered`. Viewers should not draw an
unregistered visit's evidence as aligned. Joining an existing place is not
counted against the daily new-place budget.

**Clocks.** Every element carries `receivedMs`, server Unix ms when the
evidence first reached a scene service (or the API, which stamps it if the
writer omits it), and optional `deviceMs`, the sensor's own frame clock.
Align sensors on `receivedMs`. `createdAt`, `effectiveAt` and
`supersededAt` keep their meanings for validity.

**Reload.** The build-up worker persists live mesh as one element per chunk,
`mesh:<sensor>:<anchor>`, layer `mesh`, class `chunk`, the exact v1
add/replace packet as preview bytes, identity pose. A mesh remove tombstones
the id. The snapshot therefore returns all persisted keyframes, tiles,
chunks and layers for a place, live room or not.

**Coarse first.** `GET /scenes/{id}/lod` (alias `/places/{id}/lod`) returns
`{version, mesh: [{level, triangles, path}], photoMax}`. Level 0 is at most
50 000 triangles (vertex clustering), level 1 all persisted chunks,
undecimated. A cold manifest builds only level 0 and counts level 1, which
is packed on its first GET. The web viewer gives the manifest and level 0
1.5 s together, then falls back to per-chunk reads. GET the
scene base plus `path` (`/lod/mesh/{level}`) for concatenated v1 mesh add
packets in place coordinates. Levels cover chunks up to `version`. Load
later chunks individually. `GET /previews/{version}?max=N` (N ≤ `photoMax`, 320) returns the same T2KF keyframe with a smaller JPEG.

**Upload diff.** After a scan, `POST /captures/bundles/{bundleId}/diff` with
`{scanId, files: [{path, bytes, sha256?}]}` answers `{have, live, videoPieces}`. `have` lists offered
archive members whose name, size and lowercase SHA-256 match bytes read from
storage. Unhashed entries always travel. The phone records the digest of each
omitted file in the archive inventory. The pipeline checks it again before filling a hole.
Preview video and downsampled depth never count as archive members. `live` itemizes that evidence:
`keyframes` `[{id, ms, version}]` (`ms` is the phone frame clock, null for
start views), `meshChunks` `[{id, anchor, version}]` and `depthFrames` (the
keyframe ms; depth is stored inside each T2KF keyframe). The archive always
keeps `mesh.ply` because preview chunks may cover only part of the final mesh.
Another installation's scan, or a body `scanId` other than the bundle id, holds
nothing. A failed diff uploads the whole archive.

Only after a reply with `videoPieces: true` does the phone hash the finished
movie and offer its individual ranges in a second diff. Without this flag
the phone sends the whole movie. A range travels as `rgb.mov.part_%08d`,
indexed from zero in 4 MiB steps. While recording, only full pieces at
least 8 MiB behind the growing end may be sent. At Stop, the final archive
includes changed or missing ranges and the short tail. The manifest keeps
one `rgb.mov` entry with the finished size and whole-file SHA-256. Archive
ranges take precedence over live copies. A missing range, wrong length
or mismatched joined digest triggers full archive recovery.

**Live segments.** While a scan with a live room records, the phone uploads
finished, never-rewritten members (`depth_*`/`smooth_*` `.f16`/`.u8`, model
`still_*.jpg`) and eligible movie ranges as segments. Each segment is a USTAR of
whole members with 512-byte headers, padded data and two trailing zero
blocks. The segment limit is 8 MiB.
`PUT /captures/bundles/{bundleId}/segments/{segmentId}` with `{members: [{path,
bytes}], bytes}` returns `{segment, upload}` with one presigned part (`upload` is
null once complete). PUT the bytes, then `POST …/complete` with `{parts:
[{partNumber, etag}]}`. Only the installation that owns the live scan may add
segments, and a repeated PUT with the same id recovers the same upload. A stored
object of another size is marked `error` and never held. The API reads completed non-photo objects to cache
verified hashes during recording. The diff verifies uncached rows within
its storage deadline. The phone uses one to four concurrent uploads under
the shared room budget. Cellular movie uploads require explicit permission.
The frame log still travels after Stop. A segment
that never completes holds nothing, so its members simply travel in the archive.
Each registration sweeps up to eight unpromised uploads or objects idle for
24 hours. A positive diff pins its segments even if the phone goes offline
before starting its archive. A bundle can hold up to 4096 segments (32 GiB).

**History.** `POST /places/phone/history` with `{scanIds, captureIds,
cursor?}` returns `{scans: [{scanId?, captureId?, placeId?, name?,
startedAt, simulated?}], nextCursor}`, newest first, 50 per page. Rows come
from the installation binding and from offered ids, each authorized on its
own. A shared key with neither gets an empty page. A row from before
binding (no device) is returned for an offered id only to a phone key that
names an installation, and only if no other installation holds it. That
first lookup claims the visit and its archive for the installation
(claim-once): afterwards the same UUID from any other installation, or with
no header, answers nothing. The app offers only ids from its own local
records, so the claim is trust on first use; a UUID that leaked before the
owner's first lookup cannot be told apart.

**Freeing the phone.** `POST /places/phone/stored` with `{captureIds}` (at
most 25) returns `{captures: [{captureId, bytes}]}`: the scans whose raw files
the phone may delete. A scan is listed only while storage holds its complete
archive and every live segment that archive left out, each at its recorded
size, and the archive is known to open: a build finished its first step, or the
scan has no build and no live segments and its own index matches the members
and size in storage. The phone checks `bytes` against its own
finished upload, writes `stored.json` beside the manifest, then deletes the
recording and the staged upload. The record, name, place, thumbnail and small
surface stay, so the scan keeps its row and opens from the server. No answer,
or a scan left out, deletes nothing. Builds from before this one treat a
cleared scan as damaged, so do not install an older build over it.

**Deletion.** Owner only (write token). `DELETE /scenes/{id}` and
`/places/{id}` soft-delete a place with its visits. `DELETE
/scenes/{id}/scans/{scanId}` (or `/places/...`) soft-deletes one stopped
visit and hides its keyframes, chunks, per-keyframe tiles, previews and
sensor. `POST …/restore` undoes either within seven days, after which it
returns 410 `purge_due`. `GET /scenes?deleted=true` lists deleted places with
`deletedAt` and `restoreUntil`. Ids and revisions are never rewritten.
`python -m app.scripts.purge_deleted --apply` removes what is older than
seven days. Shared elements such as `tile:place` remain. The one immediate
removal is the provisional place a direct visit opens before it matches: once
its only visit and sensor join the matched place, the empty shell (scene
version 0, nothing published, no other visit or sensor) is deleted at once.
Nothing schedules the purge yet; an operator runs it.

**Uploads.** A bundle upload with no register, presign or completion for 24
hours is abandoned. Parts and complete then answer 410 `upload_expired`.
Treat it as final and re-PUT `bundle-upload` with the same bundle id to
restart on the same row. A different archive size also restarts it. Every
bundle registration sweeps other stale uploads, so one cannot block the rest.

### Optional scan photos

With `HEX_PHONE_PHOTOS=1`, a successful segment registration response adds
`X-Hex-Phone-Photos: 1`. A v1 recorder waits for this header on
an ordinary registration before picking photos. No extra probe is required.

One separate USTAR segment per view contains `photo_00000012.jpg` then
`photo_00000012.json`, for example. The eight digits are the index in
`frames.jsonl`. The JSON object has `frame` (the committed frame row with
pose, intrinsics and references to the same indexed depth and confidence)
and `sha256` (lowercase hex of the JPEG). Normal installation ownership,
one-part upload and 8 MiB limits apply. The uploader keeps only the newest waiting photo and prioritizes
it over ordinary depth and movie ranges. The picker measures available
throughput and encoded size, suspending picks when it cannot project
120 delivered views in four minutes. Stop discards unfinished photos.

The archive diff pins only sets of 120–350 complete photos for rebuilds
when enabled. Other sets expire with unused segments. Photos never appear
in `have` or fill archive holes. After a failed diff, complete sets remain
usable until the ordinary sweep. The worker applies the same count gate
before downloading photos beside required segments as
`live/<segment-id>.hexphoto` for `photo-mesh` only. Missing optional
objects never trigger archive recovery. See the [selection and fallback
rules](CAPTURE_BUNDLE.md#optional-scan-photos-for-real).

## Modeling worker extension

Only the modeling harness may write `agent/*` elements, through an independently reviewed version commit or a rollback to a committed version. The reserved IDs are `agent:model:<key>` on `agent/shell`, `agent/big`, `agent/small` and `agent/movers`. Generic revision writes cannot use these IDs or layers. The retired `agent` slot and scripted objects stay hidden on replay.

All `/scenes/{sceneId}/agent` routes require the same HTTP operator credential. GET the root for recent steps, versions, queue and lease. POST `/tasks` with `text` for a nudge. The worker uses POST `/claim`, `/steps` and `/versions`. GET `/versions/{version}` for the immutable proposal, evidence, scores and source. POST `/rollback/{version}` to append a restore and invalidate the lease. Model numbers belong to the place. The accompanying revision numbers belong to the v1 state stream. See the [runner notes](agent-runner.md) for the review rules.

GET or PUT `/scenes/{sceneId}/agent/enabled` uses `{"enabled": true}` or `{"enabled": false}`. The scene list, scene detail and agent status expose `agentEnabled`, which defaults to true. Disabling revokes the lease and returns 409 (`agent_disabled`) on claims, steps and publications. The runner stops without scheduling a retry. Re-enabling allows a fresh claim on the next eligible poll. Pending tasks, reservations and committed versions survive.

Publish reliable v1 deltas only after committing. The viewer treats a model delta as a signal to reload the authoritative API snapshot. When the first evidence reference is `agent/triangles-v1`, fetch the immutable authenticated element preview. Every 48 bytes is one triangle with three little-endian XYZ float32 vertices in scene metres, each followed by four sRGB RGBA bytes (opaque). Parts provide a fallback envelope. Live clients recover missed publications and operator restores from the scene head.

Object field `meshFormat` defaults to `triangles-v1`. For `photo-v1`, the first evidence reference is `agent/photo-v1`. The same authenticated preview endpoint serves an ATX1 file in `meshBase64` after base64 decoding. Keep the envelope until the asset is ready. The pose in the preview places its geometry directly in world space.

| Offset in bytes | Little-endian content                                                                      |
| --------------- | ------------------------------------------------------------------------------------------ |
| 0               | ASCII `ATX1`                                                                               |
| 4               | Four uint16 values for depth width w, depth height h, texture width W and texture height H |
| 12              | Seven float64 values for camera position XYZ in metres and quaternion XYZW                 |
| 68              | Four float64 values for fx, fy, cx and cy in texture pixels                                |
| 100             | w × h uint16 axial depths in mm, row-major                                                 |
| 100 + 2wh       | (w − 1) × (h − 1) face mask bytes, row-major                                               |
| After mask      | One zlib stream of exactly 3WH bytes of row-major top-left sRGB RGB8                       |

For depth sample (x,y), use UV ((x+0.5)/w, (y+0.5)/h). Rotate and translate the camera ray ((uW−cx)/fx, (cy−vH)/fy, −1) times axial depth in metres. At top-left index a of each cell, mask bit 0 selects (a, a+w, a+1) and bit 1 selects (a+1, a+w, a+w+1). Other bits are reserved and must be zero. The depth grid is 2×2 to 160×120. Textures have at most 1,920 pixels per side and 2,073,600 pixels total. The checked mesh may contain only triangles passing the classical depth discontinuity rule.

An optional reliable `hint` from a worker carries a JSON `text` string up to 240 characters requesting another view. It never changes recording, quality, billing or permissions. Ignore untrusted senders.

## v1.8 · Pairing a phone with a place

HTTP only. Binary packets and the golden vectors stay v1.

- `POST /places/pairing` (operator) with `{name}` makes a new, empty phone place
  and answers 201 `{placeId, name, code, link, expiresAt}`. `POST
/places/{placeId}/pairing` (operator) answers the same for an existing phone
  place; an operator place answers 409 `place_not_phone`, so pairing never
  opens an operator room to the phone key. Both answer `Cache-Control: no-store`.
- `code` is eight Crockford base-32 characters shown as `ABCD-EFGH`, valid for
  ten minutes and once. A new code for a place retires its unused ones. `link`
  is `hex://pair?code=ABCDEFGH`, also drawn as `qrSvg` (inline SVG). Only a SHA-256 of the code is
  stored, the code is never in a URL the API serves and no error repeats it.
- The phone POSTs `/places/pairing/redeem` with `{code}`, its phone key and
  `X-Hex-Phone-Instance` (required). It answers 200 `{placeId, name}`. Unknown,
  used and expired codes all answer 404. Redemption is rate limited per client
  (5 a minute). The phone then names `placeId` on `POST /places/phone`, as for
  "Scan here".
- The first visit to a place with no registered visit sets its frame (`result:
"new"`, method `origin`), on admission with keyframes or at Stop. Later direct
  visits register against it as before. Without pairing, the same-place match
  (v1.6) stays the fallback.

## v1.9 · Immediate scan surfaces

**Admission.** Explicit New sends `choice: "new"`, `provisional: false` and
the first available T2KF on the start POST. A targeted phone sends
`placeId`, `provisional: true` and its first view. Under the place lock, version
zero with no other visit and a valid view can establish the origin immediately.
Both founding paths return a final `new` grant. A retry uses the original
scan UUID.

**Revisits.** A pending grant has identity `preview:<sensorId>` in the
authorized room. It can publish data only. A phone uses this identity only
for its named target, in parallel with the v1.6 burst and match. An older
server's pending sensor grant must wait for match. Only accept `depth` and
`surface.v1` from a preview participant. Its camera poses are local to this
visit. Workers ignore the entire identity. Viewers draw a separate group
in an inset, outside place coordinates, history and replay. No local data
is written to the place.

After match, the phone leaves preview and joins as `sensor:<sensorId>` with
the final grant. The viewer refreshes the authorized snapshot on participant
changes and applies the resolved scan pose once to the local group. Normal
sensor packets are already in the place frame. Discard unresolved groups on
disconnect and clear stale pairs, textures and outstanding decodes on
reconnect, a placement correction, retirement or Stop.

**Reliable pairs.** Send the v1 80 × 60 millimetre `depth` packet and the
matching small JPEG before awaiting video publication. The first two placed
samples use `still` for buildup. Subsequent samples and all local previews
use `surface.v1`, reliable JSON with the same `{ms, k, pose, jpeg}` fields.
The JPEG is unrotated sensor-space sRGB, at most 320 pixels wide. Reduce
its size until the entire message is below 15 KiB or skip the pair. Sample
two to five times per second during Scan as capacity allows. On viewer arrival, direct the latest
complete pair to that viewer with `surface.v1`, even for a startup sample.
Only `still` is eligible for worker storage. Buildup acknowledges decoded
pairs directly to the sensor with reliable `still.ack.v1` (decimal exposure
`ms` in UTF-8). This confirms receipt, not storage. On reconnect the phone
uses fresh exposures for unacknowledged startup slots. A new room SID,
a different sensor or an older worker without receipts needs both slots.

Match by authenticated participant, connection and exact integer `ms`, in
either order. Keep up to 48 unmatched times per connection and 12 textured
grids overall. Depth tests let overlapping mesh fragments replace depth
surfaces while the rest of each grid remains visible.

**Discovery.** A visible Places list reads `GET /api/v1/scenes/starts`
with its existing operator or scoped browser credential. The response is
up to 16 recent `[sceneId, scanId]` pairs, newest first, from an overlapping
eight-second window. Stopped, deleted and unnamed provisional visits are
excluded. Check 350 ms after each reply, slowing to two seconds after a
minute without a new start. Keep the five-second room presence check for
recovery.

**Local simulation.** Run `node tools/bench/instant.mjs` for 24 simulated
starts in Chromium. A red triangle must colour the centre pixel and the next
accepted view must turn it green. The measurement includes WebGL readback.
The viewer is already in the room. Grant, join and delivery use seeded
uniform delays of 200–500, 200–700 and 50–250 ms respectively. These are
estimates. The fixture uses pre-encoded JPEGs. Use `--loopback` to omit
the delays or `--cpu` for a single ray-traced pixel without a browser, GPU
or display refresh. Neither mode measures phone capture or production latency.

## v1.10 · Progressive mesh and browser geometry

**Mesh coverage.** By default a recording phone sends at most one reliable
mesh message per 100 ms, including removes. On `mesh.preview.v1` concatenate
one to four complete v1 mesh adds (same framing as a mesh level, no count).
Each covers one unseen part with at most 90 triangles. Cluster nearby vertices
or sample whole faces. Visit new anchors first, then their remaining unseen
parts, before spending a turn on detail. Keep the whole message below 15 KiB.

The full 300-face part (or shorter tail) follows on `mesh` as a v1 replace
with the same sensor and anchor ID. Replace is an upsert even for a viewer
that missed the preview. Only full packets satisfy pending merge replacements.
The preview topic is ephemeral. Ignore it for buildup, replay, upload and
archive. Older clients can ignore it and receive full parts as usual.
New viewers coalesce by sensor and anchor, build at most four live chunks per
layer per frame and keep the last drawn surface until its replacement draws.
A preview cannot overwrite a full part. Real keeps depth behind overlapping
mesh and promotes projected thumbnails to full images per cell.

**Fused surface.** Topic `shape.v1`, reliable, from a `worker:` participant to viewers only: one
byte with the length of the sensor id, the id in UTF-8, then one v1 mesh packet (`add`, `update`
or `remove`). The live builder fuses all of a recording phone's depth into one surface and sends
what changed as whole blocks of space. The anchor is the block's place: 11 bits x, 10 bits y,
11 bits z, each counted from the middle of its range. It is never below 2^21, so it never meets
a phone's own batch numbers. A newer block replaces all of the older one, and a remove means the
block is empty now. The same bytes are stored as `mesh:<sensor>:<anchor>`. While these come, a
viewer ignores that sensor's `mesh` and `mesh.preview.v1`, and goes back to them after 20 s
without one.

**Corrected path.** Topic `path.v1`, lossy, from a `worker:` participant to viewers and workers, after each
depth the builder fused: JSON with `sensor`, `ms`, `told` and `centre` (three metres each), `swing`
(xyzw) and `factor`. A phone's own path can come out short, so the fused surface and the stored photos
stand on a corrected one. A viewer draws the phone's live camera, video and stills there too, and Draw a live phone's picture (by its capture time): place
`centre + factor * swing(place - told)`, turn `swing * turn`. No message, no change. The phone itself,
its recording and the finished build keep the phone's own poses.

**Finer depth.** Topic `depth.fine.v1`, reliable, five a second while a scan records, from the
phone for the fused surface: `<BQHH11f` (version 1, exposure ms, width, height, pose, lens as
fractions of the picture), then a raw deflate stream. It holds two planes, all low bytes and then
all high bytes, of one 16-bit code per depth. 0 is unknown. Otherwise code - 1 is the signed step
in units of 2 mm from the last known depth in the row, folded (0, -1, 1, -2, 2 ...); a row starts
from the first known depth of the last row that had one. After the planes comes one bit per depth,
lowest bit first: 1 where the confidence is high. Send medium ones with 0 and leave low ones out.
Use 128 x 96, or the largest smaller size that keeps the message below 15 KiB. The pose is in place coordinates.
While these come the builder does not fuse the 80 x 60 `depth`, which stays for the pictures.

**Estimated geometry.** Topic `geometry.v1` carries one UTF-8 JSON object
below 15 KiB. For example, a producer can construct the envelope with
`JSON.stringify({sensorId, estimated: true, packet: btoa(binaryString)})`.
The packet is standard base64 of one unmodified v1 pose (lossy) or depth
(reliable, normally 80 × 60). Use the named sensor's frame clock, scene
coordinates and aligned depth. The flag must be the JSON boolean true.

- Check the authenticated participant. Only `worker:vision` may act for
  another participant. A WebXR sensor may name itself as `sensor:<sensorId>`.
  Reject all other identities, unknown or retired sensors, and any inner
  packet kind except pose or depth. Buildup checks the scene's operator
  `/sensors` roster, refreshed every three seconds. Reject estimates until a
  successful read, on failure or when the cached roster is six seconds old.
  This extension grants no permission to mint a worker identity.
- The sensor still supplies its own video, `frame`, `budget` and optional
  startup `still`. Pair in that sensor's normal queues with the same timing,
  interpolation and quality checks. A still takes its own pose and the
  exact matching depth. Older receivers ignore the new topic.
- A keyframe with estimated depth or any estimated pose used in its fit
  has `provenance: "inferred"` and appends `"estimated:true"` to
  `evidenceRefs` after its sensor ID. Any tile containing such a frame
  carries the same marker after the keyframe IDs, including refinements.
  Measured frames keep their usual provenance. T2KF and binary v1 stay unchanged.

**Browser cameras.** A sensor of kind `browser` publishes the same video track
and topics as a phone. JSON fields it adds, all optional for a receiver:

| Topic    | Field      | Meaning                                                             |
| -------- | ---------- | ------------------------------------------------------------------- |
| `frame`  | `color`    | `bt709-full` (Chromium) or `bt601-video`. Absent: full-range BT.601 |
| `frame`  | `rotation` | Always 0, because frames are drawn upright before encoding          |
| `budget` | `fixed`    | True for a camera that stays put, such as a laptop                  |
| `budget` | `estimate` | True while it needs positions worked out from its video             |

Topic `motion` is lossy JSON `{ms, g, r, screen}` from the device's motion
sensors. A moving browser without WebXR has no pose of its own. `worker:vision`
estimates pose and depth for it and names the frame by its exact `ms`, seconds
later. Buildup therefore keeps 8 s of that sensor's frames and pairs on the
exact `ms`. The GPU behind it sleeps between scans and takes about 20 s to start.
On `estimate` the worker wakes it and sends that sensor reliable JSON
`{"ready": bool}` on topic `vision`: once at once, and again when it is up, or with
`null` when it will not start. On a place someone already has, the page starts its scan then. A
visit to `/scan` records at once, and the live view begins when the worker is up. WebXR sensors send measured `pose` and `depth` like a phone. The
vision worker skips fixed cameras.

**Simulated room benchmark.** With Swift on PATH, run
`node tools/bench/instant.mjs --room` from a checkout containing the pre-change
commit `a2248bbfe`. Compare the full-only Swift schedule and that commit's
web layers to the progressive path. Each of 24 paired runs starts with 95
available chunks on one continuous wall and an already connected viewer.
The first send is at time zero. Simulate ordered 50–250 ms delivery, 10 Hz
sends and 60 Hz frames, adding measured CPU processing time. Use `--loopback`
to remove delivery delay. Rasterize visible Real triangles onto a 380 × 100
grid. Count the union of covered pixels relative to the final wall. Full
detail requires every pixel, all 95 full meshes and a 640 px projection
bound on each. A local keyframe supplies 160 and 640 px JPEGs. The CPU
reference invokes draw callbacks after sampling each surface. It excludes
ARKit, pairing, API latency, GPU rendering and physical display refresh.

**Phone uplink budget.** The phone samples publishing ICE round trip,
reliable queue age, delivered segment bytes, upload failures, power,
heat and frame drops. It accepts optional `pressure` from authenticated
workers (`{"lagMs": 3500}` for 3.5 seconds of unsaved work). Old rooms
can omit this feedback. The phone prioritizes pose and shape (up to
30 messages/s), instant pairs and sharp views, then video quality
(0.5–6 Mbit/s, 640–1920 pixels wide), ordinary depth and movie pieces.
See [live capture](LIVE_CAPTURE.md) for thresholds. The following
benchmark compared the earlier fixed and adaptive mesh senders.

Run `node tools/bench/instant.mjs --room --adaptive` with Swift and uv for
the paired progressive comparison. On 2026-12-27, off → on medians over
24 simulated walls were 117 → 117 ms to first coarse pixels, 11.98 → 6.97 s
to full detail and 150.5 → 150.5 ms pose to CPU draw (p95 250 → 250 ms).
Both sent 119 messages. The simulation assumes 1 ms publishes, 1 Hz viewer
pings, 400 ms worker batches and 150 ms each way for worker feedback.
A separate real-time replay of each trace through `MeshArchive` saved all
95 chunks to temporary SQLite. Median batch write was 25.2 → 27.6 ms and
receipt to save was 225 → 229 ms including batching. This excludes production
HTTP, Postgres and room transport.
