# Simulated survey

Run at the repository root. Keep queued runs short and give each series its own output folder.

```bash
export HEAVY_CPUS=4
C=$HOME/.cache/drone-scan/bin/compile
O=$HOME/.cache/drone-scan/out/g
"$C" swift build --package-path tools/drone/sim --jobs 2 --disable-sandbox \
  --scratch-path "$PWD/.swift-scratch/sim" -c release
B=.swift-scratch/sim/release/ScanSim
"$C" "$B" "$O/homes" 8 0
"$C" "$B" "$O/mixed" 4 0 --mixed
"$C" "$B" "$O/faults" 0 0 --faults
"$C" "$B" "$O/sections" 1 0 --mixed --batteries 2
"$C" python3 tools/drone/sim/replay.py "$O/homes"
"$C" python3 tools/drone/sim/replay.py "$O/mixed"
```

The two numbers are count and first index. Seed is index plus one.
The original series cycles through eight homes including the garden.
`--mixed` cycles through factory, property, barn and courtyard. The factory
is 110 × 66 m. The property is two acres on a 3.2% grade. Use `--trace`
for launch, phase changes and missed surface area.

Each series writes `results-<first>.json` after each landing or refusal.
`--batteries N` keeps a cumulative surface score for each seed. The two
large sites have multiple launch spots. An open doorway also lets the
simulated person offer a pad on the other side for the second battery. Each battery uses fresh ground
evidence, a separate guard and a new simulated person confirmation.
The runner never credits a refused launch or a fault that was not injected.
Check landing error separately. A protected or emergency landing away from
launch fails the normal homecoming target.

The first cycle records `run-<world>.json` for replay. Replay uses Pillow,
Ubuntu fonts and Playwright's FFmpeg. The still combines the final path
with a camera highlight. The silent video uses recorded camera poses
sampled every 0.7 s with intermediate poses rendered at 0.35 s intervals
and replayed at 24 Hz. Choose individual worlds with
`--only 8 --only 10` and video with `--video 8 --video 10`.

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
  tracker evaluation replace `state.estimate()` and NoiseModel with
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
- DroneExplore's `LaunchPlan(mission:profile:sightRadius:visible:)` assigns
  provisional stations to confirmed launches within sight and battery.
  Supply an independent line-of-sight check. Review `unserved` before
  staging. In flight the explorer chooses views from the measured map,
  bills detours and sends a ReturnBudget with each wish. Pass that budget
  to the guard on every tick, including takeoff. Keep supervising after a
  landing request until touchdown is confirmed.
- DepthView may carry texture, pole positions and independent positive
  clear ranges. Absent or invalid evidence never opens a cell. New
  clear-range evidence needs agreement after at least 18 cm of movement.
  Fine 16 cm cells collapse into 64 cm clear blocks only when every child
  is free. Mixed 2.56 m tiles page to temporary storage. Occupancy is
  rebuilt from observations after a battery swap. Only sightings and
  completed viewpoints may be restored from the local checkpoint.

## What the numbers mean

Reachability uses a separate 40 cm truth lattice with swept collision checks.
Divide every face into patches no wider than 20 cm along its horizontal
or vertical axes. Count a patch when reachable camera positions see its
centre with unobstructed rays separated by at least 15°, at 0.35–5 m range
and incidence cosine above 0.15. Weight by square metres. Score through the
actual camera frustum at 4 Hz. Only drone views count. The four new sites
use a spatial index and the same angular, distance and incidence tests.
The slope contributes its inclined surface area. The 80 m wire is scored
separately by length and included in contact checks. Thin occluders and
grazing angles remain sampling approximations.

The simulated tracker has about 100–160 ms picture lag, smooth position
and heading errors, 2.5% depth noise, 10% dropout and a 5 m optical depth
cutoff. A distant visible return below 25 m can supply a conservative
range bound. Open sky cannot. Glare increases dropout. The model does
not establish that a real camera can recover these bounds. Timing includes
depth synthesis on mapping ticks, explorer and guard. Peak RSS covers the
whole process, including truth geometry and the independent surface scorer.
Minimum gap is sampled at 100 Hz, with continuous segment contact checks
for the axis-aligned airframe. Ground support is excluded during lift and
landing. Simulation cannot establish real flight safety or unlock bench
requirements.
