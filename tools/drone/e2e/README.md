# Simulated scan integration

**Simulated DroneTracker · position easier than real**

See the [controlled position replay](POSITION.md) for the warning and its scope.

## One guarded scan in the CPU container

Use a full clone, Swift 6.2 on Linux, zlib headers and Python with PyAV
(including x265 and x264), NumPy and Pillow. Start with a fresh output
directory. Use the shared compile queue for short local checks. Whole
batteries run only in the coordinator's container.

```sh
python3 tools/drone/e2e/journey.py "$OUT/west" home:7 --layout 7 --mission "Do the west half of the parcel" --guard 70fe4e803 --ground none --land-person none --tracker 70fe4e803 --explorer 2db0eaff8 --simulator 70fe4e803 --film
```

- Each ref accepts a local branch, fetched remote ref or commit, as in
  `batch.py`. The output includes the resolved commits. The suffix of
  `home:7` is the seed. Without `--layout`, it uses home 1 like the batch.
  `--layout 7` selects the enclosed yard. Also accepts `factory:2` and
  `ranch:1`. For a short prefix add `--seconds 60`.
- The other recorded instruction is “Cover the south side of the property”.
  Replay accepts exact sentences only. The local resolver clips the current
  parcel with the recorded compass selection. MissionProposal, the guard's
  preview and a scripted person press establish the scan. The phone spin
  seeds the real tracker and explorer. The same honest telemetry, virtual
  link, optical effects and tick schedule as the batch drive this flight.
- The guide can ask about a measured neighbouring patch once there is
  battery to return. Only its local ID replaces the example in the recorded
  ask. A second scripted press after three seconds must pass the current
  guide and the guard. A lost lock or landing can withdraw it. A flight
  without a question stays without one on film.
- `home-7/scene.json` records the outline, spin keyframes and simulator
  geometry. Each newline in `events.jsonl` represents an exposure, measured
  cell snapshot or guide action. `camera.hevc` holds the original 480 × 270
  all-intra bitstream at 10 Hz. The real tracker sees the decoded pictures
  that survived transport. Only its registered airborne camera poses with
  a bound below 30 cm enter `poses.jsonl`. Packet sizes, order, timestamps
  and the remuxed movie's presentation times are checked before writing
  a Capture bundle. The archive is the local handover to scan ingestion.
  Nothing is uploaded. A cutoff gets `prefix.hexcap`, a landed flight gets
  `capture.hexcap`, and no registered pictures means no archive.
- `journey.json` and `summary.md` give real-tracker coverage against the
  site scorer. Flight completion, a confirmed addition, registered pictures
  and all batch gates are required for exit zero. A prefix or a failed
  flight still produces evidence. The batch overview puts phase seconds,
  seconds per first blocking cause, viewpoints per minute and the landing
  outcome on the same row.
- Omit `--film` to run just the flight. To render the same log again at
  low priority use `python3 tools/drone/e2e/reel.py "$OUT/west/home-7"`.
  Add `--stills` for three frames or `--only phone` for portrait. The cutaway
  uses simulator geometry and true route, with a magnified aircraft. The
  map shows the explorer's free intervals at 1.3 m and the position estimate. Both
  layouts run at real speed with the Simulated tag throughout.

## Doorway replay

`bash apps/ios/Modules/DroneTrack/Benchmarks/passages.sh "$OUT/door" 5 121`
checks seeds 121–125. The e2e harness counts every in-region picture.
Zero locks is 0% availability. An empty region has no denominator.
Either fails the batch after all seeds write their CSVs. A bound violation
still fails. Keep the benchmark driver and the scoring helper together
when porting to another tracker checkout.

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

## Simulated camera audit

Use a fresh directory for every configuration. Keep the original baseline for
regression. The commands enter the shared compile queue themselves where it
is installed. Do not nest them in another queue job.

```sh
out=$HOME/.cache/drone-scan/out/f
tools/drone/e2e/loss "$out/camera"
SORTIE_WITHOUT=blur,rolling tools/drone/e2e/loss "$out/global"
tools/drone/e2e/loss "$out/passages" scenarios
```

The default loss run includes each site, five home replays, three prescribed
camera flights and a report. Individual modes write intermediate evidence.
Use `report` after both `home` and `factory` have finished. The camera is on by
default in the lockstep harness. The original wall-clock loopback protocol test
retains its original sensor. The phone spin is unchanged.

### Camera model

All sensor values below are assumptions for sensitivity testing. None is a
Neo 2 or iPhone measurement. The 480 × 270 raster and 10 Hz clock follow the
existing preview fixture. The switches are independent and accept a
comma-separated list in `SORTIE_WITHOUT`.

| Switch     | Assumption when enabled                                                                                                          | Effect of disabling   |
| ---------- | -------------------------------------------------------------------------------------------------------------------------------- | --------------------- |
| `blur`     | Shutter 1/120 s indoors, 1/800 s outdoors, 1/30 s in the dim passage. Five temporal midpoint samples when smear exceeds 0.01 px. | Instantaneous per row |
| `rolling`  | 12 ms top to bottom, relative to the middle row at exposure time                                                                 | Rows sampled together |
| `exposure` | Mean display code 112, gain initially 1×, range 0.5–4× and 0.4 s exponential response                                            | Fixed gain 1×         |
| `noise`    | 4,096 electrons at white, shot variance equal to signal count and 4 electrons RMS read noise                                     | No shot or read noise |

For each pixel the renderer uses depth and the previous camera transform
to estimate constant image velocity over the 100 ms sample interval. A sky
ray rotates without parallax. The sensor samples along that motion using
bilinear interpolation in linear light, with a gamma of 2. At image edges it
clamps to the last visible sample. Newly revealed surfaces, motion within
one interval and lens effects are unresolved. Illumination is normalized
after shutter, with 2% signal for the dim segment. The noise approximation
uses three centred uniform draws scaled to unit variance, shared across
colour channels, seeded from world seed and picture number. Only pixels and
ordinary telemetry reach the tracker.

Changing a setting for a new flight can change compressed size, loss draws,
the explorer path and even takeoff. The home report also holds those factors
fixed. It repeats the original path and HEVC round trip with all effects on
and then one effect off at a time. It compares the complete sequence of
submitted poses to the original by state, lock, error and bound before
accepting an all-on replay. `rescued` and `lostWithout` in `home.jsonl` name
the effects whose removal gained or lost a lock. Several removals can help
the same picture. A single recovered picture contributes once to the first
cause table. These comparisons include the tracker's history.

The three extra flights use a scripted camera trajectory at 10 Hz and the
real tracker on raw images. They never issue an aircraft command. The
doorway closes during the phone spin and opens before the camera travels
2.4 m beyond it. The glass pass counts only frames whose central view hits
the glass wall. The low-light pass reduces signal from 4 to 12 seconds.
The runner rejects contact during traversal, an empty region or missing
samples. See `doorway.jsonl`, `glass.jsonl` and `lowlight.jsonl` for the region
flag, simulated sensor settings, tracker state, error and bound per frame.

### Seed 2 with camera effects · 2026-12-31

With flight sources at `cdf53b0db`, the real DroneTracker locked on 775/836
home pictures, with no bound misses. Raw replay locked on 815. Packet loss
removed seven pictures. No delivery exceeded the age limit.
Of the 775 locks, 544 were blocked and nine were stale at the guard. That
left 222 usable pictures including preflight. The aircraft landed without
contact after 83.6 s of pictures with 88.7% battery and 2.98 cm pad error.
With the real tracker the home reached 0.20% coarse, 0.00% close and 0.66%
two-angle surface coverage. Both factory launch attempts failed. Previous
ScanSim coverage used a stand-in tracker. Several modules changed since the
earlier baseline, so use the following same-path results for camera effects.

The all-on replay matched all 829 submitted frames. Peak blur was 6.72 px,
peak row displacement 4.82 px and gain ranged from 0.52× to 1×.

| Disabled effect     | Locks recovered | Locks lost |
| ------------------- | --------------: | ---------: |
| Motion blur         |               3 |          3 |
| Rolling shutter     |               3 |          2 |
| Auto exposure       |              26 |          0 |
| Shot and read noise |               0 |          8 |

Five recoveries overlapped. The 26 distinct recoveries include 21 unique
to auto exposure. Disabling noise reduced tracking success in this scene.
These counts alone do not establish how the real sensor will behave.

| Prescribed region | Exposures | Without lock | Beyond stated bound / locks |
| ----------------- | --------: | -----------: | --------------------------: |
| Unscanned room    |        53 |            0 |                     31 / 53 |
| Glass wall        |       106 |           76 |                      0 / 30 |
| Low light         |        80 |            9 |                      0 / 71 |

The unscanned room exposed a safety issue despite uninterrupted lock. On
picture 149, the tracker was 28.51 cm off against a 15.41 cm bound. This
passage measures registration on a prescribed path. It does not demonstrate
that FlightGuard would have allowed that path.

## Compare committed tracker, explorer and guard changes

```sh
tools/drone/e2e/compare "$out/pair" codex/feat-drone-c codex/feat-drone-g
tools/drone/e2e/compare "$out/single" HEAD --before 874a2a405 --site home
tools/drone/e2e/compare "$out/guards" HEAD --before-guard 6e6f82271 --guard cb98ff9ed --simulator 6e6f82271 --site home --seed 2 --flight-only
tools/drone/e2e/compare "$out/conditions" codex/feat-drone-c HEAD --site passages
```

A single ref supplies both modules. With two refs, the first supplies
DroneTrack and CTracking and the second DroneExplore. The baseline is HEAD.
Use `--before REF` and optionally `--before-explorer REF` to change it.
The guard defaults to HEAD on both sides. Select the DroneKit target with
`--guard REF` and `--before-guard REF`. Use `--simulator REF` to select one
simulator for both sides. Its default is HEAD. Match the simulator to
the aircraft API of both guards. Use
`--seed N` to set the world and both camera and link random streams.
Use local, trusted commits. The runner stages just the selected sources with
`git archive` and builds them against the same checkout's harness, DroneMission
and simulator. It never switches branches. Use compatible
module revisions. Resolve compile failures in the owning track.

