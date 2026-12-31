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
5. Compare contact, home error and two-view coverage with ScanSim’s stand-in tracker. Count unusable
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

## Loss audit before tuning

```sh
tools/drone/e2e/loss "$HOME/.cache/drone-scan/out/f/baseline"
```

This separate command uses the Swift toolchain (including clang++), uv and
the local API Python environment. No server or browser is involved. Run the
flights separately with `home`, `factory-centre` or `factory`.
The centre is the default factory pad. The second attempt faces machinery
from the clear aisle at x = 2 m and z = −5 m. Use `report`
on the same output directory. A launch refusal or an early landing stays in
the evidence. Check `outcome.json` for each before interpreting the counts.

- The loss audit and loopback use real DroneTracker estimates. Earlier
  ScanSim coverage used a stand-in tracker. The audit gives the real
  explorer the registered spin and only C's subsequent depth. It offers a
  full-site mission through FlightGuardCore's person press and one full
  simulated battery. The system itself chooses when to land. The loopback
  remains a separate protocol check with a short scripted stop.
- Time advances in 50 ms aircraft steps. The camera samples every second
  step. Each noisy exposure goes directly to an independent tracker and
  through HEVC, a seeded radio schedule, decoder and tracker to the guard.
  Both use the same pad keyframes. Host time cannot change simulated ages.
  The report states the assumed component timings and classification rules.
- Read `loss.md` for the trace schema and a link to each loss picture.
  `home.jsonl` and `factory.jsonl` index paired binary luma planes under
  the site directories. Replay with the matching source revision. Truth
  is for scoring, never for registration or route selection.

### Seed 2 baseline · 2026-12-31

The flight code in `874a2a405` predates G's changes to turning. The home
and centre pad used `9c5bf4fb4`, and the factory aisle used `13fe1aee7`.
All three produced byte-identical traces, outcomes and luma on a second run.
These are real DroneTracker results. Earlier ScanSim coverage used a
stand-in tracker.

| First cause                          | Home pictures | Home share | Seconds | Factory aisle pictures |
| ------------------------------------ | ------------: | ---------: | ------: | ---------------------: |
| Packet loss                          |            31 |       1.9% |     3.1 |                      0 |
| Too few corners                      |             1 |       0.1% |     0.1 |                      0 |
| Camera pivot with little translation |           545 |      32.5% |    54.5 |                      0 |
| Other visual rejection               |            68 |       4.1% |     6.8 |                    100 |
| Guard clearance estimate             |             7 |       0.4% |     0.7 |                      0 |
| Other guard refusal                  |           489 |      29.2% |    48.9 |                      0 |
| Usable                               |           534 |      31.9% |    53.4 |                      0 |

At home the real tracker achieved 0% coarse and 0% close coverage. Every
accepted explorer phase sampled in flight was a turn. Of 207 losses, 193
followed camera pivots and 65 followed body yaw. When gimbal pitch changed
by at least 3° per exposure, 443 of 455 delivered flying pictures lacked
lock. Below that mark 137 of 1,127 lacked lock. Direct raw replay still
lost 459 of 463 during those pitch changes. This association warrants a
controlled test. It does not establish a safe speed.

FlightGuard returned stale on 451 locked pictures and blocked on 38
others beyond the seven clearance estimates. Home landed without contact
after 167.5 seconds of pictures with 76.9% battery remaining. Neither
factory pad acquired an initial lock in 10 seconds, even on raw replay.
There is no airborne factory measurement or full-duration result.
