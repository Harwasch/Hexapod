# DroneTrack

**Calibration warning.** The earlier simulated surveys, home and doorway
checks used path-derived motion readings. Their position errors cannot
validate camera-only accuracy or flight with a real encoded sensor. In
particular the ranch integral can follow an exact path while its stated
radius grows to tens of metres. Treat those runs as historical diagnostics.

See [the encoded-receiver results](READINGS.md) for the current short
replays, speed errors, floor measurements and 5 m flight limit. The
[consumer audit](LOCKS.md) lists the precision checks each reader needs.
With simulated receiver effects the real tracker produced **146/150**
camera positions at home, **103/150** on a straight doorway passage and
**124/360** on the ranch prefix. None came from coasting or GPS alone.
The ranch fails the 90% availability goal. These are position counts,
not scan coverage. Previous ScanSim surface coverage used a stand-in
tracker.

Use one `DroneTracker` actor per flight. Its only runtime dependency is DroneKit.
The camera rotates about body right. `DroneTracker(cameraOffset: [0, 0, -0.09])`
models a lens 9 cm forward, rotating with the gimbal around the body centre.
The default is zero for coincident centres. Measure the mount before flight.
A separate fixed body-to-pivot translation is not modelled.

```swift
import DroneKit
import DroneTrack

let tracker = DroneTracker()
try await tracker.begin(scan: spin, profile: drone.profile)
// For each newest decoded, lens-corrected picture, in arrival order
let pose = await tracker.track(frame, telemetry: latestTelemetry)
if let depth = await tracker.takeDepth() { await explorer.observe(depth) }
```

Keep the video arrival time on the picture. Pass the estimate, including any
loss, to the guard. The guard must also enforce its own freshness deadline
when pictures stop entirely. This actor runs only when called.

## Ground start

Read `let check = await tracker.startCheck` after `begin`, including on
failure. Show `check.reason` if `!check.goodEnough`. This tests the spin for
visual start coverage. FlightGuard still needs a stationary live camera
lock and its own proof of take-off clearance.

For the simulated ranch pad, face a textured facade 2.5 m ahead. With
the gimbal level, walk a 1.32 m arc one metre behind the pad, phone lens
about 0.9 m above the aircraft camera. Take seven views looking about 10°
down towards the same surface. Include measured camera poses, optical
depth and a position bound per view. These are the limits used for start.

- At least three camera centres, 12 cm apart, spanning 35 cm across or
  vertically in the launch view. Within 2 m horizontally and 0.15–1.7 m
  above the aircraft camera. A pure turn is insufficient.
- Pose bound at most 5 cm and relative depth error at most 3%. An
  unstamped pose cannot establish pad coverage. Each view needs at least
  24 textured landmarks across five of twelve launch image regions, no
  farther than 5 m from either lens. Check their projections against a
  second phone picture at least 18 cm away.
- Live registration uses the launch pose to centre a patch search.
  At least two views must support the independent six-axis solution. The
  aircraft must be within 5 cm of its measured pad. A position discrepancy
  and the phone pose error are shared across points on the same wall.

## Inputs and failure modes

- Pictures and depth share an optical centre and orientation. Supply
  normalised intrinsics separately for each grid. Pixel centres are at
  (column + 0.5, row + 0.5). Depth is optical z in metres.
- A new spin replaces all tracking state, even on failure. An unusable spin
  throws. An ambiguous initial view stays searching. After lock, a rejected
  or repeated picture reports lost immediately. Never extrapolate this into
  a valid control pose. Uncalibrated flight cameras have zero confidence.
- The C++ core downsamples the longer dimension to at most 480 pixels.
  It finds spatially distributed corners, compares binary intensity tests,
  and lifts stable depth samples. Robust local pose optimization starts
  from candidate keyframes. Competing locations or a supported reflected
  image veto initial registration. Search compares a frozen query to at
  most sixteen references per call, including the mirror pass. A fresh
  fit to the newest image is mandatory before returning a pose.
- The local map retains eight recent images and up to 96 keyframes.
  Each key holds at most 180 landmarks. A recent frame can carry 260.
  Up to 32 additional surveyed views survive local key eviction. New points require matching patches
  over two baselines, consistent parallax and small reprojection residuals.
  Tracking first projects older points into the new image and solves for
  pose. A three-view sliding window refines poses and depths. Bearing-only
  tracks can verify motion during a turn but cannot supply depth.
- The initial spin stays fixed. When a past view comes back into sight,
  a geometric fit distributes the end-point correction over the chain of
  keyframes since the last anchor. A large inconsistent correction discards
  the local map. Beyond half a second without visual support, extending the
  chain normally requires recognition of an earlier mapped view or the
  spin. A match against a saved surveyed view must repeat on a second
  exposure within 350 ms with translation corrections agreeing to 35 mm
  and angular corrections agreeing to about 1.15°. Its original error
  remains a floor. A flight-only loop never retires the shared error.
- With fresh body speed and attitude, a motion prior predicts where to
  search. It uses heading changes, estimates the relative clock offset
  and accounts for the rotating mount. Anchored observations constrain
  altitude offset, speed bias and speed gain. Fit against up to three
  older views before adding new stereo points. Deduplicate live image
  cells and use half-resolution search followed by a full-resolution fit
  if the first pass is sparse. The packet can predict a patch centre.
  Bearing agreement alone cannot supply the position.
- Velocity, altitude and gimbal are optional. Arrival age, physical bounds
  and visual consistency gate their use. The drone's yaw is never world yaw.
- Depth is sparse. A patch must have texture, a unique peak along its
  epipolar line, sufficient parallax, and agreement on two baselines.
  Zero is unknown. A hover or pure turn may produce no depth. A new depth
  replaces any unread one, and weak tracking clears it.
