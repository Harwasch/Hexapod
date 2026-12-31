# DroneMission

Use one spin frame throughout. Coordinates are metres in x, y, z with y up. Timestamps are
seconds on the phone's monotonic clock. Keep a single writer for each flight's guide.

1. Register the drone scan. Keep its scan ID across retries. POST JSON-encoded
   `MissionBody(scanID:instruction:candidates:phoneNorth:heightLimit:)` to
   `/api/v1/scenes/{scene_id}/mission` as the place owner. A plan needs its own north vector in
   spin x,z. Give each candidate a stable ID. Use a fresh request identity when the person edits
   the prompt or any input and discard stale replies.
2. Decode `MissionProposal`. For a question use `prompt`. Otherwise build `draft` with local flight boundaries
   and pass it to `FlightGuard.previewMission`. Draw the returned `MissionPreview.draft`. On a
   press call `FlightGuard.confirmByPersonPress` with that ticket and the current draft. Only the person
   grants flight permission. Mandatory exclusions stay in the mission. Never decode `Area` from
   the network. Its Codable representation is for trusted local storage.
3. Feed `AreaDiscovery.discover` successive complete, sparse `MissionMap` snapshots at fixed
   resolution. Provide measured passage cells for wider openings. Grid coordinates identify
   the minimum x,z corner. Level zero is the launch storey. Missing cells are unknown. Supply
   the reachable centre interval in each cell and incremental battery cost as a percentage.
   Reuse the cutter as the map grows. The cutter splits around unknown islands. A disconnected
   directional edit needs a drawn target.
4. Call `MissionGuide.update` on safety transitions and map changes. Pass usable battery after
   reserve. Deliver `MissionEvents.changes` to `observe` and submit any returned request in a
   separate task using `MissionBody(scanID:request:mission:pictures:)`. Supply only suitable
   JPEGs, up to four at 135,000 bytes each, longest side at most 1,280 pixels. Keep pictures in
   memory. Call `receive` with the original request ID and nil on failure. Keep calling `tick`
   with monotonic time during the request and after touchdown. The fallback deadline is eight
   seconds. Flight and landing continue independently.
5. Show the question's frozen outline, cost, optional local picture and fixed text. Use the question
   ID for voice, touch and web. Forward only an authenticated winning answer to `personPressed`.
   `dontAsk()` mutes this guide. A changed target or expired question needs a fresh press.
   While exploring, pass a changed, non-nil `explorationMission` to
   `DroneExploring.configure(mission:aircraftCeiling:legalCeiling:)` using unchanged ceilings.
   On landing use `plan.missing` and `plan.next`. The explorer still checks route cost and return
   reserve. Start a new guide for the next battery.

FlightGuard checks `Mission.allows(from:to:halfExtents:)` alongside observed free space. Every
sweep must fit inside one confirmed permission including uncertainty and airframe. Sampled
endpoints alone can miss a thin exclusion. No guide response is a stick, a flight phase or
a landing decision.

The server shares the guide budget across all requests for the same registered scan,
including retries and additional batteries on that scan ID. A timed-out model turn keeps
its full reservation. The ledger holds only microdollar amounts.

## Scored sets

From `apps/api`, run `uv run python evals/drone_mission/run_marks.py --client "<command>"` with
the approved model adapter. Each process receives one JSON object with system, content, schema
and images. Images are base64 JPEGs with the numbered plan first. Return only the schema
object on stdout. Set `--model` to the model actually used. Exit code 1 means a mark was missed.

Each written row holds instruction, operation, ordered IDs, direction, excluded IDs, detail and
height. Trailing defaults are omitted. Each simulated moment holds kind, event, phase, usable
battery, cost, coverage, permission to ask, expected ask, optional context and optional label.
Only the inputs reach the adapter.