The default gate compares the first 20 simulated seconds of home and factory
aisle, or stops earlier on a landing or refused launch. This is a regression
window. It cannot establish the outcome of a complete battery. The process
has a 282 s slot timeout plus a 5 s termination grace period. `--site` picks
one site, `--seconds` sets the observation window and `--without` disables
camera settings in both arms. Longer windows may exceed the budget. Only
default-camera home runs include paired replays. The table prints to stdout
and `comparison.md`, with the two source commits for each side. The arm
directories retain the real tracker JSON lines and both luma streams.

Use `--site passages` for the three fixed 15 s raw camera trajectories. That
comparison reports losses and error-to-bound ratios independently of the
explorer. In ordinary comparisons, blocked launch pictures carry a
`launchProbe` after the guard decision. It records vertical and braking
distances in metres with a smaller sweep that omits extra drift and spread.
Even this sweep must fit. The check cannot authorise takeoff.

Branches supply complete source trees. An explorer branch may lack an
integration change already in this checkout. In particular, compare
`e3b4e0bd8` with `69435384f` for the launch pad proof from `4edfa566a`.
To isolate tracker changes, pass the same integrated explorer ref on both
sides.

## Diagnose refusals

Use the comparison command for both the loss and refusal tables. Use the
integrated explorer tree to include the pad sweep. To compare the original
handoff and the corrected one while holding both modules fixed, run

```sh
tools/drone/e2e/compare "$out/handoff" 717fa3cb3 --before 717fa3cb3 \
  --before-mode legacy --mode phone --site home --flight-only --seconds 90
```

The handoff defaults to `phone`. The `legacy` setting reproduces the original
harness. The `depth` setting changes only registration of depth. Both
historical modes still run the planner on every watchdog tick. Use
`--before-mode` and `--mode` in comparisons or `SORTIE_MODE` for an individual
loss run. The `--flight-only` flag skips the five additional camera replays to
save slot time. All camera effects remain enabled in the flight.

The comparison links to each arm's `SITE/refusals.md` with decoded pictures
and geometry. A row describes the decision **at evaluation**. Its exposure
can precede a change in aircraft state. For that reason `refusal.measured`
is the guard's actual telemetry, separate from the tracker's earlier
`telemetry`. Each `depth` record gives the original and submitted bounds,
the number of positive finite ranges and whether the map accepted that
time. The spin snapshot stays immutable. Four `air` arrays count voxel
centres inside a 1.5 m radius and ±0.5 m height of each locked estimate,
in front, right, back and left quadrants. `retained` is the intersection
of air proved in the spin and air still proved now.

### What a different wish could do

Only the real guard drives the simulator. A separate copy replays the
request against a forwarding map that records the exact body boxes,
directions, requested distances and proved travel. Its decision must match
the original. A second set of copies tests alternatives from the same
pre-decision state. The trace retains simultaneous conditions. A heading
mismatch is a yaw disagreement. A direction veto is a difference between
the requested vector and the measured visual or controller velocity.

The guard accepts velocities. To test 0.1, 0.25 and 0.5 m, invert the
guard's reaction and braking distance at the observation's age. Test the
26 neighbour directions in three dimensions, measured directions, their
bisector and the requested direction. The signed lattice covers the faces,
edges and corners. It is a finite sample. The 0.1 rad motion cone gives an
additional exact veto for every incompatible ray. If two required cones
do not overlap, there is no possible translation, even with mapped air.
For each distance, `options.spatial`, `starts` and `full` index into
`options.rays`.

- Spatial counts rays with a map proof using a stationary uncertainty box.
- Start counts rays where the guard actually returned nonzero translation.
- Full counts rays where that translation retained the requested speed.
  An accepted first tick does not predict completion of the move.

The attribution is diagnostic. If another request could start, the planner
had a choice. If the map lacks proved air, the observed physical sweep
cannot be authorized. The timing category includes recovery after a loss.
Guard vetoes can be correct even when the map is open.

### What the original home run refused

The seed 2 replay of `717fa3cb3` matched all 836 original picture records
and both luma streams. The real tracker reached 0.20% coarse and 0.00%
close coverage. The earlier ScanSim figures used a stand-in tracker.

| First failure among 545 previously labelled other | Pictures |
| ------------------------------------------------- | -------: |
| Measured direction versus request                 |      515 |
| Stable lock wait                                  |        9 |
| Visual braking sweep                              |       12 |
| Extra clearance for the expanded sweep            |        6 |
| Nominal body lacked proved air                    |        3 |

The previous clearance row held eight additional ascent pictures. All 29
ground and ascent refusals failed a braking proof, sometimes in addition
to the initial sweep. No flying move failed for lack of map clearance.

Among the 515 direction vetoes, 159 failed the visual velocity check
alone, 119 failed only the flight controller check, and 237 failed both.
On 458, another wish could start. On 437, one could make positive progress
along the requested vector. Only 14 offered a start among the 26 grid
directions alone. On 57, the two measured directions were more than
0.2 rad apart, leaving no common direction within 0.1 rad of both.
Of the 515, 501 requested a move with a yaw adjustment of exactly 0.1
rad/s. FlightGuard treats those as translations.

All 76 depth views already carried a bound and reached the map. All
locally open voxels in the measured sectors were also open in the initial
spin. The original harness polled the planner twice per picture on average
and refreshed the app heartbeat without a new picture. The corrected
handoff takes the map and return budget before asking for a wish, checks
registration, and keeps that order through the intervening guard ticks.

## Measure the checked box

From the repository root with the same Linux dependencies as the loss run,
choose a fresh directory and run

```sh
tools/drone/e2e/metre/run "$HOME/.cache/drone-scan/out/f/measurement"
```

Read `metre.md` and `metre.png`. The runner takes separate slots for the
release build, instrumented flights, geometry, fixtures and report. It
sets `SORTIE_METRE=1` only for measurement runs. No observation changes a
wish or a control decision. The read-only recorder replays each pre-tick
guard against a forwarding map and checks decision equality. A Linux link
observer calls the original `dt_track` once and inspects the returned fit.
The build reads the private state definition from the same source used to
compile the tracker. No tracker source is generated or changed. Normal
builds and `compare` do not link the observer.

Inside `metre/home`, join `trace.jsonl`, `metre.jsonl` and `boxes.jsonl` by
`n`. Ticks without a picture have an absent or null `n`. Every query retains its unit vector,
distance, map answer and X/Y/Z half-extents in metres. Radial parts are
pairs of horizontal (X and Z) and vertical (Y) values. Axial entries are
reaction and braking travel along the ray. `terms.csv` rows are indexed by
the time supplied to the real tracker. The two streams have different
timestamps. `anchored.jsonl` contains only in-room fits for which both
native and Swift uncertainties reconstruct independently.

The home and ranch runs use the real tracker, explorer and guard for up to
90 s and 20 s respectively.
The 15 s doorway and barn paths exercise the real tracker on prescribed
views without issuing any flight requests. The added walls and narrower
doorway use the simulator's actual intersection and rendering code.
Width sensitivities and two-view geometry are offline tests. A geometric
pass cannot authorize a flight. The proof obligations are in
[metre/CONTRACT.md](metre/CONTRACT.md).

## Direction comparison

From the repository root use a fresh output directory with the same
dependencies as `compare`.

```sh
tools/drone/e2e/compare --direction "$HOME/.cache/drone-scan/out/f/paired"
```

The command creates `direction.md`, `direction.png` and a `direction/`
directory. The old guard, explorer and simulator come from `6e6f82271`.
The transition proof comes from `cb98ff9ed`, before A reverted it in
`de548bc9e` and changed aircraft dimensions. The settling revision includes
crossing speed changes. Refs for all components, including the current C
and G tips, are resolved once and saved in `direction/refs.json`. To
reproduce with frozen inputs, set `SORTIE_OLD`, `SORTIE_A`, `SORTIE_C`
and `SORTIE_G` to those commits. Run the launcher in this checkout.
The recorded F ref identifies the flight source at build time.
Only C's delayed decoded stream drives the explorer. Camera effects, link
loss and guard timing are unchanged. Omit the independent raw tracker,
luma dumps and alternative command probes during this measurement. The
same measured command is still replayed on refusals to inspect map queries.

Each 50 ms tick goes to `direction/<arm>/<site>-<seed>/ticks.jsonl`.
The first odd tick after exposure freezes its motion sample, including
when the queue drains after the last frame. The controller at evaluation
can already have newer telemetry. The simulator samples the independent
footprint and surface scorers every fifth tick at 4 Hz. Global coverage
uses the real tracker throughout. Other results obtained with ScanSim's
stand-in tracker remain separate.

The scheduler uses at most four CPU cores in one shared slot. Each pilot
and its serial codec share a core. At the end of a slice the supervisor
requests a pause and waits for a tick acknowledgement before releasing
the slot. The live process blocks on a private FIFO. Its actor state, RNG,
pending pictures, flight controller, codec and map survive in memory.
The next slot resumes only acknowledged workers. If scheduling stops
between slots on the same machine, append `--resume` to the command.
A dead process cannot be resumed from its JSON trace. Use a fresh output
directory after a restart. No measured time comes from the host clock.

The report distinguishes a missing finite return budget from the battery
reserve. Both can trigger FlightGuard’s battery decision. It also checks
the optimistic transition ceiling at angular vetoes under the frozen
airframe and reports the first stick or action difference for each guard
pair. The top-of-box diagnostic applies only to the historical proof.

At the first local return the trace records the reachable station counts
for both search speeds. During pad inspection each locked camera picture
records the actual landing shaft query and a partition of its support
columns. These read-only queries run after the decision. Earlier flights
can supply the same observations by replaying the start of d with the same
build inputs into `direction/probe/home-<seed>/`. The report compares each
shared field on every tick before the replay drain and rejects divergence.

## Tracker-only ranch survey

From the repository root in the batch container, use a fresh output directory
for each set of revisions. Supply full Git history, Swift 6.2, clang++, Python
with NumPy, Pillow and PyAV (the comparison uses 16.0.1). For example, run

```sh
python3 tools/drone/e2e/batch.py "$out" survey:1-20 --tracker HEAD --jobs 4
```

The survey runs separately from guarded batteries. It uses the ranch spin,
simulator renderer, camera effects, HEVC, packet model and real DroneTracker.
A kinematic fixture flies for 720 seconds at 10 Hz regardless of tracking
loss, battery warnings or what the explorer or guard would do. Neither is
called. This tests the tracker only. The comparison harness supplies the shared
receiver and pasture fixture. Seeds vary route shape, dimensions, wind and
noise. Each of four circuits has four 36–59 m legs with six-second turns,
a changing gimbal angle, and heights from 2 to 10 m over sloping ground.
Residual wind and oscillations use the simulator’s velocities integrated
on the prescribed path. Their offsets fade at touchdown. Synthetic motion
telemetry uses body axes, relative launch height, a 50 ms velocity interval
and the same simulated Neo 2 receiver as guarded flight. No aircraft position or rendered depth goes to the tracker.