- Uncertainty combines an error floor, reprojection residuals, spin depth
  uncertainty, lost support and drift. The estimate is empirical. A coherent
  reflection, repeated structure outside the scan, a wrong spin, or a crowd
  filling the picture can still give a plausible false pose. These tests do
  not unlock autonomous flight.

## GPS and map coordinates

Pass an optional surveyed `GlobeTie` to the initializer. Its origin is a
WGS84 fix at the supplied spin position. Supply the true clockwise bearing
of spin −Z and its uncertainty in radians. The height is ellipsoidal.
`tie.locate(fix)` and `tie.globe(position:time:error:)` propagate the anchor
and heading errors. Include the resulting horizontal error when contracting
a map boundary. This tangent frame is limited to 10 km from the origin.

After tracking starts, send each new fix to `await tracker.observeGPS(fix)`
before its corresponding picture, in phone monotonic time. The stream checks
order, age and displacement. The receiver can constrain the uncertainty
of an already measured optical position. It cannot move the camera centre,
start a track, supply map points or keep the output locked after visual
loss. Optional calibrated motion predictions are restricted to search.
The GPS source has a 1.5 m minimum radius under the current contract,
so it cannot qualify for a 1 m budget. Older GPS and coasting experiments
below describe earlier implementations.

Use `await tracker.setPositionBudget(metres)` before the next picture for
a tighter operational limit, e.g. 0.30 indoors. The default is 1 m at
exposure. Lacking a clearance input the tracker cannot infer the guard's
remaining budget. It reports lost when a matched fix reaches the supplied
limit and continues searching internally. Capture still needs a separate
strict 30 cm check. Only FlightGuard can authorize motion.

## Replays

Run from the repository root. Omit both environment variables for the small
fixture and fault suite. Set only `TRACK_OUT` to include the eight simulated
homes. The directory must already exist.

```sh
out="$HOME/.cache/drone-scan/out/c"
"$HOME/.cache/drone-scan/bin/compile" env TRACK_OUT="$out" TRACK_TUM="$out/tum.bin" \
  swift test --package-path apps/ios/Modules/DroneTrack --jobs 2 --disable-sandbox \
  --no-parallel --scratch-path "$PWD/.swift-scratch/DroneTrack" -c release
```

The simulated replay turns through 360° while following a 10-second loop in
each home. It includes luma noise, quantisation, block offsets, exposure changes,
80 ± 10 ms picture delay and 0.4% focal error. Timings include tracking and
depth retrieval. They exclude rendering and spin indexing. CSV rows include
all losses, with missing estimates written as NaN. Score positions directly in
world metres without fitting a transform to the answer.

### Whole-home flights

From the repository root, record the original guarded pilot once. Each
batch gets a separate compile slot with a 280-second timeout.

```sh
p=apps/ios/Modules/DroneTrack/Benchmarks
bash "$p/record.sh"
bash "$p/record-sites.sh"
bash "$p/run.sh" suite 6 125 0347 time outdoor asan
"$HOME/.cache/drone-scan/bin/compile" python3 "$p/calibration.py"
"$HOME/.cache/drone-scan/bin/compile" python3 "$p/score.py"
```

The recording script exports the earlier tracking test and its simulator
and explorer dependencies from commit `66fc6eec3`. This freezes the path
while the planner evolves. The live renderer supplies the pictures.
`suite` requires the optional TUM file below. `time` pins a 700-frame
diagnostic prefix to CPU 2. The output root is
`~/.cache/drone-scan/out/c/replay`. For individual tests use `LONG_OUT`
and `--filter longFlights` with the command above. `HOMES=16` selects
homes 1 and 6. `LIMIT` skips full-route assertions.

Each route uses SimulatedDrone dynamics, the explorer's initial sweep, then
alternating waypoint passes at up to 0.5 m/s with a varying gimbal. FlightGuard
gets exact geometry and truth so the aircraft completes the same route even
if localization fails. The tracker only gets the initial spin, pictures and
biased telemetry. This is a replay test. It does not measure autonomous
coverage, avoidance of people or landing under tracker control.

Four routes cross open doorways. Home 3's panel stays shut. Home 6 climbs
over stairs and repeats on three batteries with a single tracker. Home 7
is a separate yard. The 9 cm forward camera samples delayed exposures at
10 Hz, with a frozen interval, moving people in the video, block artefacts,
noise, brightness changes and 0.4% focal error. CSV files pair each body
estimate with the exposure-time position. Report availability separately
from errors over returned poses. Return error uses the final airborne
sample before descent. RSS includes the test process and simulator, sampled
every 50 frames. The sliding window retains at most twelve observations in
addition to the spin and current tracking pair.

CSV rows mark a far room past 12 cm beyond the doorway plane. The texture
test uses the input luma alone. At least 24 of 48 cells must have six
samples of contrast ≥20 on each axis. Report all far frames too. Errors
use every returned position, including weak ones. Count missing positions
against availability. Use the shared `PoseEstimate.usableLock` for scoring.

### Long legs and mixed light

`outdoor` exercises the factory aisle, sloped property, barn door and
courtyard with the same tracker. SimulatedDrone and FlightGuard fly
surveyed waypoints using truth for the test pilot. The tracker receives
delayed video with a moving shadow and noise, telemetry, and a 2 Hz
georeferenced GPS stream including a persistent multipath jump. Score
against exposure-time truth, recording sun glare and any depth against sky.
The outdoor pilot is frozen at `9fc1f3900`. Additional passes follow the
same rectangular routes at 10 m on the ranch and 3 m under the factory
ceiling. `outdoor` pins the replay to CPU 2.

