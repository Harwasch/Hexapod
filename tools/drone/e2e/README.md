# Simulated scan integration

## Plan and seams

1. Run the local mission route with recorded guide responses. Resolve known outlines in
   Swift and require a fresh person press for each battery. Reject an invented area.
2. Keep truth inside the aircraft and scorer. Feed the simulated phone spin to the tracker
   and explorer. Exchange commands, telemetry and video with the Neo 2 loopback peer.
   FlightGuard owns the adapter. A rejected launch or a lost lock is a finding.
3. Drive a question through the local owner session. Exercise both answer paths, including
   a late answer. Reuse the explorer checkpoint after landing. Exercise loss, suspension,
   reserve and obstructed landing separately.
4. Keep original pictures, measured poses and depth together through preview and upload.
   Open the local place in the web client. Use the event log to synchronise the phone
   rehearsal, overhead route, camera and browser recording.
5. Compare contact, home error and two-view coverage with ScanSim. Count unusable
   frames and compare each usable fix against truth at exposure and its stated bound.
   Report incomplete scans as such. Simulation earns no bench keys.

## Run

Use a fresh writable checkout as a non-root Linux user, with the Swift 6.2
toolchain, Node 22.12+, pnpm 10, uv, PostgreSQL with PostGIS, and the Chromium
system libraries. Use an empty directory. The fast gate skips Chromium and
the second battery. The full command also runs both films and six fault cases.

```sh
tools/drone/e2e/run "$HOME/.cache/drone-scan/out/f/quick" fast
tools/drone/e2e/run "$HOME/.cache/drone-scan/out/f/full" all
```

The runner uses the shared compile wrapper when installed. It creates a private
database on a Unix socket, performs migrations, runs the real API on loopback
and removes the temporary server directory on exit. Keep UDP 9003 and 9004
free. Do not use production configuration. No radio, cloud worker, hosted
language model, LiveKit service or real account is needed.

### Evidence

- `place.json` contains the transcript, numbered candidates, grounded outline
  and server-assigned scan ID. The API requires a registered spin and drone
  sensor before it accepts a mission. The phone displays the proposed area,
  confirms through FlightGuard and uses a repeatable simulated spin for
  initialization.
- `recordings.jsonl` is a subset of the mission benchmark replies from
  claude-opus-5-6. Only the selected ID in the adjacent-area reply is rebound
  to the discovered area's local ID. This tests replay and grounding, not
  accuracy on new prompts.
- Each numbered directory holds that battery's preview units, pose log,
  permissions, advice, receipts, checkpoint and private `truth.jsonl`.
  Only the simulated aircraft, deferred camera readout, scorer and film
  use truth. The decoder reads the real adapter's Annex B bytes. The phone
  never calls the simulator's synthetic pose estimator.
- `metrics.json` reports each battery independently. Missing frames never
  reached tracking. Unusable frames reached it without a usable lock.
  `worstRatio` divides body position error at the identified exposure by
  the tracker's reported position bound at age zero. Coarse and close use
  the same two-angle horizontal area scorer as ScanSim. Surface uses the
  reachable-face scorer on the home only.
- `capture.hexcap` is the actual upload. The simulated camera renders
  high-resolution originals after landing at the saved exposure transforms.
  Only continuous visually registered spans are offered to the ordinary
  clock matcher. No unregistered picture gets an invented pose.
- The browser opens the live local place and reloads it after the upload.
  The final view shows the saved scan keyframes. This harness does not run
  cloud reconstruction or train a splat.