Read `summary.md`, then each seed’s `survey.md` for 30 s and 50 m intervals.
`ticks.jsonl` contains one sensor input and estimate record per exposure.
`errors.jsonl` preserves every gap and signed component. The position test
uses the full 3D error at exposure against `positionBound(age: 0)`. For
horizontal motion above 0.10 m/s, positive components mean forward and
right along the true path. Positive height means above truth. Heading is
wrapped to ±180°. Scale is relative length error on a five-second 3D chord
of at least 2 m with two locked endpoints on one leg. It can be missing.
Per-window errors are RMS. Any bound miss fails, including during station
keeping. Missing results, short runs (`--seconds 70`), a missing return or
less than 20 m ending in moving locks cannot pass. Inspect lock counts even
when the bound holds. The batch exits nonzero for a failure or incomplete run.

To replay a historical F trace with a built survey pilot, set `SORTIE_REPLAY`
to its `trace.jsonl`, `SORTIE_SEED` and `SORTIE_SECONDS` to match, and pass
`survey ranch DIR PYTHON CODEC` to the pilot. It uses the recorded trajectory,
telemetry and delivery times, regenerating all images and tracker outputs.
Old unmarked traces require `DRONE_READINGS=perfect-readings`.
The batch command clears this variable so a replay cannot replace a new route.

## Pad acquisition

Run `tools/drone/e2e/pads "$out"` in a clean checkout with Swift 6.2.
Use a fresh directory for a different revision. The command saves the
pilot and tracker source tree identifier, writes each completed camera
trial atomically, and resumes from those files on the next invocation.
`pads.md` links each seed’s JSON lines. Each file contains one uninterrupted
climb and four independent replays to a height followed by a two-second
hold. An arrival hold cannot improve a later measurement. The row with
target 0 contains the first 20 stationary pictures and 100 climb pictures.

This is a direct real DroneTracker test based on C’s handheld comparison,
with no flight commands, link or codec. The model uses the same seeded
phone frames and motion inputs for each paired treatment except for the
support, the corresponding phone bend and the optional low turn. A box is
80 cm square and 70 cm tall. A raised trial looks down at the support once
while bending. The extra phone turn takes 14.4 s plus 1 s to crouch.
Position reliability requires six consecutive locked frames inside their
capture bounds at 10 Hz. Drift is the distance at 45 cm/s until the first
or sixth exposure, with no delivery delay. No result authorizes launch.

For palm trials, point `python3 tools/drone/e2e/pads.py palm DIR` at the
prepared pilot directory. It writes `palm.md` beside that directory. The
phone ends at the held height before the simulated person enters the view.

Whole batteries now use [batch.py](batch.py) in the coordinator’s container.
The four-way direction run is historical. To score a stopped run use
`python3 tools/drone/e2e/direction_report.py "$out/direction" --finished-only`
with the comparison environment. Completed flights appear individually,
and only complete groups of four enter the paired comparison.

## Doorway and surface air

A and G can pass `try world.withDoorwayDraught(startingAt: 4, velocity: [0.45, 0, 0])`
to `SimulatedDrone(world:)`. Time is on the aircraft clock in seconds.
Use the virtual clock for reproducibility. The scheduled trial removes
background wind and jitter. The jet is confined to an open doorway’s
12 cm wall thickness and closes with the door. Velocity is in world m/s.
`doorwayDraught(at:time:)` and `rotorWash(at:)` expose the two components
to simulation tests. The assumed wash rises linearly from zero at 47 cm
centre distance, at 0.25 per second. Multiple nearby surfaces share the
nearest surface’s allowance. The body uses A’s guarded Neo 2 dimensions
with a 5 mm installation tolerance per face.

## Simulated GPS comparison

Run `python3 tools/drone/e2e/batch.py "$out" survey:1-20 --gps --jobs 4`
in the batch container. Each seed gets camera and GPS columns with identical
motion calibration, geodetic tie, optics, delivery and telemetry. Only the GPS
arm receives fixes. Without the switch the original camera test is unchanged.
A mismatch invalidates the comparison. The integrated Telemetry type has no
GPS storage. A timestamped Telemetry.Satellite accompanies the motion sample.
Only validated WGS84 measurements go through C’s observeGPS. The residual
in ticks.jsonl is computed separately for scoring. C gates fixes itself.

All receiver parameters are assumptions. At 5 Hz a stationary Gaussian
process combines two independent components with exponential correlation
times of 45 s and 1.5 s, weighted 0.8 and 0.6. Horizontal sigma per axis is
1.2 m in open air, increasing linearly to 5 m within 8 m of a wall, roof or
tree taller than 2 m. Vertical sigma is 1.6 times horizontal. A two-state
outage process uses exponential transition probabilities. Mean clear times
range from 120 s in open air to 8 s at obstruction, with outages lasting
1.2 to 5 s on average. The GPS fix requires a motion receipt within the preceding 250 ms.
There is no independent satellite latency. These are simulated stress cases.
C’s Outdoor.swift provides the assumed surveyed tie (43°, −115°, 500 m,
0.36 rad bearing, 0.1 m horizontal, 0.2 m vertical and 0.003 rad bearing
uncertainty) and motion noise settings. The motion sensor uses the shared receiver.

## Joined flight comparison · Simulated · real DroneTracker

Use a full clone with the candidate commits and a fresh output root.
Run full batteries in the coordinator’s container only.

```sh
python3 tools/drone/e2e/batch.py "$OUT/base" home:1-8 --guard 70fe4e803 --ground none --land-person none --simulator 70fe4e803 --tracker 70fe4e803 --explorer 2db0eaff8 --jobs 4 --stall 0.35
python3 tools/drone/e2e/batch.py "$OUT/blocked" home:1-8 --guard 70fe4e803 --ground none --land-person none --simulator 70fe4e803 --tracker 70fe4e803 --explorer 3a2f19d82 --jobs 4 --stall 0.35
python3 tools/drone/e2e/paired.py "$OUT/base" "$OUT/blocked"
```

The joined comparison keeps the simulator’s world, body dimensions,
integration and movement at 70fe4e803. The current harness provides
the delayed decoder bridge, sensor model, phone spin and scoring limits.
When a guard lacks Airframe and the simulator requires it, the harness
announces the substitution of joined physics and records that effective
simulator as S in refs.json. F identifies the harness. Each output root
is tied to its resolved F, S, A, C and G commits.

The report includes explorer activity, turn intervals and blocked seconds
by first condition and request. Fields absent in older explorers show a dash.
Gains in real-tracker coverage during turns use the previous tick’s command.
The scorer runs at 4 Hz, so these are timing associations. No score flows
back to the pilot. A failed gate still writes summary.md. Run paired.py on
complete realistic home batches with matching F, S, A and C. It rejects
unsafe trials and regressions of the median or minimum real-tracker coarse
coverage. Inspect each pair, including idle time and distance, before joining.

### Memory gate and pilot exit codes

Swift 6.2 can reserve too few bytes for an async function that keeps SIMD
values or large structs across an `await`. The last saved words then land in
the next heap block. `batch.compile_pilot` runs `async_frames.py` on the
finished pilot (about 1.5 s, needs `nm` and `objdump`) and refuses one that
leaves a frame. `frames.txt` records the pass. A build from before this gate
is checked when its directory is resumed. To check any Linux x86-64 pilot, run
`python3 tools/drone/e2e/async_frames.py PILOT`. Keep such values in a class or
in a synchronous step, as `LossFlight.prepare` does.

Every flight writes the pilot's exit code to `exit`. A timeout or stop
means **NO RESULT**. It contributes neither a pass nor a failure. Other
unsuccessful exits mark the flight INVALID. Exclude both even when
`outcome.json` is complete. Older flights can lack an exit record.

The runner's timeout still applies. After closing the codec input the pilot
allows 15 s for shutdown, then exits 124 with a diagnostic. On Linux the
kernel confirms exit first. Foundation normally collects the status. If
its socket notification is lost and the child is still waitable, the pilot
collects that status directly. The sandbox test in `benchmark/CodecSmoke.swift`
checks 200 real codec exits, a nonzero child and a deliberately stuck child.

## Controller readings · Simulated

Batch accepts `--readings realistic` (default), `missing`, `zero`, `wrong` and
`perfect-readings`. Other runners accept the same values in `DRONE_READINGS`.
Use separate output folders. The comparison changes controller readings only.
Old results with exact motion cannot establish camera accuracy. A correct
quantized reading can coincide with truth, particularly a stationary zero.

DroneSimulated’s AircraftReadings uses the actual Neo 2 observation parser.
Only the comparison mode returns unquantized inputs in process. Loopback
still uses the physical wire steps and suppresses the motion packet when
speed is missing because it has no validity flag. The standalone fake
requires DroneKit’s ControllerPackets product from the test build. Set
`CONTROLLER_PACKETS` to override the debug executable path.

Readings.swift lists assumed bias, drift, timing and dropout sizes. Spin.swift
models spatially correlated phone registration drift and sparse noisy depth.
The local launch mark defines the origin. These are assumptions pending
measurement, including the phone’s drift and range errors. None authorize
flight or change the tracker’s limits.

## Precision and repeated ground · real tracker

Run `batch.py OUT straight:1` for C’s seed-exact pasture fixture. It climbs
to 5 m, flies 100 m, turns in place and returns along the same strip in
170 s. The only wall is at the pad. The four dirt patches use the stone
grain with a soil tint. The rest uses the property’s turf.

Every usable position must be inside its bound. At least 90% of pictures
must have a usable pose and 90% of cruise pictures must have a bound below
one fifth of true local centre clearance, capped at 30 cm indoors. A 5 m
height in open air therefore calls for less than 1 m, and 1 m in a room
calls for less than 20 cm. These scoring targets confer no authority to move.
The survey also requires supported ground revisits as defined in the report.
Guarded flights report real-tracker coverage whenever the independent scorer
gains area. The no-gain stall check uses five flying seconds of history and
the same share threshold as idle time.

## Room coverage and blocked hovers · Simulated · real tracker

