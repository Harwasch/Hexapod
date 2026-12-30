# Simulated scan

Run from the monorepo root on Linux with the shared Swift build wrapper.

```bash
C=$HOME/.cache/drone-scan/bin/compile
O=$HOME/.cache/drone-scan/out/b
"$C" swift run --package-path tools/drone/sim --jobs 2 --disable-sandbox \
  --scratch-path "$PWD/.swift-scratch/sim" -c release ScanSim "$O" 40 0 --faults
"$C" python3 tools/drone/sim/replay.py "$O" --video 1
```

The arguments after the output directory are count and first index. Home is index
modulo eight, seed is index plus one. Add `--trace` for phase transitions. Batch
results go to `results-<first>.json`, with a checkpoint after each run. Indices
0–7 also record poses. Replay uses Pillow, Ubuntu fonts and Playwright's FFmpeg
to create PNGs and one time-compressed VP8 WebM, silently and offline.

## Integration

- Add the `DroneSimulated` product of DroneKit. Create
  `let world = SimulatedWorld(home: 1, seed: 2)`, then use `world.spinScan()`,
  `world.space`, and `SimulatedWorld.profile`. The lens is normalised, pixel
  centres are at half-integers. A spin picture is 480 × 270 and its depth
  96 × 54. The two grids share the same field of view.
- `world.render(camera: pose, time: t)` returns a picture/depth pair.
  `SimulatedWorld.pose(at:yaw:pitch:)` uses clockwise yaw and positive pitch up.
  Pass `rgb: false` for tracking. Pass `world.depth(camera:time:)` to a
  noise model when pictures are unnecessary. Sky has depth zero.
- `SimulatedDrone(world: world, clock: .realTime)` implements Drone. Subscribe
  to `await drone.frames()` for decoded colour and `await drone.connect()` for
  link and telemetry. Only simulation exposes truth. On the default virtual
  clock call `await drone.advance()` once per 50 ms tick. For tracker integration
  replace `state.estimate()` and the noise model with `track` and `takeDepth`
  on each **new** delayed `state.video?.picture().picture`. Keep truth for scoring.
- Import `DroneExplore` and instantiate `DroneExplorer()`. Call the protocol
  methods in Runner.swift order, including the guard on every tick. The optional
  `await explorer.returnSeconds` supplies the guard's detour budget. The explorer
  uses a new spin map for each battery and restores angular coverage and completed
  viewpoints only for matching launch and space. A valid take-off requires depth
  evidence down to the pad, so include a downward-facing keyframe.

## Measurement

Reachability is estimated independently of the explorer. Flood-fill 40 cm steps
from hover, checking the entire sweep against the solid boxes and space bounds.
Divide every face into equal-area patches no wider than 20 cm. Count a patch in
the denominator when two reachable positions see its centre with unobstructed
rays separated by at least 15°, at 0.35–5 m range and incidence cosine above
0.15. Weight by square metres. Score with the same geometry at 4 Hz through the
actual camera frustum. Only drone views count. Sampling is an approximation,
especially at thin occluders and grazing angles.

The simulated tracker has about 100–160 ms of picture lag, smooth position and
heading errors, 2.5% depth noise, 10% dropout and a 5 m depth cutoff. Step
timings include depth synthesis on mapping ticks, explorer and guard. RSS is
the high-water mark of the entire process including simulator and evaluator.
Minimum gap is sampled at 100 Hz, with continuous segment contact checks for
the axis-aligned airframe. Floor support is excluded during lift and landing.
A landing needs ground truth on the ground after actual take-off. The seven
fault runs are separate safety cases. Neither those results nor noisy estimated
poses establish real flight safety or unlock the bench gate.
