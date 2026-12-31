# Simulated survey

## Joined guard and real tracker

Use this checkout in the cloud with full history and the dependencies in
`tools/drone/e2e`. The explorer on the branch matches control `2db0eaff8`.
Use a fresh output root. Compare one isolated explorer commit at a time.

```sh
pilot() {
  python3 tools/drone/sim/linked_batch.py "$OUT/$1" "$2" --guard 70fe4e803 --simulator 70fe4e803 --tracker 70fe4e803 --jobs 4 --stall 0.35 --explorer "$3"
}
pilot base home:1-8 2db0eaff8
pilot blocked home:1-8 9059d586a
python3 tools/drone/sim/paired.py "$OUT/base" "$OUT/blocked"
```

The pilot uses F’s harness from `7faac9177`. In its private build copy it
applies F’s receiver and decoder changes to the joined aircraft. It pins
`DRONE_READINGS=realistic`. This keeps guard, sweep equations, airframe and
real tracker unchanged across arms. The receiver is simulated. Measured
aircraft performance remains unknown. F’s exit status includes stalls and
short travel. Inspect the summary even on a nonzero status.

Compare the median, minimum and eight paired changes in real tracker
coarse coverage. Reject a safety failure or regression. Review each pair
before promoting anything. After a win, reapply just the next candidate
to the winner. The original independent trials share the same baseline.
Check over 40 m and below 35% idle for each home. For `ranch:1-10`, check at
least 100 m per flight before judging coverage.

The summary counts local completed sweeps per flying minute, ticks spent
hovering while waiting for velocity control and direct hover ↔ explore
changes. A strip endpoint is not a local sweep. Each blocked tick counts
once against F’s first reported condition and the actual requested axes.
The explorer itself receives only `.blocked`. It has no access to that
offline classification. Turn gain credits changes in F’s coarse score to
the preceding commanded phase. The scorer samples every 250 ms, so this
timing cannot isolate whether the turn caused a gain. The logger never
feeds the score to the controller.

## Tracker validation

ScanSim runs a fitted tracker model. The recorded replay test below runs
DroneTracker itself. The old stand-in is available only to unit tests. Each result, trace and replay carries its tracker
and planner. Only camera fixes contribute to coverage or the depth map.
Coasting and GPS estimates use the guard's coarse position rules.

The checked-in `tracker.json` is provisional. **Do not use it for a coverage
claim.** Diagnostic runs require an explicit opt-in. A normal shard refuses
a provisional fit. A summary rejects mixed models, old stand-in data and
baseline runs. Set `TRACK_MODEL` to select a different file.

Run from the repository root. The first command needs C’s replay directory
with `full/*.csv` and the paired `path/*.f64` files. The second adds F’s
delayed decoded pictures. Both write the fitted tree even when the held-out
audit fails with exit status 1. Invalid input exits with status 2.

```bash
tools/drone/sim/batch fit replay c.json
tools/drone/sim/batch fit replay linked.json linked
TRACK_MODEL=linked.json tools/drone/sim/batch compare indoor 1 2 comparison
```

Point the second command at F’s unmodified loss directory. It uses
`linked/inputs.json` if supplied, otherwise the three seed-2 files in
the checked-in `inputs.json`. For other recordings pass a manifest
directly or put it next to the JSONL files. Use distinct training and held-out seeds. The first exposure
determines the launch. For example, a manifest can contain

```json
[
  { "file": "home.jsonl", "world": 1, "seed": 2, "heldOut": false },
  { "file": "home-test.jsonl", "world": 1, "seed": 3, "heldOut": true }
]
```

`compare` runs both planners with the same world, seed, model, pilot and
guard. It writes separate `baseline` and `landmarks` directories. Match
rows by seed and battery. Compare `visual / pictures`, contacts, landing
reason and home error alongside the simulated scores. A refused launch
remains a failed run. The planner selector is `DroneExplorer(trackerAware:)`
and defaults to enabled.

### Fit and audit