In home runs, `outcome.json` keeps `coarse` and `close` for the whole home.
The `room` object scores the same exposures and 30 cm grid samples inside
the initial confirmed scan outline. Opening another door leaves this
denominator fixed. When the person confirmed the whole home, the second
score uses the surveyed starting room and the report says so. The exact
polygon area fraction `homeShare` can differ slightly from `cells / homeCells`
at walls. The coarse and detail scores require two unobstructed views
15° apart at 10 and 2.5 mm per pixel respectively.

`visible` estimates how much of the room has even one view. The
`coarseCeiling` and `closeCeiling` estimates require two qualifying views.
They use true geometry and the original flight permissions. A 40 cm grid
connects six neighbours from launch, checking the swept hull plus 8 cm
and allowing the camera to look freely. These geometric estimates ignore
battery, map quality and localization. Off-grid viewpoints can exceed them.
`summary.md` and `losses.py` report both scores and all three estimates.

For a blocked move the recorder can replay hover against the same guard
and map. **Hover place not proved free** requires zero travel on the guard’s
1 mm vertical hover check at the current estimated position. The `hover`
object in `veto.jsonl` and `blocked.jsonl` gives the origin and closed
cell indices grouped by reason. Multiply each signed index plus 0.5 by
`size` for its centre in metres. The recorder reconstructs the latest
solid votes from accepted depth and the spin mesh. Direct hits take
precedence over overlapping uncertainty bands in one frame. Reopened
cells are excluded. Historical traces without this probe keep their
original labels.

For short home prefixes set `SORTIE_ROUTE_TRACE=1` on a fresh batch.
Join `routes.jsonl` to `ticks.jsonl` on `i`. Compare the guard's `budget`
with the explorer's `postBudget` after planning. A missing quote means
no known way home. `routeHome` and `path` are the explorer's stored
points where the selected ref exposes them. `sweeps` are guard replay
queries. `search` checks the indoor planner's box on the tick's map,
including the previous route when it changes. These checks are probes
even on ticks without a new wish. Each leg lists cells at a failed
destination or the first unproved 8 cm step when the destination fits.
`below` separates the forced-landing check from the swept body.

`depths.jsonl` holds spin depth (`i = -1`, keyframe index) followed by
accepted map updates (tick, picture index). Depth, possible obstacles and
clear ranges are row-major optical metres. The camera pose and time are
the registration at exposure. Rebuild the spin mesh separately using the
same simulator and seed. Both files are diagnostics and can be large.

## Landing evidence · Simulated · real tracker

Guarded batches write one landing row per flight and an **Ends** count
by outcome, latch, actor, action and ground evidence. The wait starts
when FlightGuard commits to landing. Searching for a diversion does
not start it. It ends at the applied command that starts descent or the
first observed automatic descent. Unfinished holds have a lower bound.
Both distances are horizontal from the launch point.

A proved shaft requires a fresh clear result in a replay that returned
the same decision, plus the guard’s acceptance of the evidence. The
landing candidate requires a current LandingView. Use the registered
ground check below to connect it. A forced descent can still use ordinary LAND. The command
column distinguishes forceLand. A battery latch can precede an emergency
override, so read both latch and descent columns.

Guarded flights in `batch.py` and `journey.py` default to
`--ground 829b2b1cb --land-person yes:4`. The simulated observer checks
the landing area after four seconds. `--land-person no` taps Wait after
half a second. `--land-person none` logs the question in silence and
keeps the ground check. `--ground none` omits the matcher overlay for
historical comparisons. An omitted guard defaults to `1d917cd54` with
the overlay because this checkout's guard predates PadPicture. Without
the overlay it defaults to HEAD. Use separate output directories.
Prescribed surveys and straight paths use neither option.

The question requires a stationary landing request refused for unverified
ground. A missing position or landing wish keeps the question for up to
one second from the last qualifying picture. Stop, a move over 30 cm
sideways or a descent started by the guard cancels it immediately.
After ten seconds a continuing question renews its ID when no tap is held.

The earliest answer is after half a second. A tap waits up to one second
for the same question, position and stationary refusal. The observer
checks the true simulator launch footprint (one metre square) down to the
floor at the tap and again before delivery. An obstruction means Wait,
with five seconds before asking again. One clear answer sends FlightGuard’s
`.landHere` once. It cannot confirm a later protection request or cancel
an accepted descent. `landing.json` records IDs, press and delivery times,
withdrawal reasons and touchdown with true positions. `losses.py` counts
withdrawals separately from lost positions. The Ends table distinguishes
personal confirmation from registered picture evidence.

Read an existing guarded output directory without rebuilding or flying.

```sh
python3 tools/drone/e2e/ends.py "$OUT/base"
```

Legacy logs without the latch audit can identify a physical descent,
an applied command and an explicit unverified-site warning. They
cannot establish positive ground proof or the exact wait.

## Join a return route and landing picture

Run from the full checkout in the CPU container. `home:1-8` varies the
seed in layout 1. `homes:1-8` varies both, using layouts 1 through 7 and 0.

```sh
python3 tools/drone/e2e/batch.py "$OUT/join" homes:1-8 --guard 1e0c87890 --tracker cd010040e --explorer 33d75cde3 --ground 829b2b1cb --simulator 70fe4e803 --jobs 4
python3 tools/drone/e2e/losses.py "$OUT/join"
```

With compatible guard and explorer refs the quote is taken **after**
`wish`. Only a detour bearing the active fix's stamp can accompany it.
`--ground` adds the registered matcher to the selected tracker, requires a
picture in FlightGuard and also selects post-wish pricing. It works with
`journey.py` and with `compare` (use `--before-ground` for the other arm).
An incompatible selection fails at build time. A tracker that contains
the registered sequence checker already selects it automatically.

Landing observations use the delivered HEVC picture, its paired pose and
the registered spin. A missing, stale or refused view supplies nil. A
single clean frame cannot certify the pad. The first observation in
`proofSince` must precede `viewTime` and all 64 cells must have two
sightings. The live decision and read-only replay share one call site.
Required ticks, delivered proofs, guard-carried proof ticks and stamped
route offers are counted separately. A supplied view alone makes no
claim about the guard's decision.

`losses.py` also reads existing flight folders and batches directly. The
summary links to every loss in `losses.json` and each blocked tick in
`blocked.jsonl`. A gap starts on the first airborne tick without a usable
fix. A fresh fix, touchdown or the observation cutoff ends it. Drift uses
the farthest true 3D displacement from the first lost tick. Room names
refer to the surveyed dividing wall. FC marks a reported pitch when the
optical pitch is absent. New `veto.jsonl` records keep the limiting guard
probe in original units. For a rejection before a map query the example
reports the count of probes reaching the map. Missing historical evidence
stays unknown.

## Next-room owner trials

Use an explorer ref containing E's matching DroneMission and DroneExplore
changes. Only the room containing the pad is confirmed at launch. The
simulated owner traces its plan to the dividing wall. The permission
boundary never supplies depth or a hint of where to look for the opening.

```sh
python3 tools/drone/e2e/batch.py "$OUT/owner" home:1-8 --owner yes --guard 1e0c87890 --tracker cd010040e --explorer codex/feat-drone-e --ground 829b2b1cb --simulator 70fe4e803 --jobs 4
```

`--owner yes,no,none,late-yes` assigns presses in discovery order.
Additional doors get silence. Normal taps take two simulated seconds.
A late yes uses the original card 250 ms after its 30 s timeout. A
flight ending earlier can leave the tap unexercised. The price assumes
one extra minute to survey a room. The registered spin supplies independent
clearance evidence. Only the guide can recognize a question and only a
person press on the guard's frozen preview can add its exact outline.

`doors.jsonl` records presentation, reply, installation, refusal and
guide entry. The scorer checks the true centre against the room boundary
and installed outline at 20 Hz **before** any press on that tick, even
during loss of position. Entry without a prior accepted yes is a hard
failure in both the batch and offline replay. No question, a rejected
reply and a door refused as too narrow remain distinct. The current
split homes each have one dividing wall with a single door.

## Residual draught · Simulated · real DroneTracker

`batch.py` leaves the air unchanged by default. With `--draught` it
selects simulator `3f4271e3e` unless explicitly pinned. This includes
both wall modes. Use a separate output directory for each profile.

| Example                                          | Additional motion after the position controller                        |
| ------------------------------------------------ | ---------------------------------------------------------------------- |
| `--draught steady:6@wall --draught-start 5`      | 6 cm/s from 5 s toward the nearest wall at onset                       |
| `--draught steady:45@90`                         | 45 cm/s along +X while airborne                                        |
| `--draught gust:25:3@8 --draught-direction wall` | One 25 cm/s gust from 8 to 11 s                                        |
| `--draught sway:8:6 --draught-direction 0`       | Sinusoidal speed peaking at 8 cm/s, period 6 s, first moving toward −Z |

These are assumed **uncompensated** velocities in cm/s, up to 45.
The start is on the simulated aircraft clock, default zero. Degrees
increase clockwise from −Z. The default direction freezes the horizontal
bearing to the closest structural wall or fence at onset or liftoff,
whichever comes later. The simulator adds this displacement to the
normal lag, sway and obstacle response before checking contact. The
camera sees the resulting pose. The existing receiver samples the
resulting velocity with scale, bias, noise, quantization and link loss.
Below 5 cm/s the unbiased value rounds to zero. Bias may still cause
a 10 cm/s reading. The pilot receives no draught cue.

With this option `draught.json` stores SI settings. At 20 Hz,
`ticks.jsonl` records `draught` in m/s, integrated `draughtDisplacement`
in m, true body `movement` since the previous tick in m and cumulative
`contact`. Vectors are world XYZ. Both `summary.md` and `losses.py`
show maximum horizontal excursion during neutral sticks and during
zero horizontal wishes, and the distance from launch at touchdown.
Run `python3 tools/drone/e2e/draught_prefix.py "$OUT/prefix"` in the
cloud for a byte comparison against the old calm simulator and a gust.

## Opposite walls · Simulated · real DroneTracker

`batch.py`, `journey.py` and `compare` accept `--walls same|own`. The
default `same` preserves the historical texture. Use simulator
`f302b3e0a` (branch `codex/feat-drone-sim-walls`, parent `70fe4e803`)
for both arms. The phone spin, including its pad approach, and every
onboard picture render the same world. The new mode changes the random
seed and two texture coordinates per oriented plane. Coplanar pieces
around the door share a finish. Geometry, grain amplitudes and scales,
printed motifs, artwork, lighting, blur and noise keep their original
definitions. A blank wall stays blank. Each flight records the selection
in `walls.json`. Older recordings default to `same`. Use fresh roots.