`calibration.py` distinguishes camera lock, GPS with speed and height
only, and coasting with relative cues. It lists every returned position
outside one sigma and outside the guard bound in `outside-sigma.csv`
and `outside-bound.csv` under `replay/full`. Frame indexes start at zero.
For weak estimates, three times the reported error is shown for diagnosis.
They have no finite movement bound. The clearance score uses exact site
geometry on the next half metre, a conservative hull, braking and wind.
This is an upper limit on availability. It omits the prior map proof and
the ban on approaching obstacles during coarse transit. The return check
starts at the first textured frame within 2 m horizontally on final approach.
Unknown sky supplies no free-space evidence. This replay does not establish
wire detection or certify open-air flight.

### Reading the camera counts

The previous ranch figure of **99.15%** meant 1,874 of 1,890 pictures
passed the earlier offline braking calculation with exact clearance.
Only **110 (5.82%)** supplied camera fixes. There were 1,673 coasting,
91 GPS-only and 16 unavailable. The guard now reserves at least 1.5 m
for GPS and charges motion uncertainty and wind during braking.

- **Ranch, 10 m** — 462 camera fixes in 1,890 pictures (24.44%, including
  417 local stereo fits), 1,323 coasting, 90 GPS-only and 15 unavailable.
  Depth averaged 2.51 Hz. The offline motion check passed on 55.34%.
  The longest textured camera gap was 74.1 s. Re-lock on the final
  approach took 1.4 s.
- **Factory, 3 m** — 1,192 camera fixes in 1,983 pictures (60.11%, including
  906 local stereo fits), 774 coasting, 1 GPS-only and 16 unavailable.
  Depth averaged 2.27 Hz. The offline motion check passed on 97.63%.
  The longest textured camera gap was 4.7 s. The camera locked on the
  first textured frame of final approach.

Each camera count includes local visual tracking and spin registration.
A new local fit still shares the uncertainty of its map. For example,
at 10 m under a 12 m ceiling the replay reserves 0.207 m hull radius,
0.08 m margin and 0.025 m sample allowance. That leaves 1.688 m before
any ascent. At zero age and 0.03 m/s velocity error, a GPS fix needs at
least 1.5 + (0.36 + 3 × 0.03) × 0.35 = 1.6575 m even before braking.
A 0.1 s delay consumes that remaining margin. See `calibration.py` for
availability, maximum time, approach delay and the longest camera gap.

### Pad and seed regressions

For the F ninth recording, use Python with PyAV 16 and NumPy. The decoder
checks the SHA-256 of each delivered packet against the phone log, then
exports the luma, telemetry, arrival time and scoring truth outside git.
Run from the worktree root through the shared queue.

```bash
base="$HOME/.cache/drone-scan"
p=apps/ios/Modules/DroneTrack/Benchmarks
"$base/bin/compile" timeout 270 python3 "$p/decode-pad.py" \
  "$base/jail-out/codex-feat-drone-f/ninth/0" "$base/out/c/r5"
bash "$p/run.sh" pad wide01 wide23
```

The forty additional replays use four deterministic seeds per world.
Each repeats the first 36 s for homes 0–6 and the yard, or 70 s of
the high ranch and factory passes. They reuse flight paths and vary
the rendered world and spin. Home sensor noise also varies with seed.
They exercise acquisition and the injected freeze in the home runs.
They do not replace the full returns above. After all batches,
`calibration.py` includes these CSVs from `replay/wide` and writes
`confident-misses.csv` with every usable pose outside its guard bound.

### Recorded pictures

