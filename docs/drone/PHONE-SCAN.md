# Opening phone scan · second design review

## The simulated starts were too kind

At `10bcb90d0`, [both loops](../../tools/drone/e2e/Sources/Sortie/World.swift) give the explorer
[12 mm plus 1 mm/s](../../apps/ios/Modules/DroneKit/Sources/Simulated/Spin.swift) for sweep and low
views, 60 mm for ranch walking views. [SpinCapture](../../apps/ios/App/Drone/Spin.swift) left
`positionBound` nil. [Survey.observe](../../apps/ios/Modules/DroneExplore/Sources/DroneExplore/Volume.swift)
skipped every ray. Mesh samples close cells but prove neither air nor pad support.

[Swift replay](../../tools/drone/phone-scan/LaunchMap.swift), seeds 1–18, home layout seed modulo 8.
**Clear shafts / free 16 cm cells in the shaft**, using the factory audit’s 1.32 m sweep and
8 cm margin. Exclude cells admitted solely by the pad exception.

| Site    | Simulator | Only bound removed | Checked | Views registered |
| ------- | --------- | ------------------ | ------- | ---------------- |
| Homes   | 18 / 2592 | 0 / 0              | 0 / 0   | 8                |
| Factory | 18 / 3240 | 0 / 0              | 0 / 0   | 1                |
| Ranch   | 18 / 2592 | 0 / 0              | 0 / 0   | 0                |

Removing 2,988 bounds cost **54/54 shafts** and 144 free cells in **each** home.
Only homes 4–6, 9–11, 16 and 18 registered a view. The earlier audit recorded just
one factory and 15 ranch lifts from 36 clear shafts. Twelve factory scans peaked at 12–19 landmarks.

[Both loops](../../tools/drone/e2e/Sources/Sortie/MeasuredSpin.swift) now support
[batch](../../tools/drone/e2e/batch.py) `--phone-scan measured`, recorded separately from
`legacy` (default). Keep timestamps, simulated yaw drift, translation (3 mm + 0.7 mm/s
horizontal, up to 30% of that vertically), mesh, outline and surveyed pad. Replay fixed views
through SpinCapture at 96 × 54, trust positive depth, drop synthetic clear ranges and walking
pairs. Add downward placement at 2.05 m. Only capture data enters registration. Preserve nil.
These assumptions still need device validation.

## Sensitivity across 54 launch maps

[1,458 maps](../../tools/drone/phone-scan/Sensitivity.swift). Give every view the same bound.
Original and recorder keep reported poses, so small labels can understate drift. Recorder uses checked inputs with 2% depth sigma.
Shifted uses original inputs, removes simulated pose errors, then translates each view and
its mesh samples by exactly the bound along its drift direction. Keep the pad fixed.
Each pair is **clear shafts / all free cells**. Last columns count free centres strictly inside
true objects and free cubes overlapping them by positive volume, including the sloped floor.

|  cm |       Original |     Recorder |        Shifted | Shifted inside | Shifted overlap |
| --: | -------------: | -----------: | -------------: | -------------: | --------------: |
|   0 | 54 / 2,999,456 | 54 / 851,911 | 54 / 2,996,936 |            275 |           2,236 |
|   1 | 54 / 2,985,191 | 54 / 845,371 | 54 / 2,983,661 |            257 |           2,052 |
|   2 | 54 / 2,969,192 | 54 / 839,232 | 51 / 2,970,029 |            245 |           1,927 |
|   3 | 54 / 2,958,188 | 54 / 834,142 | 45 / 2,959,116 |            213 |           1,857 |
|   4 | 54 / 2,946,921 | 54 / 830,171 | 36 / 2,946,707 |            205 |           1,905 |
|   5 | 54 / 2,934,025 | 37 / 826,242 | 33 / 2,933,770 |            187 |           1,954 |
|   6 | 54 / 2,921,624 |  0 / 819,498 | 30 / 2,922,063 |            196 |           2,019 |
|   8 | 54 / 2,893,019 |  0 / 806,417 | 10 / 2,889,927 |            186 |           2,112 |
|  10 | 18 / 2,859,186 |  0 / 790,695 |  7 / 2,854,358 |            176 |           2,169 |

**Target 1 cm** for these translations. At 2 cm factory 8 and ranch 3 and 8 fail despite
an unchanged count of 8,424 free shaft cells. Pad support matters. Recorder loses every shaft at 6 cm. No free shaft
cube intersects an object. **No bound passes the whole map.** Even perfect poses leave
59/208/8 centres inside home/factory/ranch objects. Recorder at 4 cm still has 14.
Require whole-cell coverage after lateral ray uncertainty and close disputed edges before voting.