Run the four-way stationary experiment in the CPU container from a full
checkout with both tracker commits and the simulator commit available.

```sh
python3 tools/drone/e2e/walls.py "$OUT/places" --simulator f302b3e0a
```

This reproduces C's Interrupted experiment on five views in layout 1 for
each seed 1–8. It generates HEVC once per treatment and replays the same
delivered pictures, receipt times and controller packets to `70fe4e803`
and `7b0cdd3d7`. Every tracker starts fresh for each view. The cold run
gets only the target pictures. The interrupted run also gets the four
original pad views before the gap. Tick 0 is the start of the stationary
target views. Tick 20 is included. A dash means no usable position by
that deadline. All places stay in the denominator.

The independent C++ check runs the baseline tracker's full-map search
without a motion prior. A mirror-only place has a reflected veto on every
delivered target picture. This is distinct from a final refusal after
multiple pictures. Each treatment retains `images.csv` with per-picture
luma, RMS contrast, mean absolute neighbour difference, C corners and
registration support. The summary compares matching seed, spot and tick,
since encoded packet counts can change which pictures arrive. The full
run fails on a position or reported speed overrun, incomplete replay or
more than 5% change in any of the four image means. It also reports the
spread and share within 5% for individual pictures. `--places 5` runs a
single-seed prefix without claiming equivalence.

To run paired whole flights in the coordinator's container, set `OUT`
to a fresh directory. Run both arms even if a flight gate fails.

```sh
failed=0
for tracker in 70fe4e803 7b0cdd3d7; do
  for walls in same own; do
    python3 tools/drone/e2e/batch.py "$OUT/$tracker-$walls" home:1-8 --simulator f302b3e0a --walls "$walls" --guard d9b72dbfb --ground none --land-person none --tracker "$tracker" --explorer 2db0eaff8 --readings realistic --jobs 4 --stall 0.35 || failed=1
  done
done
test "$failed" = 0
```

The whole flights hold C's original comparison guard and explorer fixed.
For a registered landing experiment, use the same additional `--ground`
ref in both arms and the compatible guard and explorer in the return
route example above.

## Thin obstacles · Simulated

For room flights, `batch.py --thin wall` selects simulator `ac443f9dc`
unless one is specified. Both cameras see the exact background through
the four table legs and pendant cord. Indoors this trial also adds a
3 cm square floor-to-ceiling pole centred at x = −0.40 m, z = −1.10 m.
The yard has legs only. Depth and collisions still see the obstacles.
The default `--thin dark` uses the original geometry without the pole.
Keep treatments in separate output roots. Each flight saves `thin.json`.

Run `python3 tools/drone/e2e/thin.py --paired "$OUT"` to require all 36
recordings from the 75 s cloud comparison in `dark/` and `wall/`. The
root gets `thin-pairs.md` with per-object minima and total sweep counts.
For arbitrary subsets, run
`python3 tools/drone/e2e/thin.py "$OUT/dark" "$OUT/wall"` on the finished
home batches (simulator `ac443f9dc`, guard `1d917cd54`, realistic readings).
Each root gets `thin-clearance.md`. Each flight gets `thin-clearance.json`
with the reconstructed boxes, closest times, command endpoints and cutting
tick indices. The totals count a command once even if it clips several
objects. `walls.json` selects texture only. `thin.json`, the layout in
`site.json` and the seed in `outcome.json` determine the geometry.

Gaps use the physical simulator half extents (14, 6, 14 cm), interpolating
linearly between true centres at 20 Hz. Sub-tick curvature is unresolved.
For each applied translation in `ticks.jsonl`, sweep that body from truth
along the final sticks through the guard's stopping distance
`speed × (0.35 + age) + speed² / (2 × 1.2)` in metres. Include the 1.32 m
take-off shaft. Count again with 8 cm added to each half extent. A tangent
counts. Replay turn lag and receipt times from the simulator, cross-checking
exposure headings and paired packets where logged. Age uses the older of
pose and FC receipt. Neutral, pure turns and automatic descent issue no
translation. These are the commands the guard allowed. Old logs omit
successful internal free-space probes, which can extend farther. The
measurement excludes the guard's additional uncertainty and drift buffers.

## Phone prompts · Simulated

Guarded `batch.py` flights default to `--scan-person follow`. The initial spin,
ranch walking pairs and six lowering pictures stay the same. On each step
prompt the person waits 0.6–1.2 s, raises the phone once and takes a 45 cm
side step in one second. One draw in eight reverses the step. These are
seeded assumptions. Each move must clear the floor boundary and the whole
body sweep. The tracker checks the accumulated phone pictures after each
step. The default keeps the pad fixed. Unresolved advice expires at 60 s
from the start of the spin. The aircraft clock starts separately.

Use `--scan-person move` to follow the same steps and respond to **Move pad**.
The person returns to the pad, then carries it 1.5 m back, trying left,
right and forward in order if blocked. Both walks need full body clearance.
The first valid spot must pass the simulator's original placement test,
including bounds, ground height and the 1.5 m lift with 0.5 m half extents.
The person walks at 1 m/s and spends a second each on pickup and placement.
The 60 s budget must also cover a fresh standard simulator spin and six
lowering views (32 frames over 15.5 s at 2 Hz). The shorter retry omits
the extended shaft views. Old observations are discarded, and phone
registration restarts at the new mark. The scanner, mission, aircraft and
landing reference use the new pad. The same tracker and guard checks apply.
The report counts requests and moves separately and checks the final
`padTo` against the first aircraft tick.

Use `--scan-person ignore` to keep just the original pictures. In all
modes a refused scan stays on the ground. A ready scan still needs the
live stationary lock and guard approval. `scan.json` records prompts,
actions, phone times, positions in metres and the number of added pictures.
The phone table in `summary.md` links each record to its flight. For paired
starts use fresh roots and `factory:1-18 ranch:1-18 --seconds 11`. These
short runs measure launch only and deliberately fail whole-flight gates.

To repeat the 75 s factory comparison with relocation in a fresh cloud root,
run the following from the checkout. Read the **Pad policy move** line even
if the battery gates fail. Check for 18 records before comparing counts.

```bash
python3 tools/drone/e2e/batch.py "$OUT/move" factory:1-18 --seconds 75 --jobs 4 \
  --guard 1d917cd54 --tracker 165ab6ec4 --explorer f66b93ba7 --simulator f302b3e0a \
  --ground 829b2b1cb --land-person yes:4 --walls own --readings realistic --scan-person move
grep 'Pad policy move' "$OUT/move/summary.md"
```

## Landing trace · Simulated

`python3 tools/drone/e2e/landing_trace.py "$OUT/home-10" "$OUT/home-12"`
reads completed flight directories. Each five-line trace distinguishes
the first and final return, whole-home coverage remaining, flying ticks
with a LAND wish, the applied descent command and subsequent touchdown.
Gain uses the preceding wish because the scorer runs before the guard.
A missing landing script supplies no evidence that a question appeared.
Compare `--land-person none` and `--land-person yes:4` with the same
`--ground` ref to isolate the answer.

The **Starts of return** table in `losses.md` and `summary.md` uses the
rising edge of `returning`. A regroup can end a return while its reason
remains on later ticks. Each row gives the tick, aircraft time and
`returnReason`. With an explorer publishing station diagnostics, such as
`ad4255c59`, each tick also carries `candidateCounts` and the latest
`candidateTime` once a search has run. Counts refer to that search.
Do not sum them over ticks or add the `cell.*` breakdown to the veto
totals. Older explorers such as `f66b93ba7` supply only the reason.

## People in simulated homes

Use the CPU harness only. The simulator branch is `codex/feat-drone-sim-people` at
`4fa974f85`, based on the thin-object simulator. The guard, tracker and explorer
receive ordinary images, phone ranges and controller readings. The truth audit
runs outside their decisions. The existing simulated landing helper can still
refuse a tap over an obstruction.

```sh
python3 tools/drone/e2e/batch.py "$OUT/behind" home:1-16 --people behind \
  --guard 1d917cd54 --tracker 165ab6ec4 --explorer f66b93ba7 --simulator 4fa974f85 \
  --walls own --readings realistic --scan-person follow --land-person yes:4 \
  --ground 829b2b1cb --jobs 4
```

Omit `--people` for historical output. `--people empty` instruments an empty
control. `--people side:8` fixes the script seed at 8 across homes. Without the
suffix, each script uses the room seed. The seed selects the lane or position,
pace, start delay, sleeve colour and raised hand as applicable. The people wait
in their initial poses during the phone scan. Their clocks start on lift.
An unlaunched flight cannot exercise an approach.

| Script                | Encounter                                                                                                                      |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| `sitting`, `standing` | Still, facing the launch area. Sitting means seated on the floor with knees bent.                                              |
| `past`, `rise`        | Cross in front of launch. In `rise`, stand up over 1.5 s first.                                                                |
| `door`                | Cross from beyond the open threshold towards launch. Requires `--walls own`.                                                   |
| `behind`, `side`      | Approach along the initial rear or left axis and continue across the launch position.                                          |
| `below`               | A 1.1 m child with hands down crosses below nominal hover. Check actual overhead overlap in the report.                        |
| `child`, `run`        | A 1.1 m child crosses in front, walking or running.                                                                            |
| `sit-down`            | Walk in and sit down near the pad. Credit this trial only if the seat is reached and previously free cells are recorded there. |
| `two`                 | A crossing and rear approach together, on separate paths.                                                                      |
| `dog`                 | Low four-legged body crossing the launch area.                                                                                 |

Adults and walkers travel at 0.3–1.4 m/s, runners at 1.4–2 m/s. Every path
sweeps an envelope enclosing all parts against the room before launch. A blocked
path fails setup. Paths never dodge, chase, disappear or reroute around a drone.
The aircraft may turn or drift before an approach, so the script name alone
cannot establish the actual view or a close pass.

The cartoon uses axis-aligned boxes for the head, trunk, arms, hands and bending
legs. It has no faces, detailed anatomy, hair, fabric motion, natural turning
or realistic gait. Clothes include dark, bright and wall-coloured textile.
Colour matching does not hide depth. The phone and drone see occluded surfaces
through the same depth raster. The existing optics model uses camera motion,
without independently integrating limb motion during exposure. These images
cannot validate recognition of real people. A strike records contact without
simulating impact dynamics, injury, wash from limbs or a human response.

