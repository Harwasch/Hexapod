# 0025. Keep live object poses separate from the owner's model

Modeling and Simulator changes approved 2026-12-27.
All scene routes below are relative to `/api/v1/scenes/{id}`.

Use only visible floor objects from the latest committed [agent model](../mcp-tools.md#objects)
with a box and a footprint. Exclude shell, hidden, hinged and `movable: false`
objects. Treat class, movable and hinge as agent guesses unless pinned by the
owner. Class is a label only. A hinge hint disqualifies free floor motion.
Allow `movable: true` for observation and `movable: null` only on evidence
of an actual move.
A plain scan has zero candidates. Even if a camera sees a change, emit no
object observations or move claims there.

## One live element per place and key

Reuse `scene_elements`, `scene_events` and `scene_versions` for atomic writes,
replay and room recovery on the [place clock](0024-lasting-places.md). Add an
optional typed `livePose` to element JSON and extend the source enum. Regenerate
OpenAPI and TypeScript at implementation time. No SQL migration or backfill.

- Reserve `id: live-object:<key>`, `layer: live-objects`, `source: live-object`.
  Copy `class` from `agent:model:<key>`. In `livePose`, store `key` (string),
  `agentVersion` (integer model number when linked) and `elementVersion`
  (integer scene revision of that agent element). The live row gets its own
  scene `version`. Unrelated model changes leave the link valid.
  Store that revision's exact `box` in `livePose`. Box yaw is a smallest-area
  fit, ambiguous on near-square objects. It conveys no front direction and
  can flip 90° and swap width and depth on a reshape. Solve turns relative
  to that exact box. Never compare yaw across element revisions.
- Element `pose` is the absolute oriented box centre and rotation in right-handed
  place metres, seven finite numbers `[x,y,z,0,sin(a/2),0,cos(a/2)]`. Yaw
  `a` ranges over `[-π,π)` radians and turns +X toward −Z about +Y. Zero aligns local
  and place axes. `bounds` holds world min XYZ then max XYZ in metres.
- In `livePose`, `state` is a string enum defined below. `since` and `lastSeen`
  are UTC ISO instants of first and latest confirmation of this pose.
  `confidence` (float 0–1) estimates the probability of the correct key and
  centre within 5.08 cm, calibrated on separate development trials. Withhold
  the pose if yaw is ambiguous. Confirmed poses have `provenance: inferred`. Other
  states carry the last pose for inspection with `unknown` provenance and zero
  confidence.
- Keep only `evidenceRefs` strings `<sensor UUID>:<frame ms>` for empty,
  object-occupied and settled views in that order, plus integer `calibrationVersion`
  and string `solverVersion` in `livePose`. Compare each registered fixed
  camera's own recent real views in memory. Wait for the [people detector](../live-people.md)
  to confirm people have left before solving. One camera and the floor plane can
  resolve position and yaw. Discard frames after comparison. Store no people
  images, object crops, descriptors or track IDs.
- Nothing in an object row or `object-pose` event may say who moved it: no person
  or pet ids, no `seen-` element ids, no references to people rows or their
  entered/lost events, and no people counts. The waiting-for-people check is an
  in-memory gate only. The API rejects `live-object` writes that reference any
  people element or event, and a test checks this.

## What counts as a move

First confirmation creates `observed`. A settled translation or turn beyond
measured jitter sets `moved` and resets `since`. Only this transition emits a
move. Agreement refreshes `lastSeen` and evidence silently. Conflicting views
or lost calibration set an existing row to `unsure`. Fresh confirmation of
the last pose restores `observed`. Never infer removal from occlusion.

While `unsure`, keep displaying the last confirmed pose marked old, with age
from `lastSeen`. Uncertainty never moves the object back.

On publication or restore keep unchanged elements. Retire a changed or
missing element's live record immediately. Version one has no re-linking,
`orphaned` or `relinked` state. Even a 0.5 m chair shifted 3 cm on both
axes scores only 0.79 overlap. Wait for a fresh sighting of the new model's
key, even when a key returns. Never count a rebuild as movement.

An owner edit retires the affected overlay in the same transaction. The
edited object becomes the new baseline and tracking continues from there
unless excluded (including hidden or `movable: false`).
Only the owner controls `offset` and `POST /agent/versions/{n}/edits`. Live
and simulated poses never enter that save path.

## Delivery

Require API `LIVE_MOVED` (`off` by default, founder-only `owner` or `on`),
current owner consent (`agentEnabled`) and working `LIVE_PEOPLE`. Refresh
the proposed `X-Live-Moved: on` grant via `GET /sensors` every three seconds.
Fail closed on missing permission. On withdrawal, clear buffers and retire overlays.

**With `LIVE_PEOPLE` off there are no moved objects either.** A move is only
solved once the people detector says the room is clear, so without it the
worker publishes no object observations or moves, whatever `LIVE_MOVED` says.
The owner may choose to leave people detection off; moved objects then stay off.

The change worker uses operator-only `POST /versions/batch` at most once a
second per place, up to 128 operations. Batch each transition's conditional
upsert with an `object-pose` event referencing the live ID in `elementRefs`.
Its payload carries source, state, previous/current pose and evidence refs.
Under the scene lock recheck flags, consent time, eligibility, model and
calibration versions, observation order and live `expectedVersion`. Reject
stale batches with 409 and reload. Only the API reconciles model changes.
Coalesce unchanged confirmations to one per key per hour.

Scene viewers read `GET /snapshot`, `/elements` and `/events` with `at` and
`as_believed_at`, and `GET /versions` with the latter. Use observation or
transition time for `effectiveAt`, commit time for knowledge. After commit,
broadcast reliable worker [`state`](../live-protocol.md) upserts and events in
revision order. Fetch a snapshot on join, seek, gap or model change.

Web and Simulator join by key and element revision. Show Live, age and confidence
for `observed` and `moved`, and mark the held pose old for `unsure`.
Use the delta `livePoseTransform × inverse(modelBoxTransform)`. As defined in
[the object contract](../mcp-tools.md#objects), `modelBoxTransform` is the
box with the owner's offset already applied. Apply the delta once to the
offset-adjusted mesh from `GET /agent/versions/{n}/elements/{key}/mesh`.
Both box and route already include the offset. Web draws built geometry
with the offset as its node matrix, so use delta × offset × geometry there.
Never apply the offset twice. Ignore a live pose while that object has an
unsaved Simulator edit. Show the gap behind it without inventing a surface.

## Simulator reset

Join `GET /sim/manifest` by id `agent:model:<key>`. The manifest version on
each object is the element revision. A version of 0 means the shape changed
after conversion. In that case the browser builds stand-in solids from the
current mesh. Apply the same delta after the owner offset to those solids
and to matching as-built parts. Convert position to `(x,−z,y)` and rotation
with `quatToPhysics` in `physics/frame.ts`. Yaw `a` about +Y becomes yaw
`a` about +Z with the same sign. MuJoCo takes quaternions as `[w,x,y,z]`.

Reset means once per Run press. Before starting, check each live pose for
overlap with a wall or another visible object. On overlap use that object's
model position, including the owner's offset, and mark it not live for this
run so physics cannot push it out of the overlap. Recheck after fallback.
Use one snapshot for physics, route planning, drawn objects and all three
tries. Later observations wait for the next Run. Label runs Simulated.

## Lifetime and release

Object poses are not data about people, so they do not expire. The current live
pose stays until a newer sighting, an owner edit or a model change replaces it;
a moved chair never snaps back on a timer. Viewers show its age from `lastSeen`,
so an old pose reads as old. Move events stay in the place's history like other
scene events and follow the existing place retention (deleting the place).
The 24-hour people expiry (`LIVE_PEOPLE_RETENTION_HOURS`) does not touch
`live-object` rows, and a test checks that.

Freeze thresholds before testing unseen rooms, cameras and objects. For
**at least 18 of 20 moves**, the viewer must receive the correct key within
**5 s** of the object settling, with centre error **≤ 5.08 cm**. Include
single-camera turns, report wrapped yaw error and count abstentions as misses.
Allow **at most one false move per simulated day** under traffic, occlusion,
lighting changes and rebuilds, and **zero object claims on zero-object places**.
Exercise consent withdrawal, racing edits, retirement and fresh sightings, replay, and that people expiry leaves objects intact. Keep
the flag off until all gates pass.
