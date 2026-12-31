# Simulated survey

## Portable shards

Run from the checkout root in a Linux Swift 6.2 container. The batch uses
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

### Local reference flights

Use these single-battery observations as diagnostics. Expect a failing
summary at the current coverage levels. A successful shard process
means that it produced measurements. RSS includes scoring and replay data.

| Site    | Seed | Coarse |  Close | Home error | Mean / p95 step |   Peak RSS |
| ------- | ---: | -----: | -----: | ---------: | --------------: | ---------: |
| Factory |    1 | 31.33% | 10.57% |    0.024 m |  0.88 / 4.49 ms | 271284 KiB |
| Ranch   |    2 | 22.41% |  0.49% |    0.026 m |  1.61 / 8.32 ms | 194736 KiB |

Both landed without contact. The factory met its first-pass goal on
that seed. The ranch did not. Its 284 m of travel produced 1,813 m²
of new two-view coverage, about 6.4 m² per metre. At that yield, 50%
would require about 634 m, or 1.10 m/s for the entire usable 576 s.
The camera frequently lost useful texture when pointing down. These
are measured planning and observation losses. They do not establish
a physical limit. No 90% multibattery result is established.

The small-site check scored 88.56% in the yard (seed 8) and 84.55% in
the studio (seed 9) on the earlier all-face measure. Both landed within
5 cm without contact. These are regressions against 92.46% and 94.32%
from before the guard revision. The current guard needs a wider stopping
envelope. At the pad, the camera did not establish a discretionary landing
across that full footprint and the flights used the reserve-triggered
landing. Keep those misses visible in the summary.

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
"$B" pilot 2 0 --mixed --trace
"$B" stress 2 0 --mixed --tracker-stress
"$B" faults 0 0 --faults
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

The synthetic tracker observes delayed frames with smooth bias. On long
strips its error grows with range from launch, weak texture and glare.
It assumes continued visual tracking. The optional stress case loses
camera lock beyond 3 m horizontally, as seen on C’s early site routes.
Neither is a replay of the production tracker. Stereo uses a 96 × 54
grid of simulated feature matches, a 0.75-pixel disparity uncertainty
at 4K and 15 mm baseline error. It needs a previously observed surface
and transverse travel. The extended handheld sweep adds paired baselines
before takeoff. The strip map requires two positions at least 38 cm apart
and erodes every projected box by capture uncertainty. Sky alone supplies
no range. The original short-range model for smaller sites and pad checks
uses 2.5% noise, dropout and a 5 m direct range. Timing includes
depth synthesis on mapping ticks, explorer and guard. Peak RSS covers the
whole process, including truth geometry and the independent surface scorer.
Minimum gap is sampled at 100 Hz, with continuous segment contact checks
for the axis-aligned airframe. Ground support is excluded during lift and
landing. Simulation cannot establish real flight safety or unlock bench
requirements.
