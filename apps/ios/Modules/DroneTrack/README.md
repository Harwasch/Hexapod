# DroneTrack

Use one `DroneTracker` actor per flight. Its only runtime dependency is DroneKit.
The camera rotates about body right. `DroneTracker(cameraOffset: [0, 0, -0.09])`
models a lens 9 cm forward, rotating with the gimbal around the body centre.
The default is zero for coincident centres. Measure the mount before flight.
A separate fixed body-to-pivot translation is not modelled.

```swift
import DroneKit
import DroneTrack

let tracker: any DroneTracking = DroneTracker()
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
  image veto initial registration.
- Tracking correlates patches from the last observation and reprojects
  fixed landmarks from nearby views. It refines three poses and shared
  depths in a sliding window. The immutable spin supplies metric scale and
  closes loops. Unanchored motion spends a bounded drift allowance. Re-lock
  requires registration against the spin again.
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
