# Scene room v1.6

All scene and library HTTP reads use the same operator bearer credential as
writes, including the index, previews and historical evidence. Room grants
are for LiveKit. In the installed SDK, data publication is a single permission
for all topics. Check the authenticated sender on **every** packet. Accept
only `pin` and `ping` from viewers. In particular, ignore viewer state,
sensor reports, changes and scheduler messages.

A scene UUID selects LiveKit room `scene-<sceneId>`. Obtain a short-lived grant from
`POST /api/v1/scenes/{sceneId}/token` with role and, for a sensor, sensorId. The
server assigns identity `sensor:<sensorId>`, `worker:<uuid>` or `viewer:<uuid>`.
Use the authenticated participant identity for routing, never a payload's claim.
Sensors publish one camera track named `video`. Workers subscribe and write derived
state. Viewers subscribe and publish control data only. No microphone. Times are
Unix milliseconds. Use the lowest round-trip clock sample to align remote frames.

Sections v1.1 through v1.6 are cumulative. The binary version byte stays at 1.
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
| budget | sensor          | level, pin (preset or null), simulated (boolean)               |
| change | sensor          | ms, difference (mean absolute 8-bit luma change)               |
| state  | worker          | version (increasing scene revision), ms, op and payload below  |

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
depth (same ms) on up to two Scan frames about 400 ms apart. Fields are `ms`,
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

Agent objects use the same versioned state, bounds, evidence and provenance
as Live movers. The layers are `agent/shell`, `agent/big`, `agent/small`
and `agent/movers`. Committed instances reference an immutable
`library/instances/<version>/<id>` first. Resolve that revision at replay.
All additions since v1 are cumulative. Packed messages retain version 1.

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

## Modeling worker extension

All `/scenes/{sceneId}/agent` routes require the same HTTP operator credential. GET the root for recent steps, versions, queue and lease. POST `/tasks` with `text` for a nudge. The worker uses POST `/claim`, `/steps` and `/versions`. GET `/versions/{version}` for the immutable proposal, evidence, scores and source. POST `/rollback/{version}` to append a restore and invalidate the lease. Model numbers belong to the place. The accompanying revision numbers belong to the v1 state stream. See the [runner notes](agent-runner.md) for the review rules.

The API reserves element IDs starting with `agent:model:`. Persist before publishing reliable v1 upserts and removals. Oversized deltas use the existing refresh path. When the first evidence reference is `agent/triangles-v1`, fetch the immutable authenticated element preview. Every 48 bytes is one triangle with three little-endian XYZ float32 vertices in scene metres, each followed by four sRGB RGBA bytes (opaque). Parts provide a fallback envelope. Live clients recover missed publications and operator restores from the scene head.

An optional reliable `hint` from a worker carries a JSON `text` string up to 240 characters requesting another view. It never changes recording, quality, billing or permissions. Ignore untrusted senders.