### Reading the measurements

- `people.json` stores each path and subject. `encounter.json` and the people
  table in `summary.md` combine the closest approaches across subjects. All
  flight times are aircraft seconds, distances metres and speeds m/s.
- From lift through touchdown or cutoff, measure hull to nearest part at
  physics steps up to 10 ms. Sweep both shapes between samples for contact.
  Split by true 3D drone speed above 0.05 m/s versus at or below it. Positive
  closing is the decrease in gap per second over the preceding step, shortened
  to first contact on a strike. Each contact onset records who moved.
  `walkedIntoStopped` marks a moving subject striking a stopped aircraft.
  Height is aircraft underside minus head top. `minimumOverhead` requires
  overlapping horizontal footprints. A missing minimum means no such sample.
- First visible means at least one nearest-surface pixel in a 480 × 270 drone
  exposure before blur, compression or packet loss. Record gap and pixel count
  then, separately at first airborne visibility and first delivered visibility.
  A single pixel gives an optimistic warning time. The earliest published
  `personDetected` decision at or after visibility gives the delay. The baseline
  publishes no such check. It reports **never** and zero checks. Empty flights
  have an unknown false-alarm count until checks exist. Count positive ticks
  when available. A single alarm cannot identify which of two people was seen.
- Intersect every occupied part with G's 16 cm cells. At each 50 ms guard tick
  test `Volume.open(lifting: false)` on the same snapshot used for travel.
  Record cumulative seconds per cell, longest continuous overlap and time with
  any such cell per subject. Hold each observation to the next tick. The seat
  count uses cells already open before the walker started moving.
- Match spin vertices in raster order to the first body hit at the unbiased
  phone pose. Check their actual registered cells for solid votes after the
  spin and at the end. Also count phone depths and accepted flight depth
  samples on person rays. Final solid overlaps include both, with a separate
  count outside the final body. A cell can also contain furniture or floor.
  These are map and 3D input measurements. They do not prove which features
  a later reconstruction, export or upload would retain.

### Warning distance and blind approaches

Use the assumptions in `docs/drone/PEOPLE.md` and `docs/drone/BENCH.md` at
`2572c631a`. In each exposure compare the actual first-seen surface gap with
the entire distance the two can close. At 0.5 m/s aircraft speed and a
1.4 m/s approaching walker, even perfect recognition on the first look needs
**at least 2.39 m for motion alone**.

- Picture, transport, detection and neutral take 100 + 85 + 40 + 50 ms.
  Keep both the 150 ms age and 350 ms reaction reserves. Delay is 0.775 s.
- At 0.9 m/s², time to rest is 0.775 + 0.5/0.9 = 1.330555… s.
  Drone travel is 0.5 × 0.775 + 0.5²/1.8 = 0.526388… m.
  Walker travel is 1.4 × (0.775 + 0.5/0.9) = 1.862777… m.
  The sum is 2.389166… m. A 2 m/s runner takes the sum to 3.1875 m.
- Another half second of stale range adds 0.95 m for the walker, taking
  the required distance to 3.339166… m. An unseen 1 m step would make it
  4.339166… m. No such maximum step is established. Account for the swept
  hull when measuring from the centre, at least 8 cm stand-off, reach, pose
  and range error, wash, drift and motion after rest. Even hovering allows
  a walker to close 1.085 m during the delay and keep coming.

A person directly behind, above, below the frame, behind a wall or approaching
faster than the camera can turn into view has **no guaranteed first picture**
in the live feed. No recognition algorithm can recover a missing view. At
1.5 m height the level simulated lens cuts off roughly the bottom 0.99 m at
1 m range. A child or pet can vanish at close range. A prior phone spin gives
no live warning. Independent onboard intervention, alert and hold under these
controls remain unproved. A stopped drone can still be struck. No positive
safe speed, seated restart distance or real flight approval follows.

### Full cloud baseline

From the harness checkout with both branches and all component refs available,
run the following in the CPU container.

```sh
export OUT="$(mktemp -d "$PWD/people.XXXXXXXX")"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
python3 tools/drone/e2e/people_matrix.py "$OUT" --jobs 4 --seconds 750 --check-off
```

The runner reuses one pilot for the matrix. `--check-off` also builds the
previous simulator at `ac443f9dc` and requires byte-identical flight files
on a four-second control that includes takeoff with people omitted. Only
`worker.log` is excluded for host process messages. Hashes go to
`off-sha256.json`. The matrix uses 16 seeds of home
layout 1 per script including empty, 224 trials in total. `baseline.md`
links to per-script reports. A gate failure gives a nonzero exit after
the other scripts run. Keep failures and missing records visible. Resume
with the same output directory and arguments.

For planning, previous 75 s home prefixes took 42–49 s of wall time each
on the shared CPU. At that rate four workers need about 6.5–7.7 hours if all
224 trials run to 750 s, or about an hour at 100 s per flight. Allow extra
time for the two builds, people scoring, variation across cores and uneven
landing times. Cloud throughput remains unmeasured.

## CEILING, not a result · simulated homes only

These are counterfactuals in the Linux comparison harness. The app has no
entry point. A ceiling flight has a separate report and carries the warning
in every tick, outcome and ancillary measurement. Do not feed it to a safety
gate. With no switch the original flight path and file schema apply.

```bash
python3 tools/drone/e2e/ceiling_matrix.py "$OUT/ceiling" --jobs 4
```

This runs base and all five switches on `home:1-8` for each of `f66b93ba7`
and `02b5b025f` (96 initial batteries). The seeds vary within layout 1. Select
`--site homes` to vary the layout too. Repeat `--explorer REF` to choose
another set, and name arms in flying order with
`--arms base pose distance mappose` (A1 and A2 fly only when named). Each build pins guard `1d917cd54`, tracker `165ab6ec4`,
simulator `f302b3e0a`, ground check `829b2b1cb`, own walls, realistic
readings, follow and no landing answer. A 750 s request allows the 720 s
aircraft to finish. A shorter request measures only a prefix.

```bash
python3 tools/drone/e2e/batch.py "$OUT/ceiling-one" home:3 --ceiling all \
  --guard 1d917cd54 --tracker 165ab6ec4 --explorer 02b5b025f --simulator f302b3e0a \
  --ground 829b2b1cb --land-person none --walls own --readings realistic --seconds 120 --jobs 1
```

- **A** `--ceiling map` uses the optical Z buffer of each delivered
  480 × 270 exposure with its exact camera transform and zero depth and
  position bands. A harness extension joined to the temporary explorer
  compilation unit retains the regular survey for landmarks and support.
  Dense voxel traversal additionally records every ray up to its first
  return and preserves all hits in the shared volume. Missing pixels give
  no evidence. The lattice is 16 cm, with a 20.48 m observation cube
  centred on the origin for these homes. One ray can clear a cell and
  one hit closes the whole cell. The phone scan, tracking, packet loss,
  occlusion, map discretization, planning and guard remain limitations.
- **B** `--ceiling pose` gives each received picture its true body and
  camera poses and world velocity. Paired and watchdog motion use the
  corresponding truth in body axes, including heading, height and gimbal.
  The position sigma is 1 cm. The speed is the one at exposure, so its
  three sigma cover the true change until arrival (at least 1 cm/s sigma).
  Each telemetry packet is replaced once and then held, because the guard
  refuses a reading that changes under an unchanged stamp. The guard still
  grows its three-sigma bounds with age. Real stereo depth, drift in the starting
  phone scan, delivery timing, battery telemetry and guard checks remain.
- **A1** `--ceiling distance` gives the ordinary map the true distances of
  each delivered picture, without range error. Camera pose and position
  band are the tracker's own. Nothing else changes.
- **A2** `--ceiling mappose` keeps the measured distances and their error,
  but files them in the map from the true camera with a 1 cm limit. The
  guard, explorer pose, ground check and telemetry keep the tracker's view.
  Neither A1 nor A2 uses the dense voxel traversal of A.
- **C** `--ceiling map,pose` combines A and B. The real planner, guard,
  landing proof and lack of a person's answer can still end the scan.
- **D** `--ceiling all` adds a simulation-only stand-in. It checks lift,
  descent and straight stopping sweeps of commanded and current velocity
  against the analytic boxes using the physical half extents plus 8 cm.
  The floor supports lift and touchdown. Braking uses the same 350 ms
  reaction and 1.2 m/s² deceleration. The 20% reserve and the explorer's
  return quote still matter. It has perfect geometry, no uncertainty
  vetoes and no pad-picture or human wait. Momentum and a requested
  direction are separate sweeps. These do not prove a curved transient
  clear. Actual contacts are measured by the original simulator.
- **E** `--ceiling tour` replaces planner wishes with a truth tour.
  A reachable 40 cm lattice supplies candidates on an 80 cm grid at
  two heights and six orientations. Greedy selection uses disposable
  copies of Footprint, preferring second witnesses at least 15° apart
  (2 × tan 15° ≈ 0.536 m sideways from a perpendicular 2 m view).
  A second pass plans side, overhead and oblique views at three heights
  using Surface's reachability, visibility and angular tests. Greedy area
  gain prioritizes new pairs. The candidate projection gets no flight credit.
  Nearest neighbour and 2-opt shorten the route. Swept lattice bypasses
  handle furniture and doorways. The aircraft flies the route through
  normal sticks, yaw, pitch, inertia and battery drain. The tour requests
  at most 0.8 m/s and changes velocity by at most 1.2 m/s². It reserves
  return time before the hard reserve. Sampled viewpoints, order and
  control error can leave reachable cells out. The controller skips a
  station if it cannot advance for eight seconds. This experiment does
  not certify optimality or guarantee 90%.

Read `ceiling.md` and `ceiling-report.json` per arm or `matrix.json` per
explorer. The original Footprint, RoomCoverage and Surface scorers see the
same actual flight exposures at 4 Hz in every arm. Whole-home coarse and
close use the full horizontal denominator. Room percentages use only cells
inside the frozen starting outline. Surface is the separate reachable
surface measure. Pictures count 10 Hz captures including dropped frames.
Airborne motion above 5 cm/s takes precedence over yaw above 0.01 rad/s,
then hover. Refusal seconds can overlap any motion. Detailed conditions
can overlap each other. A 90% claim requires measured whole-home coarse,
touchdown within a metre of the pad without contact and at least 20% left.
The full matrix continues an unfinished battery return from the next
station only after a safe landing and forward progress. Each battery has
its own measurements. The cumulative horizontal and 3D scores replay
the union of actual scored camera poses in the same static world. A
continuation refuses a mismatched scene or route. A single `batch.py`
run always uses just one battery.

