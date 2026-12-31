# DroneTrack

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
  Each holds at most 180 landmarks. New points require matching patches
  over two baselines, consistent parallax and small reprojection residuals.
  Tracking first projects older points into the new image and solves for
  pose. A three-view sliding window refines poses and depths. Bearing-only
  tracks can verify motion during a turn but cannot supply depth.
- The initial spin stays fixed. When a past view comes back into sight,
  a geometric fit distributes the end-point correction over the chain of
  keyframes since the last anchor. A large inconsistent correction discards
  the local map. Beyond half a second without visual support, extending the
  chain requires recognition of an earlier mapped view or the spin.
- With fresh body speed and attitude, a motion prior predicts where to
  search. It uses heading changes, a nominal 80 ms video lag relative to
  telemetry, and the rotating mount. Anchored observations constrain
  altitude offset, speed bias and speed gain. In a new area, position
  depends heavily on the speed integral. Distance increases uncertainty,
  especially with little travel between metric anchors. A speed sample
  alone cannot establish lock.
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
order, age and displacement. A correction to a camera pose requires visual
`usableLock` and agreement within the combined errors. It uses separate
inverse-variance weights for horizontal and vertical position, capped at
2 cm and 1 cm of influence respectively. It never starts or preserves a
visual lock or changes the scale of the local map.

### Position without an absolute camera lock

Call `DroneTracker(cameraOffset:globeTie:motionNoise:)` with a surveyed
tie and **independently measured** `MotionNoise` for the aircraft. Omit
the calibration to disable coarse navigation. All errors are RMS. Supply
speed noise and residual bias in m/s, fractional gain error, pressure
height noise in metres, residual heading error in radians and yaw random
walk in radians per square root second. The simulated values are test
inputs. No real aircraft calibration has been established.

A spin registration aligns the heading and pressure datum. A pair of
consistent fixes and fresh velocity, height, gimbal and heading samples
are required for transit. The filter integrates body velocity in spin
coordinates. Uncertainty includes integrated noise, correlated errors
over elapsed time and displacement, yaw drift over the travelled path
and the accumulated influence of GPS corrections. After a jump, only
consistent changes in GPS position can contribute until absolute fixes
agree again. The filter keeps the original datum. Distant patch motion
constrains rotation. It cannot establish a new absolute position.

Pass the resulting `PoseEstimate` to the round 4 FlightGuard. Both
coasting and GPS-only fixes use `.gps` with a nil camera. The timestamp
is the last contributing fix or picture. Prediction cannot renew it.
Only the guard can authorize motion, using `positionBound(age:)`,
`motionLimit` and a continuous `CoarseFlightSpace` proof from before
visual loss. Clearance must never decrease along a GPS segment. Do
not use a guard that only checks `usableLock`.

Depth carries the capture position bound separately from relative
range uncertainty. The coarse window keeps up to 24 views. A pair of
baselines must resolve at least ten pixels on the longer one and seven
on the shorter one. For a side step B and focal length f in pixels, the
first condition gives an approximate limit of fB/10 metres. A forward
step provides little parallax at image centre. In coarse transit, rays
less than a quarter of their length below the camera contribute bearings
only. This rejects ambiguous sky gaps and caps the amplification of
height error on horizontal surfaces at four. No depth means unknown.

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