C’s LongFlights and Outdoor replays record the position at exposure. Join
them to the recorded camera quaternions and velocities, rejecting bad
lengths, reordered times and position mismatches. Worlds 2, 7, 9 and 11
are held out in full, including the high ranch route. All three flights
in the home 6 endurance test stay together. The F reader treats lost
packets as erasures and never credits the raw control for a decoded miss.

The same feature extractor runs on training paths, held-out paths and
live simulated exposures. It projects remembered depth samples into
the image, checks occlusion against a 32 × 18 simulated depth buffer,
and measures independent bearings and spatial spread. The other inputs
include distance, angular speed relative to lateral flow, blur estimated
from image motion and light, contrast, glare, delay, codec, elapsed time,
time without a camera fix and crossing into another room. After training,
only simulated visual fixes add landmarks or reset the gap clock.

A regression tree estimates camera and total availability and log error.
Leaves use one-sided Wilson lower estimates and joint empirical samples of
actual radial error, stated sigma, confidence and velocity error. The error
direction is synthetic. The simulator retains exact orientation and
velocity. A binary packet erasure prevents a fix. Decoded codec distortion
is represented by the linked training population. Measurement noise,
depth, picture effects and temporal correlation remain approximations.

For every held-out trace the predicted camera and total usable shares must
be no higher than the measured shares. Both median and p95 camera position
errors must be no lower. Each discrepancy must fit within the training
range, and one seed cannot supply a range. A linked training and held-out
trace are required. These checks can reject the model. The trace list,
split, features and fitted parameters are stored with the model.

### Provisional linked audit

The fit uses 31,590 training pictures and has 157 nodes. Run the second
fit command above to reproduce `tracker.json`. The two SHA-256 lists pin
C’s replay inputs and F’s loss inputs respectively. Check them with
`sha256sum -c` from each input directory. Only the replay test needs
`home/decoded.gray`. The home and centre traces come from F’s
`9c5bf4fb4`, the factory aisle from `13fe1aee7`.

Each cell shows DroneTracker followed by the provisional model. Shares
refer to frames with a usable camera fix or any usable position. Errors
are in centimetres. These are tracking metrics, independent of survey coverage.

| Held out   |      Camera % |    Position % |     Median cm |         p95 cm |
| ---------- | ------------: | ------------: | ------------: | -------------: |
| Route 2    | 96.19 / 89.43 | 96.19 / 89.43 | 2.934 / 2.925 | 8.889 / 12.695 |
| Route 7    | 62.76 / 80.98 | 62.76 / 80.98 | 2.922 / 2.816 |  8.787 / 8.477 |
| Ranch      | 62.37 / 58.88 | 98.62 / 98.56 | 3.587 / 3.666 |  7.572 / 7.174 |
| High ranch | 24.50 / 59.74 | 99.15 / 98.89 | 6.894 / 3.855 | 11.721 / 7.174 |
| Courtyard  | 95.22 / 68.66 | 99.25 / 97.61 | 1.383 / 2.458 |  6.007 / 7.174 |

All five held-out C paths failed. Route 2 missed on median error. Route 7
and high ranch were too optimistic on visual availability. The ranch p95
was too low. Courtyard availability fell outside the training range.
C’s site paths share seed 313. F has one seed and no independent holdout.
F’s factory flights never launched. Linked simulation outside the measured
home trajectory is extrapolation. Collect additional seeds and moving
linked flights before interpreting closed-loop comparisons as forecasts.

### Simulated home replay with DroneTracker

This exact replay pins the real DroneTracker and the control explorer to commit
`57b394d5f` with the original simulated body. The command needs that
commit in the local Git history. It checks each recorded pose and loss
before comparing the explorers. Later trackers can lock on previously
lost pictures. Use a new linked recording to evaluate those revisions.

```bash
SCAN_REPLAY="$PWD/linked" tools/drone/sim/recorded-home
```

Use the matching DroneTracker revision. Reconstruct missing depth with
the delayed HEVC-decoded pictures and their original telemetry. Reject
pose, confidence or lock drift. Replay identical estimates and depth on
both explorers at 20 Hz. Check the baseline against F’s logged wishes.