The optional real replay uses J. Sturm et al.,
[TUM RGB-D Benchmark](https://cvg.cit.tum.de/data/datasets/rgbd-dataset),
[Freiburg1 XYZ](https://cvg.cit.tum.de/rgbd/dataset/freiburg1/rgbd_dataset_freiburg1_xyz.tgz),
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). No dataset is bundled.
For each RGB timestamp with a nearest ground truth within 15 ms, write a
little-endian record of eight float64 values (RGB time, nearest position xyz
and quaternion xyzw), 480 × 360 luma bytes (Pillow L, bicubic resize) and
480 × 360 float32 nearest-time depth values (nearest-neighbour resize,
divide by 5,000). Use the original pose axes. The test converts the axes,
initializes from six keyframes among the first 30 pictures and withholds all
subsequent poses and depths from the tracker.
The handheld Kinect points down at a desk. The replay assumes a fixed −45°
camera mount. There are no speed, altitude or attitude inputs in this replay.

The encoded-receiver revision also runs this camera-only replay.
760/766 frames locked. Median, p95 and maximum errors were 1.13, 2.62
and 3.53 cm. The first depth model reported 7.79% against 10.17% RMS.
One 5.77 m estimate against 1.27 m at frame 223 accounted for most of
the excess. The current model propagates endpoint and disparity error,
tests adjacent shoulder rays and reserves a mixed patch footprint.
The table compares it with the previous endpoint-only revision.

| Freiburg frames | Maps |  Rays | RMS measured / stated | Maps ≤10% before → now | Views over claim |
| --------------- | ---: | ----: | --------------------: | ---------------------: | ---------------: |
| 30–539          |   49 | 1,157 |        6.45% / 22.41% |                 16 → 0 |                0 |
| 540–795         |   23 |   539 |        4.03% / 17.85% |                 17 → 0 |                0 |

The later segment was reserved after the aggregate had been seen. It
has since been used for regression checks. No real flight or transparent
obstacle clearance has been demonstrated.

The two short simulated depth regressions in round 5 produced 9 and
4 maps against a minimum of 10 in 10 seconds. The revised scheduling
produced 22 for home 4 and 15 for the yard in both final runs.
All percentages above describe tracking or offline clearance. Earlier
ScanSim surface coverage results used a stand-in tracker.

## Simulated closed-door passages

These are real DroneTracker camera estimates along a prescribed path.
The renderer closes the door during the phone scan, then opens it for
flight. Only the scorer receives reference poses. F’s VirtualCamera
applies motion blur, rolling shutter, exposure adaptation and noise.
No coverage or flight authorization follows from these replays. All
earlier ScanSim surface coverage numbers used a stand-in tracker.

The regression is seed 2. With the earlier speed model, picture 149
overshot by 29.26 cm along the path, with 1.21 cm lateral error, −0.33 cm
vertical error and 0.074° heading error. From the last fixed anchor at
picture 79 the path was 7.84% too long. Calibration had assigned a
1.0331 gain and 0.00735 m/s Z bias while accelerating. The 155 local
metric matches at the end all inherited the same drift.

The displacement fit now estimates timing with a fourth column, the change
in velocity. This models the integral of speed over a shifted interval to
first order. Reject solutions outside ±200 ms and terms beyond 6 cm per
sample. On its own, this cut the final overshoot to 6.41 cm. The separate
map correction carries a shared variance floor through the last accepted
measurement and every retained point. Growth per metre includes the
accumulated speed-scale error, which is correlated over the path, and
independent triangulation variance. A local loop can correct coordinates
without resetting the floor. A verified fixed anchor can reset it.

| Seed 2                      | Camera locks | Median error | Median bound | Bound / error | Beyond bound |
| --------------------------- | -----------: | -----------: | -----------: | ------------: | -----------: |
| Before, new room            |      53 / 53 |     18.75 cm |     18.23 cm |          0.97 |           28 |
| Timing only, new room       |      53 / 53 |      4.31 cm |     17.65 cm |          4.09 |            0 |
| Both changes, new room      |      53 / 53 |      4.31 cm |     20.25 cm |          4.70 |            0 |
| Before, fixed anchors       |      80 / 80 |      0.31 cm |     10.28 cm |         32.68 |            0 |
| Both changes, fixed anchors |      80 / 80 |      0.31 cm |     10.22 cm |         32.56 |            0 |

Seeds 101–120 were held out, four per path in repeating order. Straight,
left, right and doorway-turn paths last 15 s each. The 30 s path adds a
15 s dwell. The left and right variants move 36 cm laterally while turning
0.36 rad. The doorway turn reaches 0.9 rad. All 3,580 locks in 3,600 pictures
were within bound. In the unseen region 1,655 of 1,667 pictures locked.
Median error was 6.05 cm against 21.51 cm median bound. This misses the
5 cm median target. Outside that region 1,925 of 1,933 pictures locked,
with medians of 0.41 cm and 11.05 cm. These results are conservative,
especially in the scanned room. They do not establish a Gaussian error law.

From the root, run through the shared compile wrapper.

```bash
p=apps/ios/Modules/DroneTrack/Benchmarks
out=$HOME/.cache/drone-scan/out/c/r6
c=$HOME/.cache/drone-scan/bin/compile
"$c" timeout 270 bash "$p/passages.sh" "$out/doorway" 1 2
"$c" timeout 270 bash "$p/passages.sh" "$out/accept" 20 101
"$c" timeout 270 python3 "$p/passages.py" "$out/accept"
```

## Simulated motion and depth

F’s 1,675-picture home recording at 10 Hz mostly pivots about one point.
The real tracker produced the following first failures on decoded video.
The baseline includes the pivot change. The revised version matches
floor patches to fixed phone points during landing and checks stereo
at 150 ms intervals when moving, separate from map augmentation.
Map publication earns three credits per second up to a two-second
reserve. This allows a short burst after hover while bounding sustained
map traffic. Suppressed publications count under cadence.

| Gate                        | Before | Revised |
| --------------------------- | -----: | ------: |
| Missing delivery            |     31 |      31 |
| No lock                     |     37 |      29 |
| Skipped by cadence          |     22 |      18 |
| Short metric baseline       |  1,567 |   1,571 |
| Insufficient overlap        |      7 |       8 |
| No second view              |      3 |       4 |
| Failed match or uncertainty |      0 |       0 |
| Measured                    |      8 |      14 |

The scorer in `Benchmarks/depth.py` counts a moving picture when truth
has moved at least 3 cm from any of the preceding five positions. Of
55 such pictures, measured depth went from 7 to 13 (1.27 to 2.36 Hz).
Raw video gave 12 (2.18 Hz). F’s subsequent 836-picture optics flight
gave 45/164 moving decoded and 54/164 raw (2.74 and 3.29 Hz).
These are averages. They count nonempty stereo results, without
claiming that the map accepts every ray. A few centimetres of motion
at long range or straight into the scene can still leave insufficient
parallax. A stationary turn cannot prove new free space. A lateral
baseline and overlapping textured views are needed. Transparent glass
with visible texture behind it remains ambiguous with passive stereo.

## Simulated phone survey

`await tracker.spinStep` after `begin` returns an optional `SpinStep`. Check it
also when the scan was refused. `.left` and `.right` request a wider view
of the launch direction. `.relocate` means that both sides were observed
without enough metric support. Re-run `begin` with the accumulated scan.
A nil suggestion conveys no permission to fly. Check `startCheck`, the
actual live lock and FlightGuard independently.

The regular LiDAR start stays first. If the pad cannot be supported or
the launch projection has fewer than 80 occupied 8-pixel bins or six
regions, examine missing-depth rays. The phone poses must have position
bounds within 5 cm. Only a ray measured in at least three pictures can
supply range. The radial one-sigma model is

```
sigma / range = ((boundA + boundB) / (3 range)
                 + hypot(0.8 / fxA, 0.8 / fxB)
                 + 0.0015 + 0.00015 abs(dt)) / sin(intersection angle)
```

Focal lengths are in pixels. Pixel noise, initial attitude uncertainty
and angular drift are assumptions for this experiment. The two position
bounds add because phone pose errors can be correlated. The angular
denominator captures the actual transverse baseline. Points beyond 30 m
or above 12% relative uncertainty cannot constrain translation. A direction
can suggest a small rotation for patch search. The position fit needs
independent metric inliers from at least two views. The live uncertainty
includes transverse phone-to-drone separation times relative depth error,
without dividing the shared error by feature count.

For the comparison run `handheldComparison` with `SPINS` set to the CSV
output and then `python3 Benchmarks/spins.py CSV FOLDER` with Pillow.
These simulated inputs are test assumptions, not measured iPhone specs.

- Use the same seed and aircraft exposures for every path at each pad.
  Retain 480×270 calibrated luma and 96×54 depth. Use distinct phone
  and drone horizontal focal lengths of 0.61 and 0.55 image widths.
  Discard ranges over 5 m or below 25 cm, drop about 5% and perturb
  the rest by up to 1.6%. Give the tracker no simulated mesh.
- A 14.4 s revolution has 37 retained pictures at 0.4 s intervals.
  Turn rate varies ±21% about 25°/s. Start 62 cm behind the aircraft,
  1.27 m above its optical centre. Turn radius is 7 cm for plain and
  53 cm for arm and steps, with 2.5 cm sway and 4 cm vertical bob.
  At the end the feet are 7.2 cm off the start. Pitch varies ±0.05 rad
  about −0.06 rad. Steps add a 5.6 s side sweep to ±90 cm.
  All include a 2.1 s knee bend to 34 cm above camera height.
- Model a first-order horizontal shear for 13 ms readout and integrate
  three samples across 8 ms exposure. Add −4 to +3 luma levels.
  Translation drift starts at 3 mm and grows 0.7 mm/s. Position bounds
  grow from 12 mm by 1 mm/s. Yaw drifts up to 0.12 mrad/s and pitch
  by up to 0.8 mrad. Real pose quality, image processing, pad survey,
  and blur in a real hall remain unmeasured.
- The 10 Hz pilot holds for 2 s, then ascends from 6 cm to 1.50 m
  at 0.4 m/s and hovers to complete the next 10 s. Ascent is scripted
  even when the pad fails. This isolates visual acquisition. It cannot
  establish that FlightGuard would clear takeoff or any subsequent motion.

In 60 simulated starts (seeds 2–6), all 5,687 locks in 7,200
exposures were inside their bounds. Worst error divided by bound
was 0.686. Maximum frame CPU time was 13.94 ms on one desktop core.
The camera could acquire during scripted ascent even when the pad
had failed. These numbers cannot establish safe takeoff.

| Pad            |     Plain |       Arm | Both steps |
| -------------- | --------: | --------: | ---------: |
| Factory aisle  |  18 / 404 |  13 / 416 |    2 / 372 |
| Factory centre |   3 / 199 |   4 / 300 |   10 / 400 |
| Ranch          | 100 / 500 | 100 / 500 |   69 / 477 |
| Home 1         | 100 / 500 | 100 / 500 |  100 / 500 |

Each entry gives usable pictures on the pad (of 100) and during the
scripted climb and hover (of 500). In the factory centre, steps raised
the median number of projected triangulations beyond 15 m from 10 to 143. A 1 m height transfer at 8% radial error alone costs 8 cm RMS
before reprojection, timing and pose error. Under the old quality rule at 0.8 this
limited confidence to 0.50. The geometry precheck is insufficient in
that hall. Prefer a pad facing a textured object in LiDAR range. Wide
steps are a request for more evidence when the scan lacks depth.
They do not reliably solve a factory start. Sparse triangulation is
skipped where ordinary LiDAR support suffices.

## Hover through a short dropout

The bridge requires adjacent pictures at most 210 ms apart, telemetry
no older than 150 ms, a camera anchor within a 15 cm bound, measured
speed ≤0.10 m/s, and at least 18 rotation-consistent matches spanning
five regions. The centre and timestamp stay at the last camera fix.
A weak result has no camera, velocity, depth, or lock. `positionBound`
remains infinite for control. For auditing only, the bridge radius is
three times `error`. It starts at the previous bound plus 32 cm for
two exposure offsets of up to 80 ms at 2 m/s. For each pair add

```
2 dt + (norm(reportedVelocity) + sqrt(3) × 0.05 + 0.05) × (dt + sampleAge)
```

The two allowances cover half a 0.1 m/s bin per axis and 5 cm/s bias.
The full reachable ball remains even when speed is stuck at zero.
End at 350 ms or 1 m, whichever comes first. Only a new camera
measurement can restart. The model assumes a verified total speed
cap of 2 m/s and bounded exposure skew. Outside that envelope the
bridge must not be used for control. It does not extend any timeout.

`Benchmarks/bridges.py` distinguishes actual weak outputs, the original
recording's dropout mask and a missed metric observation injected at
the current picture. For injection the five telemetry streams run
independently on the same frames. They test original readings, sign
reversal with 4 cm/s bias, stuck zero, one-packet delay and rounding
to 0.1 m/s. An additional 160 ms stale stream must produce no bridges.

### Simulated replay of F’s first three recordings

These compare like-for-like replays with the real tracker before the
pivot change and after this round. Counts include absent deliveries.
For the original home recording the decoded pivot loss fell from
546/1,675 to 3/1,675. The later optics recording behaved differently.
There, five of the ten fast pitch changes lacked a decoded lock.

| Trace          |        Locked | Missing | Few corners |   Pivot |    Other |
| -------------- | ------------: | ------: | ----------: | ------: | -------: |
| Home decoded   | 1,036 → 1,615 |      31 |           1 | 546 → 3 |  61 → 25 |
| Home raw       |   881 → 1,643 |       0 |           1 | 702 → 4 |  91 → 27 |
| Aisle decoded  |         0 → 0 |       0 |           0 |       0 |      100 |
| Aisle raw      |         0 → 0 |       0 |           0 |       0 |      100 |
| Centre decoded |         0 → 4 |       1 |           0 |       0 |  99 → 95 |
| Centre raw     |         0 → 1 |       0 |           0 |       0 | 100 → 99 |

Of F’s original 207 decoded dropout spells, camera tracking recovered
some pictures in 193 and every picture in 175. With the original losses
reimposed, the weak bridge spanned part of 161 and all of 44. It needs
a delivered picture and fresh telemetry, so it cannot bridge all 207.
In the direct replay there were five actual weak bridges decoded and
six raw. The maximum true error divided by bridge radius was 0.0141
(rounded up). All five injected sensor modes stayed below 0.040.

The 40 further replays span 17,120 pictures over seven homes, the yard,
the factory and the ranch. All 10,680 actual and injected bridge estimates
were within their respective radii. These include repeated trials on
the same picture with different speed readings.

## Planning a return

G can query the actor using optical poses in the spin frame. For example,

```swift
let view = await tracker.forecast(camera: candidate, lens: drone.profile.lens)
let steps = await tracker.forecast(path: outboundAndReturn, lens: drone.profile.lens)
```

A single view returns up to 576 distinct projected feature bins, fixed
phone points first, then the newest retained flight keys. Each observation
includes its position and original viewpoint, matching range in metres,
a heuristic quality from zero to one and the capture position error in
metres (one sigma). The score tests contrast, scale, direction and spread.
It cannot predict occlusion or lighting. A path accepts up to 32 samples
while the last frame has a camera lock. It returns cumulative distance,
a projected three-sigma position bound and a spin visibility flag per
sample. This extrapolates correlated scale and independent variance from
the current estimate assuming continued matching. Budget for the entire
return leg. Even a view with 24 fixed points across five regions cannot
reset the bound until live camera confirmation. Neither forecast supplies
evidence of free space or a substitute for FlightGuard.

## Simulated endurance and limits

When at least 32 steady, fixed spin observations span 60 seconds, the
tracker fits the drift of telemetry yaw against measured optical heading.
It rejects jumps, high residual variance and rates above 0.002 rad/s.
This only corrects predicted increments. It cannot lower the position
error floor. Home 2's 95th-percentile error fell from 18.63 to 7.15 cm
and the third battery of home 6 went from 14.76 to 5.70 cm.

The real tracker locked on 27,148 of 31,094 long home and yard pictures.
Across returned poses, median and 95th-percentile errors were 2.18 and
6.31 cm. Worst usable error was 12.37 cm. All returns were within
1.35 cm. In textured far rooms 4,870/5,632 pictures locked (86.47%).
The longest textured far-room gap was 15.9 seconds. These miss the 95%
and two-second targets. Depth averaged 1.94 Hz over entire routes, 1.75 Hz
over all far frames and 2.20 Hz over locked far frames. The older mixed
factory route also missed the position median target at 6.43 cm.
No reported positions in the calibration audit exceeded their bounds.
Surface coverage in previous ScanSim results used a stand-in tracker.
A scripted trajectory can continue where FlightGuard would halt.

On the isolated 700-frame desktop run, p95 and maximum wall times were
5.99 and 9.79 ms. The 40 additional seeded replays had 22 frames over
25 ms, worst wall time 43.62 ms, worst CPU time 13.36 ms. This misses a
hard wall-time deadline. Across three batteries the process grew from
43.4 to 61.1 MiB resident by 15 minutes and peaked at 61.2 MiB including
the harness. The map retained at most 96 keyframes. Median CPU time
in the first and last minute was 2.96 and 3.00 ms. Phone timing is unknown.

## Timing, velocity and fixed views

Read `await tracker.speedTiming` for the estimated speed offset and its
one-sigma uncertainty in seconds. Positive means a packet and picture
arriving together sampled speed later than light. Subtract packet age for
a specific picture. The tracker ignores future, stale and out-of-order
motion measurements. Camera resection can still succeed independently.
An absolute camera latency is unobservable this way. Measure it separately
using the link procedure in `docs/drone/BENCH.md`.

An accelerating chord between fixed views gives a timing observation.
To first order, integrated packet velocity minus visual displacement is
the endpoint velocity difference times the clock offset, after correcting
for receipt age. The estimator uses disjoint intervals of at least 390 ms
with at least 0.16 m/s velocity change. It keeps a 20 mm displacement
noise floor, rejects offsets outside ±320 ms and carries unexplained
cross-axis errors. Unobserved timing starts with 110 ms standard deviation.
The prior grows in variance by 0.0001 s² per second without excitation
up to the initial variance. A 30 ms floor and 25 ms independent jitter
remain after learning. These are assumptions awaiting hardware data.

The position bound includes this uncertainty times speed as well as
residual exposure uncertainty. The same alignment applies to GPS transit.
A stationary packet stream cannot teach a clock. On a fresh start the
guard must reserve the motion envelope until a derivative is available.
Use `3 * max(0.01, pose.velocityError)` in m/s for the radial allowance
already used by `PoseEstimate.sweepBound`. An absent derivative has zero
nominal velocity and a full envelope. Weak estimates never authorize motion.

A repeated fixed view no longer has to pay range times scale error as if a
depth perturbation moved the pixel in its source picture. It pays separation
from that picture times scale error, the phone pose bound, disagreement
between two independent resections, angular error, image quality, tracking
innovation and timing. Three consecutive well-spread, agreeing fits are
required. Neither a local loop nor unstamped phone poses qualify. At the
middle of the short simulated two-view test the old geometry term was
17.1 mm at one sigma. The bound fell from 9.46 to 5.73 cm while position
error remained 0.45 cm. This is a controlled comparison, not a door-width
approval.

## Simulated cloud regression

From the root of a fresh checkout with Swift 6.2, Python, numpy and av,
supply a new output directory.

```bash
bash apps/ios/Modules/DroneTrack/Benchmarks/validate.sh "$PWD/tracker-results"
```

The script uses the real tracker offline. No surface coverage is scored.
Previous ScanSim surface coverage used a stand-in tracker. For a short
local build check only, run the same script through the shared compile
wrapper with `--smoke` after the output directory.

- The compressed inputs contain motion records only. The `.f64` files
  are the original pilot paths from `record.sh` and `record-sites.sh`.
  The 40 seeded tests retain the original 360-picture indoor/yard and
  700-picture outdoor prefixes. Their velocity reference comes from
  simulator truth at exposure.
- `in` and `optics` preserve the trajectories, telemetry and receipt
  stamps of F's two simulated home runs. The script renders fresh pictures,
  applies F's sensor model to `optics` and scores raw and HEVC delivery.
  The recorded velocity field was a pilot request, so the speed reference
  is a centred difference of body positions over 200 ms, one-sided at
  the ends. This cannot verify instantaneous gust peaks.
- Seeds 101–120 repeat the five passage paths with F's camera effects
  and the scripted derivative. The timing stress adds a smooth 12 cm
  lateral gust, peaking at 0.314 m/s. The original and stressed trials
  run separately. The same seeds were scored in round 6.
- Stress assumptions span a fixed shift uniform in ±120 ms, linear drift
  of up to ±40 ms over the trial, independent jitter uniform in ±20 ms,
  packet ages of 90 and 190 ms every 43 and 53 pictures, and one lost
  image every 89. The ranges straddle one 10 Hz video interval and the
  150 ms receipt gate. They are not Neo 2 measurements. Only the sensor
  generator receives the offset.
- Inspect `misses.csv` and the per-frame files. A missed position or speed
  bound, missing evidence, or incomplete batch fails the command. Report
  lock counts alongside error and speed statistics.

## Simulated ranch position audit

[Position consumers and precision gates](LOCKS.md) lists the decisions
that need a separate precision check. A good image match can now have a
large radial bound. A regular match outside the capture limit has no
camera transform or depth. It cannot clear launch or landing. Track A
still owns the guard and G owns the route and doorway limits.

The old packet integral charged 5 mm/s times elapsed time as a
common one-sigma bias. Even at rest, 366 s contributed 5.49 m of
three-sigma radius. A local key match always retained the maximum.
`Benchmarks/known.sh` checks the 5.518 m reproduction, including a
one-frame glimpse and a flight-only key. The current visual estimator
has no flight-long packet integral. See [the sensor audit](READINGS.md).

For the optional receiver run use a surveyed `GlobeTie`, including heading
error, and send each `GPSMeasurement` with `observeGPS` before its picture.
Record horizontal and vertical **one-sigma** errors in metres, ellipsoidal
height and a monotonic sample time. A qualified fix can cap a wide radius
at the distance from the camera-derived body centre to the fix plus
three times the full receiver and tie uncertainty and the maximum travel
since that fix. This output is `.gps`. It cannot seed a new landmark.
A jump or expiry removes that constraint. Repeated biases never divide
down. Without the cue, the optical solution and its common uncertainty
remain available. F supplies simulated satellites through the existing telemetry adapter.

In a cloud checkout with the simulator history and Python dependencies
above plus Pillow, run one batch per new directory.

```bash
bash apps/ios/Modules/DroneTrack/Benchmarks/survey.sh "$PWD/ranch-four" 4
bash apps/ios/Modules/DroneTrack/Benchmarks/survey.sh "$PWD/ranch-twenty" 20
```

These use F’s fixed paths, realistic receiver and noisy phone poses. Every 720-second
flight needs at least 6,480 locks in 7,200 pictures, zero positions outside
their radius, and a measured return within 1 m in the last second. Losses
remain in the denominator. The scripted pilot never reads these estimates.
There is no surface coverage measurement or flight authorization here.

The [short ranch loss audit](Benchmarks/RANCH.md) separates missing
range from matching failures using a second, offline process. Only
the live estimator is scored for flight.

## Current speed and landing depth

With at least five consecutive precise resections over 360–640 ms, the
tracker can also fit a current velocity to position differences. Chords
share an endpoint. For each chord, bound velocity relative to the chord
by distance error divided by duration plus half the acceleration
envelope times duration. Check both extremes of the duration uncertainty.
Add the difference between that chord and the fitted derivative before
using the tightest enclosing radius. A steady receiver can corroborate
the fit but cannot reduce this radius.

The model assumes a shared translation, 4.5% scale allowance, at least
10 mm differential registration error per endpoint, 30 ms differential
receipt jitter (simulated radio 25–55 ms) and 3.2 m/s² acceleration
during slow passes. Even a 100 ms chord without position noise allows
16 cm/s of hidden endpoint motion at this acceleration. These assumptions
require measurement on the aircraft. The trigger is deliberately narrow.
A gap, disagreement, rough registration or fast pass restores the wider
estimate. The guard uses three times PoseEstimate.velocityError.

The 390–650 ms window estimates bias from the difference between the
fixed-view chord and the packet integral. The latest packet carries the
change in speed since the window mean. A gap or disagreement invalidates
the correction. The delay budget includes an unseen step in target speed.
The simulator injects (0.34, 0, −0.12) m/s with a 160 ms response. We
also stress 120 and 220 ms as assumptions. At a 120 ms response and
120 ms hidden delay, a new draught can change speed by 22.8 cm/s, even
with a perfect speed reading before the step. A longer past window cannot
prove 5 cm/s under this assumption. The timing offset and dynamics need
independent bench measurement. Keep the guard's wind reserve.

With realistic readings the simulated near-nadir approach at 0.3 m/s
gave three depth maps on each of the six 15-picture passes. The printed
mat at heights 0.5, 1 and 1.3 m had stated single-view relative errors
of 6.07%, 7.16% and 7.40% at 27 cm sideways travel. These are 3.0,
7.2 and 9.6 cm at nadir before adding pose uncertainty. The surveyed
starting views are optimistic. The common term is 4.5% plus √2 times the spin
depth error. More rays sharing the same scale cannot reduce it. An
independent measured baseline or synchronized range sensor and a
calibrated motion model would be needed to estimate scale error per
flight. No 5 cm landing proof follows.

On 23 held-out Freiburg XYZ maps (539 samples), 4.03% actual RMS
compares with 17.85% stated. None meets 10%. Of the claimed variance,
65.37% comes from reserving a mixed foreground patch, 16.85% from common
scale, 15.88% from baseline motion, 1.89% from stereo and 0% from a
separate detected edge. A 13-by-13 pixel footprint covers 2.25 output
cells at this resolution. Reserving a 50% error there costs 0.563 in
summed squared relative error before dividing by retained points. The
reserve remains in force even when no discontinuity was detected.

### One-picture appearance veto

Call `GroundAppearance.compare(frame, pose: fix, now: now, reference: key, floorY: y, radius: r)`
with the current exposure, surveyed keyframe and physical sweep radius.
The reference must be co-registered to depth on a level surface. Both
cameras must look down. The tracker expands the box for uncertainty and
rejects any missing range or pixel. Only `.unchanged(reference: pixels)`
can supply the optional native luma grid for the guard's LandingView.
The guard must independently check the whole surface, time and shaft.
Never use this as a range, clearance or LAND decision.

In exact simulated integer translations on textured print, 15/15 matched
and 0/135 changed or ambiguous cases matched (hand silhouette, toy, thin
cable, shadow, dim light, blur, plain floor and two single-pixel changes).
These are deterministic optical tests. Exact equality refuses ordinary
noise as well. No real acceptance rate is known. A camouflaged object
projecting identical pixels cannot be excluded from a single picture.

### Simulated short checks at 18bdb77f7

F's fixed HEVC survey, original simulator and no GPS. The old path 1
prefix had 78 confirmed bearings across 11 regions at 15.218 s, then
five pictures without an accepted fit. At 15.824 s its map extension
window had expired. On path 2 at 20.426 s there were still 104 bearings
and 30 metric points but the old error cap gave 0.497 confidence. Both
heading-rate estimates were zero. Neither had the minute of fixed
observations required for slow drift estimation.

| Path      | Seconds | Distance | Usable / attempted | Error RMS | Heading RMS | Five-second scale RMS | Final bound | Past |
| --------- | ------: | -------: | -----------------: | --------: | ----------: | --------------------: | ----------: | ---: |
| Crossed 1 |     128 | 123.51 m |        1161 / 1280 |    1.4 cm |      0.220° |                0.263% |     10.43 m |    0 |
| Offset 2  |     128 | 110.84 m |        1210 / 1280 |    1.2 cm |      0.158° |                0.256% |      9.10 m |    0 |

These are short position checks only. The script supplies accurate
body-frame derivatives, pressure height and relative heading. It does
not simulate the full range of telemetry biases. Large bounds can still
prevent movement. Neither prefix reached the final landing. The longest
gap was 29 pictures, during the high pass on path 1.

In the timing-stressed straight passage with camera effects, seed 101,
148 usable poses from 149 received pictures included 53 in the new room.
The new-room median position error was 2.94 cm against a 63.16 cm bound.
The original timing gave 2.67 cm against 60.89 cm. Every tested position
and velocity was inside its bound. These are development results on a
single route. The cloud regression is required before relying on them.

Speed at exposure, in cm/s. Entries are median / p95 / largest.
The ratio uses paired samples. Hover includes speeds up to 5 cm/s.
Creep covers the rest through 30 cm/s. Missing velocity at initial
acquisition uses a zero centre with the entire motion envelope.

| Timing stress | Pictures | True error           | Stated radius         | Error / radius        |
| ------------- | -------: | -------------------- | --------------------- | --------------------- |
| Scanned hover |       23 | 0.19 / 5.40 / 8.77   | 42.45 / 75.86 / 345   | 0.004 / 0.084 / 0.120 |
| Scanned creep |        6 | 4.99 / 10.52 / 10.52 | 73.89 / 87.76 / 87.76 | 0.063 / 0.128 / 0.128 |
| New hover     |       11 | 0.37 / 1.11 / 1.11   | 40.96 / 75.23 / 75.23 | 0.008 / 0.026 / 0.026 |
| New creep     |        8 | 0.61 / 0.97 / 0.97   | 44.29 / 45.21 / 45.21 | 0.014 / 0.021 / 0.021 |

### Handoff at ba05fa1ba

Hold promotion. The slow-flight and depth estimates above are research
results. Neither meets its landing or 5 cm/s objective. The standalone
appearance check and its tests are in 89e98e448 for the ground track.
The surveyed-wall blackout test passes. The separate grass blackout and
return test still fails both recovery checks. Contradictory-packet
quarantine helps the reversed-speed doorway case but also rejects some
real climbs. The paired room bounds sometimes exceed the camera-only
ones. Use the full survey and 40 passages for availability. Prefix
measurements in earlier sections are diagnostics only.
