# Thin obstacles in the opening scan

**In this simulation both distance checks missed even dark 8 mm cords at 2–3 m, 10 mm cords at 3 m
and every clear or mirrored pane in the see-through or reflected-wall case.**

The reviewer's `~/.cache/drone-scan/out/review/depth-x/{e2e.cpp,attack.log}` tested the drone's 480 × 270 view.
Its pale 35 mm pole and 8 mm cord each left 20/20 cells free and allowed 91/91 sweeps at 8 cm margin.
This experiment asks whether the earlier phone scan can protect one such cell.

## What the app actually accepts

At `1ebfa8a8c` a phone without LiDAR cannot complete the drone spin. There is no picture-only launch map.
[ARCameraView](../../apps/ios/App/ARCameraView.swift) requires scene depth. [Apple](https://developer.apple.com/documentation/arkit/arconfiguration/framesemantics-swift.struct/scenedepth)
limits that feature to LiDAR hardware. [SpinRecorder](../../apps/ios/App/Drone/Apple/SpinRecorder.swift)
requires depth and confidence, including at placement. [SpinCapture](../../apps/ios/App/Drone/Spin.swift)
rejects missing depth and [SpinRoom](../../apps/ios/App/Drone/Spin.swift) requires a room mesh.
Moving sideways at one heading still saves at most one drone keyframe in that 15° sector.
All 6,720 picture-only inputs for the seven objects were rejected. **The sensor-optional requirement is unmet.**

There is a second break. SpinCapture leaves `positionBound` unset. [Survey.observe](../../apps/ios/Modules/DroneExplore/Sources/DroneExplore/Volume.swift)
returns before counting a single ray, even during the spin. A valid one-metre depth plane produced **unknown**
in the test cell with a bare room shell. Supplying a 1 cm position bound to a live control observation produced **solid**.
The [explorer](../../apps/ios/Modules/DroneExplore/Sources/DroneExplore/Explorer.swift) still loads mesh vertices and triangle samples.
[MeshScan](../../apps/ios/App/MeshScan.swift) uses Apple's mesh anchors. Only a device can tell us what survives that step.

## What the simulation saw

Each five-digit group runs from wall colour through 5, 10, 20 levels darker to dark (165 below white). Left of / is even light,
right is side light. Each digit counts eight lateral and vertical offsets. **8 seen, 1–7 sometimes, 0 never**.
These 2,240 trials reuse offsets across one laser spacing. They do not give independent odds. Each trial scores the same 16 cm cube
centred on the obstruction, never a hit somewhere else on a long pole. A hit says nothing about the remaining length.
For example, 55543/44431 means the dark pole blocked 3/8 times in even light and 1/8 in side light.

| Object mm | m   | Picture edge | Stereo      | Depth       | Blocked     |
| --------- | --- | ------------ | ----------- | ----------- | ----------- |
| Pole 35   | 0.5 | 00888/55888  | 00000/00000 | 88888/88888 | 88888/88888 |
| Pole 35   | 1   | 00888/22888  | 00000/00000 | 77777/77777 | 77777/77777 |
| Pole 35   | 2   | 00888/32888  | 00000/00000 | 55555/55555 | 55543/44431 |
| Pole 35   | 3   | 00888/55888  | 00000/00000 | 33333/33333 | 33221/11131 |
| Leg 35    | 0.5 | 00888/55888  | 00000/00000 | 88888/88888 | 88888/88888 |
| Leg 35    | 1   | 00888/22888  | 00000/00000 | 77777/77777 | 77777/77777 |
| Leg 35    | 2   | 00888/32888  | 00000/00000 | 55555/55555 | 55543/44431 |
| Leg 35    | 3   | 00888/55888  | 00000/00000 | 33333/33333 | 33221/11131 |
| Cord 10   | 0.5 | 00888/00888  | 00000/00000 | 66666/66666 | 66653/66652 |
| Cord 10   | 1   | 00888/00888  | 00000/00000 | 22222/22222 | 22211/22221 |
| Cord 10   | 2   | 00888/00888  | 00000/00000 | 22222/22222 | 22200/12210 |
| Cord 10   | 3   | 00888/00888  | 00000/00000 | 00000/00000 | 00000/00000 |
| Cord 8    | 0.5 | 00888/00888  | 00000/00000 | 55555/55555 | 55542/55541 |
| Cord 8    | 1   | 00888/00888  | 00000/00000 | 22222/22222 | 22211/22221 |
| Cord 8    | 2   | 00888/00788  | 00000/00000 | 00000/00000 | 00000/00000 |
| Cord 8    | 3   | 00888/00888  | 00000/00000 | 00000/00000 | 00000/00000 |
| Shelf 18  | 0.5 | 00888/00888  | 00000/00000 | 88888/88888 | 88876/88876 |
| Shelf 18  | 1   | 00888/00888  | 00000/00000 | 44444/44444 | 44422/44422 |
| Shelf 18  | 2   | 00888/00888  | 00000/00000 | 22222/22222 | 22211/22211 |
| Shelf 18  | 3   | 00888/00888  | 00000/00000 | 22222/22222 | 22211/22211 |
| Glass     | 0.5 | —            | 00000/00000 | 00000/00000 | 00000/00000 |
| Glass     | 1   | —            | 00000/00000 | 00000/00000 | 00000/00000 |
| Glass     | 2   | —            | 00000/00000 | 00000/00000 | 00000/00000 |
| Glass     | 3   | —            | 00000/00000 | 00000/00000 | 00000/00000 |
| Mirror    | 0.5 | —            | 00000/00000 | 00000/00000 | 00000/00000 |
| Mirror    | 1   | —            | 00000/00000 | 00000/00000 | 00000/00000 |
| Mirror    | 2   | —            | 00000/00000 | 00000/00000 | 00000/00000 |
| Mirror    | 3   | —            | 00000/00000 | 00000/00000 | 00000/00000 |

- **Picture edge** is a diagnostic at the known location in the sharp image. Compare 17 samples along 48 mm of
  centreline against the two flanks 5 mm outside the edges. Count a difference of ≥9 grey levels from either
  flank in at least two views. No comparable centre stripe on a pane. This test knows where to look.
- **Stereo** counts a published depth on a ray through the object landing in the cube. This separate experiment
  feeds the same views to the project's [DroneTrack matcher](../../apps/ios/Modules/DroneTrack/Sources/CTracking/Stereo.hpp).
  It gets perturbed poses and no sensor depth. The app never runs it on the spin.
  None of the 2,240 trials returned the target in that cell, even with a visible edge.
- **Depth** counts at least one simulated return in the cube after confidence 1–2 and range 0.15–10 m.
  **Blocked** asks whether the real launch map marks it solid with a substitute mesh. Apple's [fusion](https://developer.apple.com/videos/play/wwdc2020/10611/)
  and [meshing](https://developer.apple.com/documentation/arkit/arworldtrackingconfiguration/scenereconstruction) are unavailable on Linux.
  We use the app's [AreaMesh](../../apps/ios/App/Support/AreaMesh.swift) preview triangulator as a proxy only.
  It samples every fifth pixel here and rejects triangles across large jumps. No fixture appears in the supplied shell.

**Controls.** Stereo published depth in 32/32 empty trials and found a 40 cm textured board in 16/32.
The empty wall produced zero false depth or mesh hits in the cube. Board depth passed 32/32.
**The mesh control failed at 29/32**, missing three centre cells at 3 m. Sparse confidence and fifth-pixel
sampling can discard real hits. Treat Blocked as a stress test of that substitute, never an Apple success rate.
The report saves results and exits nonzero on this failure. The 32/32 threshold stands.

## How the pictures and distances were made

- [CaptureCamera](../../apps/ios/App/Support/CaptureCamera.swift) can fall back from 4K. Use the matching 4:3
  1920 × 1440 format, centred 1414 px focal length and 1/250 s shutter from [CaptureMotion](../../apps/ios/Modules/Capture/Sources/Capture/CaptureMotion.swift).
  Use only three target-facing sectors of 24, yaw −6°, 1°, 16°, 0.4 s apart, translating 8 cm per step.
  Assume normal tracking, perfect calibration and rotation, repeating lateral error −0.8…+0.8 mm.
  Shift each path through eight equal fractions of a beam spacing horizontally and permute the vertical fractions.
  Distances are perpendicular to the target plane. A 6 × 6 × 3 m shell supplies the other boundaries.
- Front silhouettes only. Vertical pole and hanging cords span 3 m, leg 74 cm. Camera at 1.2 m or 40 cm for the leg,
  plus the offset. The 90 cm wide shelf projects 28 cm. Other backgrounds lie 64 cm behind the test plane.
  Use a white strip of luma 210 with 33 mm printed texture outside the central 48 × 60 cm for registration.
  Assume side light darkens a displaced wall shadow by 32 levels, offset 4 cm right and down, with ±16 levels
  across vertical objects. No shadow on the pane tests. For 90 cm wide clear and mirrored doors test the failure
  where both image and range see a transmitted or virtual background. Vary apparent tint, omit frame and glare.
  A miss here is built into the optical assumption. [Apple warns about reflective or absorbing surfaces](https://developer.apple.com/documentation/arkit/ardepthdata/confidencemap).
- Assumed phone processing in 8-bit luma. Integrate edge coverage with 0.9 px Gaussian blur, three shutter samples
  at 0.2 m/s sideways and 10°/s counter-rotation, then add 45% of the difference from a 1.5 px blur.
  Add Gaussian noise with variance 2.25 + 0.032 × luma, clipped to byte range. [Shot and read noise](https://arxiv.org/pdf/1811.11127)
  motivate the form only. No measured Apple sharpening, time filtering, rolling shutter or codec. Match SpinRecorder's
  centre subsampling. Integrate 4 × 4 pixels for [DroneTrack's 480 px limit](../../apps/ios/Modules/DroneTrack/Sources/CTracking/Features.hpp),
  dividing noise deviation by four. Use 64 × 36 matches, 0.01 spin uncertainty, no extra telemetry noise.
- [iPhone 13 Pro static plate, §3.2 and table 1](https://www.mdpi.com/1424-8220/23/18/7832) gives 256 × 192 ARKit output,
  centre standard deviation 0.3 mm at 40 cm and 0.9 mm at 1 m across 300 readings. Edges varied more.
  Interpolate those deviations, extrapolate as 0.9 × distance² mm above 1 m. Assume independent Gaussian error,
  no bias. The [app's 2% allowance](../../apps/ios/App/Drone/Apple/Services.swift) is separate from simulated noise.
- [A near-infrared photograph of an iPhone 12 Pro](https://www.mdpi.com/2072-4292/14/17/4157) shows 24 × 24 spots.
  Assume the same regular grid over the whole frame, square 8 milliradian footprints, majority of 25 sub-rays,
  equal infrared reflectivity on all opaque paint. Copy each range within ±2 depth pixels where luma differs by ≤12,
  confidence 2 at centre, 1 around it, 0 elsewhere. These settings are assumptions, including extrapolation to newer phones.

Changing just the assumed spot width from a point to 8 then 16 milliradians changed 8 mm cord hits
from 100 to 70 to 50 per 320 trials. Paint darkness affects our confidence mask, never the beam itself.

## Can later rays erase it?

A 35 mm pole at the centre of one cell and a ray 55 mm off centre leave 37.5 mm of actual clearance to that ray.
From one fixed pose 1.5 m away, send the same valid wall return at 2.14 m three times, ⅓ s apart,
with 2% relative error and 1 cm position bound. [Tiles.vote](../../apps/ios/Modules/DroneExplore/Sources/DroneExplore/Tiles.swift)
counts observations without comparing viewpoints. The trace is **solid → solid → solid → free**.
All 550 initially solid pole, leg and cord trials reopened. The other 730 went from unknown to free on ray one.
This tests occupancy alone. No flight commands were sent.

## What to do without a depth sensor

1. Let any phone record a short sideways pass and mark obstacles in two pictures. Require a checked scale and
   enough parallax to locate a mark. Cost is another pass, two taps per item and new support for starting without depth.
2. If location is uncertain, exclude the whole strip or doorway through all heights, expanded for position error
   and stopping distance. Keep exclusions independent of ray votes. Cost is lost coverage and sometimes no route.
3. Remove loose cords and block off glass or mirrors before scanning. This needs a walk-through. Slowing down costs
   battery and reduces travel after detection. It cannot reveal a hidden object. Optional depth can add exclusions.
   If clearance is unproved, finish that part by hand.

## Five minutes with a phone, no aircraft

In an empty mock room, tape an 8 mm white cord and 35 mm dowel 64 cm ahead of white card beside a ruler.
Use one minute to mark 0.5, 1, 2 and 3 m. In two minutes film 16 cm sideways passes with and without a side lamp.
Use the last two minutes to inspect the originals and a local spin mesh at the marks, including an empty patch.
Without depth, note the refusal and use ordinary video. On a Pro save a local scan offline for
separate raw-depth, confidence and mesh checks. Check edge width, bright halos, flat-patch noise and each missing mark.
Only hardware can check exposure, actual spot pattern, reflective returns, pose error, Apple fusion and mesh survival.

Reproduce from the repository root with [the harness](../../tools/live/thin/run.sh).
It uses temporary copies of the Swift sources. The CSV and table go under `~/.cache/drone-scan/out/e/thin`.

```sh
HEAVY_CPUS=4 ~/.cache/drone-scan/bin/compile timeout 600 bash tools/live/thin/run.sh
```