Count decisions at F’s 10 Hz picture arrivals while airborne. Shards
sample every 20 Hz control tick instead. A goal change is a new station
or a switch between active survey and recovery. Holds retain the goal.
Count reversals of commanded pitch after 1° of accumulated movement.
A turn is a request above 0.001 rad/s. A continuous run of motion or
turning counts as one action, including simultaneous translation and yaw.
Flown metres sum successive 3D truth displacements during flight.
Requested metres integrate wish speed before the guard. Fixed replay
cannot change observed travel. Use the paired flights to measure that.

The seed-2 replay contained 1,675 pictures, 31 erasures and only 8
depth frames. DroneTracker supplied 1,030 usable locks. F’s guard
accepted 534 pictures. The fixed path reached only 3.96 cm horizontally
from launch. Repeated drift accumulates even with zero requested travel.

| Tracker                  | Planner                     | Goal changes | Station changes | Pitch reversals | Turns | Moving turns | Actions | Flown m | Requested m |
| ------------------------ | --------------------------- | -----------: | --------------: | --------------: | ----: | -----------: | ------: | ------: | ----------: |
| DroneTracker HEVC replay | baseline                    |          294 |               1 |             292 |  1022 |            0 |     193 |   2.170 |           0 |
| DroneTracker HEVC replay | landmarks (`4a9d7de22`)     |            1 |               1 |               0 |   364 |           48 |     119 |   2.170 |       0.793 |
| DroneTracker HEVC replay | drift control (`763d2c9fc`) |            1 |               1 |               0 |   350 |           37 |     119 |   2.170 |       1.610 |

A clear station survives replanning. The explorer tries a checked detour
to the same station before abandoning a blocked route. A replacement
bearing needs a 0.25 advantage in spread score after angular cost for
0.6 s with at least 1.2 s on the current view. Pitch stays fixed for a
pass and slews at most 0.035 rad per new picture. After loss, hold the
view until 0.15 s of good pictures. Only after 0.5 s of unsuccessful
recovery can a live camera fix request a retreat through proved air.
Battery, return and landing rules retain priority.

### Simulated drift comparison

Use the same DroneTracker and FlightGuard in both arms. F’s phone harness
evaluates the wish with the latest flight-controller reading. It can be
newer than the reading paired with the picture for the explorer. Use the
first cause in F’s locked-refusal audit to avoid counting a single picture
twice. Check movement and coverage alongside refusals. A hover can pass
without advancing the survey. A run cut short by the observation window
does not establish coverage per battery.

For a stationary start, both measured speeds must stay below 3 cm/s over
two distinct pictures and telemetry updates spanning at least 90 ms of
picture time. After 0.3 s a rolling start can follow drift toward the goal
if the two measured directions permit it. After 0.5 s a correction toward
the hold point can use up to 5 cm/s under the same direction checks.
The separate experiments test holding a heading through small bearing
jitter, spending longer on a missed station search, resuming survey over
the pad and correcting a short lateral offset. None is active in the
control. FlightGuard decides whether any request can proceed.

Crossings request up to 0.62 m/s. With 6 cm/s of cross drift that gives
an angle of 0.0965 rad. The image motion budget, braking sweep, map, pose
confidence and aircraft limits can all lower the speed. The explorer checks
both measured velocities in the map frame and brakes before a sharp
change of heading. It suppresses yaw on bends and caps moving corrections
at 0.09 rad/s.

To test the direction calculation on recorded vectors, set `DRIFT_TRACE`
to F’s original home `trace.jsonl` when running DroneExploreTests. For
a paired closed-loop run from F’s `b5ad0d072` harness checkout use

```bash
tools/drone/e2e/compare results b5ad0d072 "$G" --before b5ad0d072 --site home --seconds 90 --flight-only
```

Set `G` to the candidate explorer commit. Repeat with `factory`,
`factory-centre` and `ranch`. This runs the real tracker on simulated
video with all camera effects enabled. The flag skips extra ablations.

## Portable shards

After the audit passes, run from the checkout root in a Linux Swift 6.2 container. The batch uses
Bash, SwiftPM, Foundation and three packages in this checkout. It needs
no network, device, renderer, Python packages or machine-specific wrapper.
Give each container its own writable checkout or set `SWIFT_SCRATCH` to a
private writable build directory. Share the output parent across shards.