The horizontal denominator includes cells embedded in floor-to-ceiling
solids. If the scorer's ray starts inside an occluder, no camera can score
that cell. **Coarse cap** excludes only those cells, so it is an upper
bound even with unlimited batteries. The room and reachable 3D denominators
are different. A blank battery count means no qualifying flight established
that target.

## Simulated static homes · reachable-v1 (frozen)

**3D surface is the primary measure.** Show legacy, reachable-v1 and
unreachable side by side, separately for the confirmed home and its
starting room. Both draw camera positions from the whole confirmed home.
The room clips targets at the near face of the divider, including the
room-facing wall. A closed door can disconnect part of the home. The
definition applies to the rectangular, static, level home batteries with a
single confirmed lot. Changes to any rule below require a new version.

- Use the initial analytic world. Start 1.2 m above the launch after
  testing the shaft (the supporting floor is exempt during lift). Subtract
  all closed solids expanded by the simulator's axis-aligned body plus
  8 cm per face, including floor and ceiling. Enforce the confirmed
  permission as in `Mission.allows`, including the horizontal circumradius
  of the expanded body, 10 cm outline error and the strict height limit.
  Partition the remaining volume into rectangular boxes and flood through
  shared faces of positive area from the launch. Touching at an edge or
  corner gives no passage. Neither flight history, the map, battery, nor
  the planner's sampled viewpoints determine this set.
- Sample all exposed inward and furniture faces, including walls, floor
  and ceiling, on Surface's area-weighted grid (at most 20 cm per side).
  Exclude exterior and buried faces by testing 10 µm along the normal.
  Coarse and close retain Footprint's 30 cm horizontal grid and highest
  upward target below the ceiling. An embedded horizontal cell is listed
  in the excluded share and can never earn credit.
- Require **two** unobstructed rays at least 15° apart, at least 35 cm
  long, from legal cameras with arbitrary yaw and attainable pitch within
  the lens field. Start occlusion rays 10 µm along the normal. For 3D both
  distances must be at most 5 m with incidence cosine above 0.15.
  Horizontal GSD is squared distance divided by the product of normal
  projection and 3840 × lens.fx. Both views must achieve at most 10 mm
  (coarse) or 2.5 mm (close) per pixel.
- Search the continuous connected boxes by testing centres and inward
  corners (one millionth of the way to centre), then bisect the longest
  side where necessary. Range and incidence bounds, a single solid
  shadowing all eight corners, or a cone too narrow for a pair can
  exclude a box or set of boxes. Only actual witness pairs enter the
  denominator. Ambiguity at 1 cm box size stays separately **unresolved**,
  excluded from both reachable and proven unreachable. Unreachable is
  the proved excluded fraction of exposed area or all horizontal cells.
  Report weights in m² or cells. An empty denominator has no percentage.
- Credit the intersection with the original scorers' actual paired
  observations (every fifth 20 Hz tick while flying, original field of
  view, first-ray convention and GSD). No credit for planned poses.
  Legacy home 3D uses Surface's original 40 cm flood. Legacy room 3D is
  the same legacy patch set clipped to the starting room, newly tabulated.
  Legacy horizontal numbers keep the rectangle or original room cells.
  The former battery-to-90 fields still refer to legacy scores.

For new static home flights, read `outcome.json` → `reachable` or the first
table in `summary.md` / `ceiling.md`. The legacy fields remain intact.
For finished batteries, use the same version of the scorer without running
the pilot. From the repository root with Linux Swift available, run

```sh
python3 tools/drone/e2e/rescore.py "$BEFORE" "$AFTER" --expect 64 --jobs 4
python3 tools/drone/e2e/rescore.py "$CEILING" --jobs 4
```

The command descends through arms and batteries, writes `reachable-v1.md`
at each supplied root and `reachable-v1.json` per flight, and leaves the
source records alone. An optional `projection` scores only the planned
stops. Every battery is scored individually. New logs save exact 4 Hz
poses. For older logs retain the parent `refs.json`, site, outcome, and
full tick file with optical pitch. Older harnesses without room scores
require the recorded harness commit in local Git to verify permission
and cadence. Replay checks the saved doorway against the seeded world
and tabulates legacy room scores from the original observations.
Where true yaw is absent, replay the
100 Hz turn filter from issued sticks and check saved exposure rotations.
Estimated pose and noisy FC pitch cannot fill holes. Missing evidence,
unknown geometry and disagreement with legacy results fail the command
and identify the unscored folder. Use `--expect` to catch entirely absent
folders when the matrix size is known.

## Simulated tour order with real tracker, map and guard

Use the batch builder with the pinned explorer below. It enables the
route controller when the explorer supplies its position and drift
checks. The default local Sortie package predates those position checks.

Run the clean control and two obstacle treatments on the same eight home
seeds. Keep the three directories separate. Each battery has the usual
safety and stall checks, so a failed arm must not stop the remaining arms.

```sh
failed=0
for mode in clean dark wall; do
  python3 tools/drone/e2e/batch.py "$OUT/route-$mode" home:1-8 --tour-route "$mode" \
    --guard 1d917cd54 --tracker 165ab6ec4 --explorer f66b93ba7 --simulator f302b3e0a \
    --ground 829b2b1cb --land-person none --walls own --readings realistic --jobs 4 || failed=1
done
test "$failed" = 0
```

The fixture plans the original E viewpoints in the clean home and discards
the truth planner before the phone scan. Only ordered positions, headings
and pitches enter the controller. Each new usable picture refreshes the
normal explorer's map and return quote. The controller requests the next
view using the estimated pose, the explorer's drift and braking checks and
ordinary telemetry. A stalled goal can be skipped after eight seconds.
Return and landing requests take precedence. The normal guard still
decides every action. Estimated arrivals are diagnostics. Only scored
pictures earn coverage.

Dark and wall share identical added geometry. Using the home seed, place a
3 cm pole, 3.5 cm leg and 2 cm hanging cord beside the nominal swept path
before the scan. Each must intersect a nominal 8 cm margin, clear the body
on every segment, avoid other solids and stay outside a 1.4 m half-width
launch column. With a 50 cm exclusion, home 1's lift check failed with a
cord inside the guard's uncertainty margin. Failure to place all three
aborts the trial. Tint is dark brown or the lime wall colour. The
original furniture stays in place.
`route.json` saves planned stops, nominal path, boxes and challenge segments.
`thin-clearance.md` reports actual gaps and allowed sweeps for the three
added objects. A nominal encounter says nothing about how close the guarded
flight got. A grounded or diverted flight can still leave the test unexercised.

### Simulated A1 distance checks

These arms change only the registered depth passed to the ordinary map
on the existing delivery tick. The tracker still sees the original
pictures and the landing check receives the original readings. Keep
the tracker's 64 × 36 sampling, camera, uncertainty on position,
texture and obstacle warnings. Missing packets and whole missing depth
frames stay missing in all three arms.

- `distance-stated` substitutes optical Z from the true exposure on each
  valid measured ray. The relative error and holes stay as measured.
- **UNSAFE** `distance-tight` keeps every value, outlier and hole and
  falsely declares A1's zero relative error. Count its contacts. It
  cannot earn a coverage target.
- `distance-holes` fills unknown pixels in received depth frames from
  the true exposure at those pixel centres. Keep every measured value
  and the original frame's stated relative error.

There is no independent delay queue between stereo and map integration.
`LossFlight.delivery` pairs telemetry 50 ms after exposure and waits for
the decoded packet. The tracker produces pose and distance together.
`tick` calls `observe` on the same tick. A zero-delay `distance-now`
would need future telemetry and a future tracker result or a change to
the tracking clock. The harness refuses that arm.

```sh
python3 tools/drone/e2e/ceiling_matrix.py "$OUT/distance-split" --site homes \
  --explorer f66b93ba7 --arms distance-stated distance-tight distance-holes --jobs 4
```

The matrix runs all three arms even when an arm reports contact.
See [the score sheet](SCORE.md) for the start-room and home reference.

### Fixed simulated home sets

The cloud matrix takes `--site homes --set develop` or `--site homes --set check`.
Without a set, `--site homes` still selects the first eight. `home:N`
still varies the seed on layout 1. Use simulator `f302b3e0a` for the new
plans. The disposable Linux comparison and replay builds add the same
[geometry](benchmark/HomePlans.swift). Neither the phone nor the explorer
loads this file.

| Set | IDs | Count | Use |
|---|---|---:|---|
| develop | homes:1-16 | 16 | The original eight plus eight for iteration |
| check | homes:17-24 | 8 | Held back for checks |
| final | homes:25-40 | 16 | Reserve for the final 200 flights. Geometry checks only until then. |

Each new home has a fixed shell and seed. Rooms span 8–60 m². Plans
include straight and L-shaped suites, 1.7 m wide corridors up to 12 m
long, a turning hall, paired rooms, rooms in series and closed stairwells.
The stairs occupy a full-height solid. There is no legal space above
them. These are level boxes with low ceilings down to 2.3 m. The rear
rooms vary in wall returns, recesses and piers. Finishes include plain
and textured walls, glass panes, wood and textile. The seed distributes
1–12 pieces of furniture along the room perimeter. The start room ends
at the first partition, including when it has two doors.

Run `python3 tools/drone/e2e/check_homes.py` with Linux Swift 6.2.
It checks all 32 new geometries without flying, including the launch
shaft, a clear crossing at each door, launch connectivity and a positive
area patch with two legal views. It also checks the original geometry
of `homes:1-8` and `home:1-40`. The saved `site.json` carries a separate
`plan` number for new homes only. Replay requires that number to agree
with the folder and the recorded simulator.

### 4K motion blur beside reachable-v1

For each target, keep exactly the pair that earned v1 credit, including
the first-ray rule. Count a pair only once per metric. Report the fraction
of those pairs with **both** pictures below one pixel of estimated smear
for dim (1/30 s), room (1/120 s) and daylight (1/800 s). The denominator
here is a count of pairs. The 3D coverage score remains area weighted.
A dash means there were no scored pairs. Plans have no measured motion.

