# Scene room v1

A scene UUID selects LiveKit room `scene-<sceneId>`. Obtain a short-lived grant from
`POST /api/v1/scenes/{sceneId}/token` with role and, for a sensor, sensorId. The
server assigns identity `sensor:<sensorId>`, `worker:<uuid>` or `viewer:<uuid>`.
Use the authenticated participant identity for routing, never a payload's claim.
Sensors publish one camera track named `video`. Workers subscribe and write derived
state. Viewers subscribe and publish control data only. No microphone. Times are
Unix milliseconds. Use the lowest round-trip clock sample to align remote frames.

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

## v1.1 · Live elements and beliefs (additive)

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
  previous geometry when present. `revises` on an event points to the
  currently accepted event at the same time in the same scene.
- `/snapshot`, `/events` and `/elements` accept `at` (world time) and
  `as_believed_at` (knowledge cutoff), both timezone-aware ISO instants.
  The default is the latest belief. To correct a removal, batch an
  `occluded` event referencing the removal and a restored element with
  `effectiveAt` equal to the removal time. Later observations keep their
  intervals. `/versions?as_believed_at=...` lists the original decisions
  through the cutoff, including superseded ones.
