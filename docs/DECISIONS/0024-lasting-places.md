# 0024. Keep one scene clock for the life of a place

A scene now represents **one place**. The scene UUID remains the coordinate
frame, API address, room name, object library namespace and revision sequence.
This preserves existing bookmarks, fixed-camera calibrations and replay links.
A recording has its own UUID, time interval, phone sensor, rigid transform into
that frame, registration result, method, residuals, archive and build. A phone
starts a new sensor identity per visit. Fixed cameras remain attached to the
place. Keep improving applies to the whole place.

## Migration and rollback

`0043_places` follows `0042_t5`. Within the migration transaction, copy every
old scene to one scan, using the scene creation time, earliest registered phone
if available and identity transform. Preserve each stop, quality, capture and
job link. Give a legacy null scan ID an internal UUID and remember that the
old field was null. Leave scene, sensor, calibration, evidence, revision and
event IDs intact. Existing rows start without a GPS centre. No historical
device locations are inferred. Old rooms can still receive an operator move
if their RGB-D previews support registration.

Fly runs migrations before replacing the API machines. Keep the nullable
`scenes.scan_id`, `stopped_at`, `quality`, `build_job_id` and `capture_id`
columns in 0043 so the previous API can still query scenes during rollout.
The new API reads and writes recording state only in `scene_scans` and never
writes those five columns, so any write to them is an old machine. 0043
shipped on 2026-12-20 (commit 4fcaafce8) without a trigger, and a released
migration is never edited (`tests/test_deployed_migrations.py` pins its
hash). `0044_live_r13` therefore creates the `scenes_legacy_sync` trigger,
runs the repair once for old-machine visits written while 0043 ran alone, and
from then on mirrors each such insert or change into `scene_scans` as it
happens (it never raises into the old writer; a failure logs a warning).
`hex_reconcile_legacy_scans()`, also run by
`python -m app.scripts.reconcile_legacy_scans`, repeats that for every
identifiable legacy visit and fills only missing fields, so it is safe to
re-run. Run it once after the rollout, then drop the columns, trigger and
functions in a later migration once all machines and rollback targets use
`scene_scans`. A visit an old machine starts after the backfill gets no
`sensor_id`: a sensor insert cannot be told apart from new code's.

Downgrade repopulates the original columns, including null IDs. After new visits,
0042 has room for one archive per scene. Keep the earliest on the original
scene and split extra archives into separate scenes. Move a phone sensor with
that archive only when no event depends on it. Retain the shared history on
the original room. A downgrade cannot express a shared frame, membership,
match statistics or coarse centre, so the downgrade refuses when a place has
several visits, a visit carries a registration or move, or a place has a
centre. The frozen 0043 downgrade has no guard, so `0044_live_r13` checks
these unless the downgrade stops at 0043; a downgrade started at 0043 itself is
unguarded. 0044 also refuses while any soft deletion,
installation binding or direct join exists (dropping `deleted_at` would show
trash again). Restore a backup instead, or set
`HEX_ALLOW_LOSSY_DOWNGRADE=1` to accept the loss explicitly. The round-trip test exercises populated legacy rows, a second
visit and a moved archive under PostGIS.

## Admission

Use optional, rounded GPS solely to shortlist places within 150 m. Separate
operator and phone-key ownership and simulated and real phone evidence.
Charge the rolling phone budget for each recording, including revisits.
Only the first location of a place persists. A provisional location is
discarded on a successful join. Coordinates stay out of response models and
room packets.

A phone can supply RGB and axial LiDAR depth on both sides of a match. Use
the fixed-camera registration pipeline's SIFT, ratio and depth-edge checks
with metric 3D correspondences. Solve a proper rotation and translation
directly, retaining the first fit as a hypothesis for the longer burst.
Refine by ICP on visually supported points. Preserve scale. Keep the founding
views and a bounded window of recent views to constrain accumulated drift.
The [calibration and held-out walks](../live-reality-measurements.md) define
the operating point. Ambiguous results require a tap. A missing fix, empty
baseline or unsupported fit starts a new place.

The existing iOS target lacks Access WiFi Information. Reading SSID or BSSID
would require a new entitlement. Omit the hint entirely. ARWorldMap would
require collecting, storing and distributing maps of private spaces, then
running the shared tracking session with an initial map while the archive is
already recording. Keep that session uninterrupted. Apply the final transform
to live poses, stills and mesh vertices. Keep original capture coordinates
and upload settings intact.

## Revisions and correction

Registration keyframes are normal versioned photo elements. Build-up replaces
`tile:place` using up to twelve recent admission views. Older frames and
streamed tiles remain addressable. Change detection reloads a measured baseline
across visits. The place owns the refine queue. The agent reuses its checked
library and matches shell panels by class and spatial overlap so an incomplete
sweep cannot delete the rest of a room.

Only an operator can move a stopped scan. Require compatible ownership,
sensor mode and a fresh automatic fit to the destination. Serialize the two
place heads in UUID order. Retire the source sensor and issue a new one in
the destination. Compose the registration with the existing scan pose.
Rebase exclusively supported current keyframes, SPZ previews, box geometry
and checked objects, retaining the archive link. Restore a preceding wall
or object where possible. Shared evidence stays in the source. Invalidate
a mixed admission tile and refit it from the remaining observations when
the worker runs. Append paired departure and arrival events in the same
transaction. Replay can still resolve both the old membership and the old
preview and library bytes at the earlier belief time.