## Current registration

[SpinRegistration](../../apps/ios/App/Drone/SpinRegistration.swift) needs 24 mutual appearance
matches in five of twelve regions in both view and placement. Each 3D radius includes two
depth sigmas and a pixel diagonal at the far end. Reject separation beyond their sum.
For rigid, correct matches, RMS B of separation **plus** both radii bounds RMS point correction.
Translation at the centroid and rotation add in mean square. With L² the lower bound on mean
squared distance to any centroid axis and R the farthest lever arm, Cauchy–Schwarz gives
**B √(1 + R²/L²)**. Weak or inconsistent evidence leaves nil. A textured floor pair
(50 cm step, 1 cm slip) earned 1.25 m and 0 → 10 free cells.

## Proposed joint fit, before building picture-only capture

**Attack tests first.** Uniform scale preserves pixels. Require an independent metric check.
Slide one pose or a segment and test held-out tracks. Mirror and glass door need exclusions.
Leave a blank wall unknown. A passing person invalidates moving regions until a static rescan.

Keep native luma patches, intrinsics, time, gravity and poses through placement. Restart on
tracking reset. Jointly fit translations, yaw and shared points relative to placement.
Bridge tilts with overlapping views. Close the turn by matching tracks, never forcing equal
poses. Add confident depth across the overlap using depth-to-depth or mesh residuals.
Count each fused patch once. One plane leaves sliding along it unresolved.