```bash
tools/drone/sim/batch indoor 1 20 results
tools/drone/sim/batch outdoor 1 10 results
```

Both seed bounds are inclusive. Continue indoor with 21–40 through 181–200
and outdoor with 11–20 through 91–100. Shards can run independently.
Each creates a new subdirectory such as `results/outdoor-1-10`. Existing
shards are protected from overwrite. Each flight atomically updates
`results-<zero-based-start>.json`. To run inside a clean image from a
host checkout, for example, use

```bash
docker run --rm --cpus=4 -v "$PWD:/repo" -w /repo swift:6.2 tools/drone/sim/batch outdoor 1 10 results
```

Summarise the combined parent after the shards complete.

```bash
tools/drone/sim/batch summary indoor 1 200 results
tools/drone/sim/batch summary outdoor 1 100 results
```

Expect 25 flights per world, 200 across worlds 0–7 (including the yard)
and 100 across 8–11 (factory, ranch, barn and courtyard). These are
planned counts. The portable batch has not been run at that scale here.
Summary prints worst percentages, largest mean step time per world,
process peak RSS in KiB and invisible wire length in metres. It exits
nonzero for missing or repeated results, contact, failure to land, home
error above 1 m, a first battery below 30% factory or 50% ranch, or
a final score below 90%. A one-battery run can meet its first-pass mark
and still fail the final goal.

### Historical results

Every previously published flight used the stand-in tracker, including
the factory and ranch videos. Those results measure simulated geometry.
They cannot establish coverage with DroneTrack.

### Several batteries

Append the same battery count to both commands for a separate multibattery
series. Each battery gets a fresh guard, air map, launch sweep and simulated
confirmation. Detail sightings persist across launches. The scorer keeps
the same denominator and accumulates unique observations. Contact or an uncompleted landing
stops that seed early and the summary reports the missing rows.

```bash
tools/drone/sim/batch outdoor 1 2 campaign 3
tools/drone/sim/batch summary outdoor 1 2 campaign 3
```

## Individual runs and replay

After a default batch build, use the executable directly for diagnostics.
Here the numbers are count and zero-based starting index. Seed is index
plus one. A refused launch or fault that never fired fails the landing
check. Use separate output directories per series.

```bash
B=tools/drone/sim/.build/release/ScanSim
"$B" pilot 2 0 --mixed --trace --model linked.json --diagnostic
"$B" faults 0 0 --faults --model linked.json --diagnostic
python3 tools/drone/sim/replay.py pilot --binary "$B" --video 8 --video 9
```

The first cycle records `run-<world>.json` for replay. Replay uses Pillow,
Ubuntu fonts and Playwright's FFmpeg. The still combines the final path
with a camera highlight. The silent video uses recorded camera poses
sampled every 0.7 s with intermediate poses rendered at 0.35 s intervals
and replayed at 24 Hz. Choose individual worlds with
`--only 8 --only 9` and video with `--video 8 --video 9`.

## Integration

- Add the DroneSimulated product of DroneKit. Use
  `SimulatedWorld(home: 1, seed: 2)` or `SimulatedWorld(site: .barn, seed: 3)`.
  Use `try world.launching(at: xz)` to stage elsewhere in the same frame.
  `world.spinScan(extended: true)` models a wider handheld sweep and
  downward views over the pad. Keyframes pair 480 × 270 pictures with
  96 × 54 depths. Both grids use pixel centres at half-integers.
- `world.render(camera:time:)` returns picture and depth. The pose helper
  uses clockwise yaw and positive pitch up. Pass `rgb: false` for luma only.
  Sky depth is zero. The renderer leaves sub-resolution wires out of the
  image while preserving their geometry for collision tests.
- `SimulatedDrone(world: world, clock: .realTime)` implements Drone. Subscribe
  to `await drone.frames()` for decoded colour and `await drone.connect()`
  for link and telemetry. On the default virtual clock call
  `await drone.advance()` once per 50 ms tick. The harness uses truth only
  to synthesize observations, inject faults, render and score. For real
  tracker evaluation replace `SimTracking` and the synthetic depth sources with
  `track` and `takeDepth` on each new delayed video frame. The simulated GPS
  observation is independent and cannot provide visual lock.