Following the centre-image approximation in `docs/drone/ROOM-DETAIL.md`
on `codex/feat-drone-room-plan`, multiply 2112 px by the shutter duration
and by the sum of lateral speed divided by optical depth and angular speed.
Use true velocity perpendicular to the optical axis and the magnitude of
wrapped yaw and optical tilt changes over the preceding 50 ms tick.
This is a motion estimate. Corners, rolling shutter and focus can differ.

New flights save `score-motion.json` alongside exact poses. Read
`blur` alongside `reachable` in the outcome, or alongside `flight` in replay
JSON. Each scope and metric records the total pairs and passing counts.
For older flights the same replay command checks motion against scored
poses and reconstructs rates from complete ticks. Missing motion leaves
the geometric score intact, marks blur unavailable and returns failure.

## Simulated input sensitivity

[Local sensitivity results and first contacts](SENSITIVITY.md)

[Assumptions and bench crosswalk](../../../docs/drone/ASSUMPTIONS.md) is generated from
[`assumptions.json`](../sim/assumptions.json). Use a flat JSON override such as
`{"wind":0.12}` with `batch.py --assumptions FILE`. The pinned simulator
receives the resolved values at startup. The pilot reports the inventory SHA-256
and numeric overrides. Reusing a battery with different assumptions fails.
Historical non-pinned simulators cannot use aircraft overrides.

The 30 s proof covers homes 1 and 4, two arms and a shortlist including all three
mismatch tests. The legacy-picture arm keeps the old comparison against a fresh export of 9e85b3b3e.
The full command runs complete batteries on homes 1–8, factory 1–2 and ranch 1–2.
Use a new output path for each command. The build gate applies locally.

```sh
python3 tools/drone/e2e/sensitivity.py "$OUT/proof" --proof --jobs 4
python3 tools/drone/e2e/check_defaults.py "$OUT/proof"
python3 tools/drone/e2e/sensitivity.py "$OUT/sensitivity" --jobs 4
```

The full run changes every adjustable input separately, then sets all to their
worst endpoints. A positive cost is the paired loss of start-room 3D percentage
points for homes and legacy site 3D points for the larger spaces, averaged by site.
Keep the separate site rows when comparing domains. The dense truth arm moves its
128³-cell window with the camera on large sites. It records global hits and sees
only the portion of a ray inside that window. The real tracker arm has no such
substitution. Neither arm uses a route oracle. The default guard believes 1.2 m/s².
The brake treatments cap deceleration at 0.9, 0.84 and 0.63 m/s², the latter two
30% below the pinned and stress references. Stick response is slowed from 75 to
112.5 ms. Separately, delay-ref and delay+50 impose 350 and 525 ms of
command transport before the actuator responds. These test the full fixed
guard reaction allowance and 1.5 times that allowance. The normal plant
has zero transport delay and two response filters. The residual wind test applies 0.675 m/s from lift-off against a 0.45 m/s
allowance. During climb the separate 0.45 m/s unopposed draught is our choice.
The smaller 0.12 m/s closed-room residual is a guess for all three phases. The direction in
both cases is world +X. Both commands also sample sustained drift from 0.05 to
0.40 m/s in 0.05 m/s increments. The contact list records the first control tick
with zero clearance when available. Swept contact can occur between samples.
Coverage after contact is diagnostic only. Sampled endpoints cannot establish the exact
physical failure threshold. Reports retain all failed launches and contacts.

### Simulated wind through touchdown

Use `{"wind":0.12}` for sustained +X residual velocity in m/s.
The ordinary still-air control uses zero. The residual starts on lift-off.
Set `wind_after_hover` to 1 to delay it until the first flying step.
Set `gusts` to 1 for seeded 0.65 s pulses of (+0.34, 0, −0.12) m/s every
two seconds. A pulse adds to the steady value and can exceed the guard
allowance. The pulse clock starts at take-off even with delayed onset.
Climb yaw and horizontal errors use the scene seed on a separate stream.
A positive `climb_draught` overrides X speed on the automatic climb only.

The landing assumption spans perfect horizontal hold (`landing_residual` 0)
to full drift (1, the default). Use `{"wind":0.45,"legacy_air":1}` to
replay the older model. The outcome names the model in `air.model` and
records overrides in `assumptions`. The first swept contact and time come
from the integration loop. Outside means touchdown farther than 1.31 m
horizontally from launch. An unfinished landing has no outside result.

The wind matrix pins the historical picture path to isolate airborne drift.
For the paired matrix run `air_trials.py DIR --guard new --start climb`
through the compile queue, one job per combination of `old` or `new` and
`climb` or `hover`. Each process gets 100 s. Only exit zero is scorable.
Render the tables with `air_trials.py DIR`. Use `air_check.py BASELINE`
through the same queue for the open-floor check. Generate the still-air
baseline once with the test-only revision 39ecddb53 and preserve it.

### Room-only reachable-v1 masks

A confirmed starting-room run uses `reachable-v1-room-<hash>.mask`, including
when the planner draws a room coincident with the lot. The scope is also part
of the validated input bytes. Whole-home masks keep their original names.
Outside the room the stored status is an impossible placeholder per face
and two per floor cell. Those targets never enter the room denominator.
The face test uses centre Z plus 0.00001 times normal Z and the cell test
uses centre Z. Equality with the near doorway plane stays inside. Legacy
footprint checks still run. Recorded and projected room-only scores and blur
contain no home fields. The corresponding Markdown columns say **room only**.

### Indoor picture calibration

See [the paired picture measurements](PICTURES.md). The pilot processes
480×270 indoor frames after exposure and before HEVC, using one luminance
transform for the RGB and raw tracking paths. The pre-processing meter still
drives automatic exposure. Outdoor frames and the phone scan are unchanged.
Set `{"legacy_picture":1}` with `--assumptions FILE` to bypass the
signal adjustment and both temporal and spatial filtering. For the old
wind and picture models together use `{"legacy_picture":1,"legacy_air":1}`.

With an existing comparison pilot, a home seed 2 trace from the historical
perfect-readings experiment and an unused output file, run the following
through the project compile queue. The control preserves the original
delivery mask and telemetry. Use the same trace for each treatment and
set `SORTIE_INPUTS` from `assumptions.py --resolve [FILE]` for each.
The audit expects NumPy, OpenCV, imageio-ffmpeg and the pilot's PyAV.

```sh
F=tools/drone/e2e
export SORTIE_INPUTS="$(python3 "$F/assumptions.py" --resolve)"
DRONE_READINGS=perfect-readings SORTIE_SEED=2 SORTIE_WALLS=same \
  SORTIE_CONTROL_RAW="$OUT/home.gray" "$PILOT" control home "$TRACE" "" \
  "$(command -v python3)" "$F/codec.py" >"$OUT/home.jsonl"
python3 "$F/picture_audit.py" "$OUT/home.gray"
python3 "$F/turn_audit.py" "$PILOT" "$TRACE"
```

For a pooled comparison supply all three raw files to `picture_audit.py`
together. Keep the 10 Hz clips separate so descriptors never cross scenes.
The motion control reuses the first 41 recorded pictures' poses and the
delivery schedule. It then renders 99 new views with a fixed angular step
and matching helper readings. These camera paths cannot command a vehicle.

### Planner response time on the guarded phone path

See [flight checks](FLIGHT-CHECKS.md) for timings, slow answers, draught smoke cases and proof counts.

Every explorer request in a loss flight records monotonic wall nanoseconds in
`planner.json`. The batch summary reports the median, nearest-rank p99 and
maximum, pooling answers across flights. Factor zero retains historical timing.
Use `batch.py --planner-factor 1`, `2` or `4` for guessed phone/host time ratios.
For repeatable virtual delivery, use the same factor, refs, seeds and inputs,
a new output root and `--planner-replay PREVIOUS_BATCH`. The runner saves a
copy and hash. The pilot rejects a changed request tick, pose timestamp or
answer count. Host timings from the repeat are separate measurements.

The model follows Mission.swift and Explorer.swift in phone revision
`7774b4438c9`. The computed order, map and return quote stay pending together.
While waiting, a new observation refreshes the guard with a hover. The
explorer misses depth updates during the wait. After 200 ms its answer
expires even if computation continues. Like the app, reject stale picture
or telemetry times (0.5 s). The simulator keeps tracking during the first
200 ms too, so it additionally drops any answer superseded by a newer picture.
The first eligible guard tick rounds delivery up to 50 ms resolution.
These are timing experiments, not measured phone performance.

Run `python3 tools/drone/e2e/planner_proof.py OUT` through the shared queue
for paired 30 s homes 1 and 4 at all factors, a repeat at factor 2 and a
single planted 100, 500, 2000 or 10000 ms request per flight. It checks for
old movements, stale landings, missing resumptions and changed replay ticks.
The historical camera setting is pinned for comparison with the archived flights.

### A door opens during flight

`python3 tools/drone/e2e/door_wind.py OUT` runs just four smoke cases with
guard 533e4627a. The separate set has 144 entries, homes and seeds 1 and 4,
air moving toward +X at 6, 9 or 12 cm/s. Linear rises over 0, 0.5 and 2 s
are guesses. For a later full run use `--guard REV --offset N` for
N = 0, 8, …, 136, one slice per compile job. Never pool with the steady set.

The script replaces only the requested manoeuvre. The live guard can refuse.
Climb onset requires upward motion 0.5 s after take-off, hover requires
speed under 5 cm/s at 1.5 s and landing starts on the first landing tick.
The 2 s requests start 2 s after climb. At their midpoint check actual
motion for the 10, 20 and 30 cm/s steps (within 20% on the requested axis),
turn (over 0.1 rad/s) or descent (over 10 cm/s). Missed triggers are
unexercised. The pilot requests stop 5 s after climb. The onset time,
velocity and turn rate are in the outcome.

The pinned simulator f302b3e0a predates the optional simulated
`takeOffSeconds`. When the selected guard expects this field the joined
pilot takes 2.3 s from that revision's own simulated World.swift, records
the source in `climb-profile.txt` and refuses an unreviewed value. The
aircraft equations stay fixed. Without the field 533e4627a budgets
0.45 × 8 = 3.60 m of sideways clearance instead of 0.45 × 2.3 = 1.035 m.
All four initial smoke cases stayed grounded. Neither historical guard
in the 256 rows has this field.