[Forecast in cm](../../tools/drone/phone-scan/precision.py) for an outward 0.5 m circle,
25 views 15° apart ending at placement. Home has 16 new tracks per sector at 1.6/2.4 m,
factory five at 2.9 m, each seen in three adjacent views. Assume independent sigmas of
0.5 px/axis, 1 cm/axis and 0.2° per half-second ARKit increment, 2% axial depth per patch.
A [VIO benchmark](https://www.mdpi.com/1424-8220/22/24/9873) found about 2 cm/s relative
drift. That statistic cannot establish per-axis noise or the simulator's drift law.
Eliminate point variables, invert pose information. Worst view’s largest-axis 3σ plus
3σ yaw at 3 m, loop closed unless indicated. Optimistic, no simultaneous guarantee.

| Scene            |    96 |   256 |   480 | 1920 open → closed | Closed translation alone |
| ---------------- | ----: | ----: | ----: | -----------------: | -----------------------: |
| Home pictures    | 15.58 | 12.15 | 10.31 |       12.55 → 6.54 |                     4.76 |
| Home + depth     | 10.19 |  5.89 |  3.94 |        6.00 → 1.81 |                     1.01 |
| Factory pictures | 19.93 | 16.55 | 13.60 |       20.69 → 8.59 |                     5.07 |
| Factory + depth  | 15.02 | 11.87 |  9.85 |       16.96 → 6.21 |                     3.93 |

Focals are 52.8, 188.5, 353.5 and 1414 px. Read actual calibration and dimensions.
[CaptureCamera](../../apps/ios/App/Support/CaptureCamera.swift) may request 4K or fall back.
In the 1920 × 1440 case, [SpinRecorder](../../apps/ios/App/Drone/Apple/SpinRecorder.swift)
keeps only 256 × 192 luma beside depth, losing 7.5× angular sampling. Stereo bins to 480.
Doubling ARKit sigmas gives 11.24/1.84 cm home and 14.00/8.73 factory at native resolution.

Hold out whole tracks, sectors and depth patches. Bound the largest camera and endpoint
correction consistent with their intervals through placement. Reject weak geometry or failed
checks. Model ARKit/image correlation and drift in blocks. Add shared errors once, without
averaging. **If** held-out excess costs 1 cm, calibration 0.2%, scale 0.83% and extra LiDAR
bias 0.5%, the 3 m totals are **10.6/7.4 cm home, 12.7/11.8 factory**. Recompute at
the farthest ray. Unknown terms mean nil. Neither case earns 1 cm.

## Scale without a ruler

[BENCH](BENCH.md) records DJI’s **167 × 171 × 54 mm** with guards and transceiver.
The 5 mm hull allowance gives no size tolerance. For a square-on width at range Z,
p = 1414 × 0.171/Z. Exact model and continuous edges give zero sampling error. For ±e px
per edge, worst fractional range error is 2e/(p−2e). Entries give **% / cm at 3 m**.

| Z     |  px | Rounding only (½ px) |        1 px |         2 px |
| ----- | --: | -------------------: | ----------: | -----------: |
| 1 m   | 242 |          0.42 / 1.25 | 0.83 / 2.50 |  1.68 / 5.05 |
| 1.5 m | 161 |          0.62 / 1.87 | 1.26 / 3.77 |  2.54 / 7.63 |
| 2 m   | 121 |          0.83 / 2.50 | 1.68 / 5.05 | 3.42 / 10.27 |

At 3 m, 1 cm allows only 0.33% scale error, or ±0.40 px per edge at 1 m. A 1 mm
width error costs 0.59%. Check configuration, orientation, perspective and tolerance against
a calibrated 3D outline. One silhouette needs an independent reconstruction of the same points.
Try three placement pictures across 40 cm at 1 m. With 48/15 common tracks and two fixed
guard tips seen throughout, the local 3 m pose term drops from 6.81 to 3.27 cm at home and
7.76 to 4.30 in factory. With depth, 2.16 to 1.14 and 5.40 to 1.08. View-dependent silhouette
edges cannot serve as fixed tips.

[Eight ARKit traces](https://www.fpvlabs.ai/how-accurate-is-an-iphone-really) needed scale
factors 0.98–1.01 after alignment (1–2% costs 3–6 cm at 3 m). Cross-check inertial metres
against the close outline and calibrated LiDAR where present. Use static diffuse patches
at several ranges. One 2σ reading at 2% costs 12 cm at 3 m. Disjoint intervals veto scale.
Even combined, these sources have no demonstrated 1 cm guarantee.

Before leaving an independently cleared shaft, compare rise over the pad with [reported height](../../apps/ios/Modules/DroneKit/Sources/DroneKit/Neo2/Observations.swift)
after verifying datum and bias. Even ideal 10 cm quantisation at
1.32 m costs ±3.8% (11.4 cm at 3 m), double for two rounded readings. Gross-error veto only.

## Shortest motion and one map

Turn at arm’s length, finishing at the starting view. A stationary optical centre gives no
parallax. Measure transverse movement from the fit. At 0.5 m radius the chord b is
sin(half angle) metres. Keep overlapping frames every 10° in place of one per 15° sector.
At 10°/20° the near/far chords are 8.7/17.4 cm, within the existing rotation limits.
For a central target, D = Z + 0.5(1−cos(half angle)). One disparity pixel costs D²/(fb).

| Range | 20° native / 480 | 20° extra per 1 mm slip / 0.2° yaw | 30° native |
| ----- | ---------------: | ---------------------------------: | ---------: |
| 1 m   |   0.41 / 1.65 cm |                     0.58 / 2.04 cm |    0.28 cm |
| 2 m   |   1.64 / 6.57 cm |                     1.16 / 8.10 cm |    1.11 cm |
| 3 m   |  3.68 / 14.74 cm |                    1.73 / 18.18 cm |    2.49 cm |

30° helps the joint fit but exceeds the existing stereo pair limit. Turn first, tilting
through floor and overhead views. At 1 px, only the 1 m case beats 1 cm on the 20° chord before pose
error. For 1 cm at 2/3 m need 28/64 cm transverse motion. If short, use the placement pass
at a fixed heading, extending only as needed. Ask for removable texture on blank walls.

Use `165ab6ec4` two-baseline agreement, reverse checks and edge warnings. Both phones emit
`SpinScan.Keyframe` with `DepthView`. Make depth, confidence and mesh optional at capture.
Fit bounded floor and wall patches only to repeated measurements. Require support under
the pad and footprint. Planes never clear air. Keep erosion, independent clear-range witnesses,
pad and sweep checks. LiDAR adds evidence. Conflicts close the nearer possible obstacle and
stop clearing behind it. Carry warnings into spin. Keep unproved cells closed.

**Closer.** The earlier THIN simulation (`ded6082d5`) blocked a 35 mm leg in 80/80 trials at 0.5 m,
70/80 at 1 m and 38/80 at 2 m. Cue a close pass where safe. For pictures, fitting one
13 px patch across a face at f = 353.5 requires Z ≤ fw/13. This tests footprint only.

| Width       | Patch limit | At 0.5 m, native / 480 px | Seen / ranged in 336 trials |
| ----------- | ----------: | ------------------------: | --------------------------: |
| Leg 35 mm   |      0.95 m |                 99 / 24.7 |                     235 / 0 |
| Shelf 18 mm |      0.49 m |                 51 / 12.7 |                     223 / 0 |
| Cord 10 mm  |      0.27 m |                  28 / 7.1 |                     223 / 0 |
| Cord 8 mm   |      0.22 m |                  23 / 5.7 |                     223 / 0 |

[Optical probe](../../tools/drone/phone-scan/closer.sh) uses THIN blur/noise, eight offsets,
three contrasts, three frames across 12/24 cm (vertical for shelf) at 0.4, 0.5, 0.8, 1, 2,
3 m plus 12 cm at 0.20/0.25 m. For 1 cm per tracker pixel, 12/24 cm spans reach
0.65/0.92 m before pose error.
Known-location contrast ≥9 twice counts as seen. New stereo must hit the object inside its
16 cm cube. Textured board 25/112, all at 2–3 m. Empty false hits 0/112. Even the near
control failed. No tested pass reliably ranged these objects. Keep exclusions.

## Suggested exclusions

1. Show the clearest picture with likely windows, glass doors, mirrors, cords, lamps and thin legs outlined.
2. Ask once per linked object, e.g. “Glass here?” with Yes / No.
3. Yes locks the exclusion. Unanswered stays closed. No only withdraws that suggestion.
4. Allow manual taps in two pictures or a whole doorway or strip through all heights.
5. Show closed air and prompt for a closer view where location is uncertain.

Use existing [guide](MISSIONS.md) pictures, up to four per call. Budget up to two calls and
$0.10 including retries from the server’s 20 calls and $1. Validate image IDs and coordinates.
Enclose both taps’ ray intersection with uncertainty, widening to a strip if ill-conditioned.
Check persistent exclusions before pad, atlas and free lookups, even after resume. Rays never erase them.

Blindly annotate synthetic and openly licensed rooms only. Hold out entire rooms, include empty
negatives. Match one-to-one per class at ≥0.5 mask IoU or ≥80% mutual line coverage within
three native pixels for cords. Report found/actual, missed and invented per picture and per
room after linking, with room-level confidence intervals and cost. No user pictures. Unmeasured
suggestions are assistance only. Unrecognised glass and thin objects remain a limit.

## Pad advice

Following the advice still failed 12/18 factory scans. The supplied run counted 108 right
and 28 left, often reversing after two left steps, with 7/12 ending in “Move pad”.
Before any step, project measured distinctive patches into both sides’ candidate pictures
and the low launch camera. Discount occlusions, repeats, uncertainty and poor spread.
Rank by worst supported view. Commit to one direction. With missing evidence preview both
sides by phone. If even optimistic nearby support fails, say “Move pad” immediately and
highlight the best observed level patch and heading facing texture with a measured shaft.
Do not invent a destination.

Keep [Pad](../../apps/ios/Modules/DroneTrack/Sources/CTracking/Pad.hpp) at 24 landmarks
in five regions in each of three agreeing views spanning ≥35 cm, pose bound ≤5 cm and
range sigma ≤3%. Stereo’s common term alone is ≥4.5%. It cannot qualify directly.
Check the existing survey fallback separately or prove independent joint landmark precision.
A clear shaft alone never grants launch.

| Ready seed | Next evidence to seek                                                                                                                        |
| ---------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| 1          | 72 on-pad attempts missed the 1.92–2.08 m layer. Film opposite high obliques across the full expanded shaft (83 cm half-width in one trace). |
| 7          | 71/98 live pictures covered only four regions. Face texture in a fifth, repeat low views and cover that same high layer.                     |
| 8          | All 100 offsets were 7.54–11.82 cm. Re-establish placement close to stable corners and move the pad if the bias persists.                    |
| 9          | 90/99 covered four regions. Turn toward distributed detail and re-centre the pad (4.575 cm off).                                             |
| 17         | All 57 requests missed the 4 cm gate at 4.201–4.964 cm. Re-seat, retap close and repeat the placement pass.                                  |

## Reproduce

Linux CPU with Swift 6.2, clang++ and both referenced git objects. For the cloud map table,
run the first command directly on four CPUs, including `PHONE_SENSITIVITY=1` and omitting
the local queue wrapper. Last line selects the optional simulated base rerun in a fresh folder.

```sh
PHONE_SENSITIVITY=1 HEAVY_CPUS=4 ~/.cache/drone-scan/bin/compile timeout 870 bash tools/drone/phone-scan/run.sh
OPENBLAS_NUM_THREADS=1 uv run --no-project --with numpy python tools/drone/phone-scan/precision.py
python3 tools/drone/e2e/batch.py "$OUT/measured" homes:1-18 factory:1-18 ranch:1-18 --phone-scan measured --jobs 4
```