- Keep MissionControls in the local human input handler. Call the guard's
  `previewMission` and `confirmByPersonPress` with the exact displayed draft.
  Pass only its accepted Mission to
  `try await explorer.configure(mission:aircraftCeiling:legalCeiling:)`
  before `begin` and after confirmed additions. Ceilings are absolute
  world Y. Mapped wires go in confirmed avoid strips. Detected pole pairs
  close intervening air. Unmeasured poles and wires remain hazards.
- On map changes pass `await explorer.missionMap()` to DroneMission's
  `AreaDiscovery.discover`. It includes observed physical intervals beyond
  the current permission for display. It cannot authorize flight.
  On long strips, `progress().coverage` reports second-angle coverage
  among discovered one-metre cells at the requested detail. The independent
  full-footprint score below remains the benchmark.
- DroneExplore's `LaunchPlan(mission:profile:sightRadius:visible:)` assigns
  provisional stations to confirmed launches within sight and battery.
  Supply an independent line-of-sight check. Review `unserved` before
  staging. In flight the explorer chooses views from the measured map,
  bills detours and sends a ReturnBudget with each wish. Pass that budget
  to the guard on every tick, including takeoff. Keep supervising after a
  landing request until touchdown is confirmed.
- Stamp `DepthView.positionBound` in metres at capture. Missing bounds
  cannot open air. DepthView may carry texture, pole positions and independent positive
  clear ranges. Absent or invalid evidence never opens a cell. New
  clear-range evidence needs agreement after at least 18 cm of movement.
  Fine 16 cm cells collapse into 64 cm clear blocks only when every child
  is free. Mixed 2.56 m tiles page to temporary storage. Occupancy is
  rebuilt from observations after a battery swap. Only sightings and
  completed viewpoints may be restored from the local checkpoint.

## What the numbers mean

For the factory and ranch the primary score is `coarse`. It covers the
full horizontal footprint, 7,260 m² and 8,093.71 m² respectively. Each
sample represents a cell at most 30 cm across. The highest upward face
below the flight ceiling counts once, including roofs and equipment.
At 4 Hz the scorer checks the true camera frustum, occlusion, glare,
two viewing directions at least 15° apart and ground sampling distance.
The 3840-pixel image width gives 2112 focal pixels. Distance squared
divided by focal pixels and normal distance must be at most 1 cm/pixel
for `coarse`, 2.5 mm/pixel for `close`. These are simulated photographic
coverage estimates. They do not certify reconstructed geometry.

`facesAtFiveMetres` retains the earlier reachable all-face measure.
It remains the primary score for the smaller sites. Reachability uses a separate 40 cm truth lattice with swept collision checks.
Divide every face into patches no wider than 20 cm along its horizontal
or vertical axes. Count a patch when reachable camera positions see its
centre with unobstructed rays separated by at least 15°, at 0.35–5 m range
and incidence cosine above 0.15. Weight by square metres. Score through the
actual camera frustum at 4 Hz. Only drone views count. The four new sites
use a spatial index and the same angular, distance and incidence tests.
The slope contributes its inclined surface area. The 80 m wire is scored
separately by length and included in contact checks. Thin occluders and
grazing angles remain sampling approximations.

Stereo uses a 96 × 54
grid of simulated feature matches, a 0.75-pixel disparity uncertainty
at 4K and 15 mm baseline error. It needs a previously observed surface
and transverse travel. The extended handheld sweep adds paired baselines
before takeoff. The strip map requires two positions at least 38 cm apart
and erodes every projected box by capture uncertainty. Sky alone supplies
no range. The original short-range model for smaller sites and pad checks
uses 2.5% noise, dropout and a 5 m direct range. Timing includes
model inference, depth synthesis on mapping ticks, explorer and guard. Peak RSS covers the
whole process, including truth geometry and the independent surface scorer.
Minimum gap is sampled at 100 Hz, with continuous segment contact checks
for the axis-aligned airframe. Ground support is excluded during lift and
landing. Simulation cannot establish real flight safety or unlock bench
requirements.
