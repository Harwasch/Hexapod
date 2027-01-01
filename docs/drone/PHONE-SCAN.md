# Opening phone scan · Swift simulation

**No measured launch yet.** Both phone types captured distances in all 54 scenes.
Neither proved a complete shaft. Fixing the map also removed six simulated launches.
The tracker and the map have separate vetoes.

## Why the old starts worked

At `10bcb90d0` both loops supplied 12 mm + 1 mm/s pose bounds and 60 mm for ranch
walking pairs. The phone supplied nil. At `c291e4d46`, deleting those 2,988 stamps
took **54/54 clear shafts to zero**. Each home and ranch lost 144 free cells,
each factory 180. Direct matching to placement recovered 8/1/0 views and no shafts.

[Historical sensitivity](../../tools/drone/phone-scan/Sensitivity.swift), seeds 1–18
at each site, home layout seed modulo eight. Clear shafts / all free cells.
Original and recorder (2% depth sigma) keep reported poses. Shifted replaces drift
with a translation of exactly the stated length per exposure, including its mesh.
Last columns count true object interiors at cell centres and positive cube overlaps.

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

At 2 cm all 8,424 shaft cells remain. Factory 8 and ranch 3 and 8 fail. At 4 cm
the recorder still passes 54/54. All 18 shifted losses were **pad vetoes**. Floor
samples exceeded the fitted level by over 4 cm. No support column went missing.
[Trace](../../tools/drone/phone-scan/Diagnosis.swift) and geometry check found
no other object within a voxel plus possible displacement of the pad.

| At 4 cm | Pad peak veto          | Missing air | Solid in air |
| ------- | ---------------------- | ----------: | -----------: |
| Homes   | 3, 4, 8, 13, 17, 18    |           0 |            0 |
| Factory | 3, 4, 8, 9, 13, 17, 18 |           0 |            0 |
| Ranch   | 3, 4, 8, 13, 18        |           0 |            0 |

## Why perfect poses opened objects

Sampling every 10.4 cm credited the whole 16 cm cube. One granting ray per false
centre from the exposure that opened it. A skirt misses the true object. A hit
intersects it somewhere along the segment.

| Site    | Depth skirt | Range skirt | Depth hit | True objects                                     |
| ------- | ----------: | ----------: | --------: | ------------------------------------------------ |
| Homes   |          58 |           0 |         1 | Textile 43, oak 9, turf 5, light 1, plaster 1    |
| Factory |          14 |         185 |         9 | Machine 103 enamel base 15 and 104 stone top 193 |
| Ranch   |           0 |           0 |         8 | Enamel roof 15, frame 17 pixel 4242 throughout   |

Frame 40 supplied 137 range skirts at the machine top. Frame 38 supplied
39 depth skirts at textiles. The trace records seed, object, exposure, pixel
and cell for each witness.

[Survey.observe](../../apps/ios/Modules/DroneExplore/Sources/DroneExplore/Volume.swift)
now runs [CellProof](../../apps/ios/Modules/DroneExplore/Sources/DroneExplore/CellProof.swift)
in flight and at launch, for depth and paired ranges. Expand the cell by local
pose error. Require every projected pixel measured and its two-sigma lower depth
past the far face. Keep endpoint blocking and separate witnesses. Without any
shaft restriction **0/275** old centres pass on any exposure. This assumes resolved
surfaces. The coarse atlas takes phone obstacles only.

## What shaft-only costs

Phone free votes and the lifting exception stop at cells intersecting ±27.8 cm
horizontally, ±14 cm vertically plus calibrated rise. The guard expands its box
for pose error and drift. A wider request gets no waiver.

[Paired 60 s runs](../../tools/drone/phone-scan/cost.py), factory report stack
(guard `ee8df9467`, tracker `165ab6ec4`, explorer `f66b93ba7`, simulator `f302b3e0a`,
harness `96faa0081`, own walls, realistic readings, legacy scan). Only the shaft
restriction from `60e20f770` changes. Controls below were airborne at cutoff
without contact. Peak is horizontal distance from pad. Afterward **all six stayed
down**, 182 blocked ticks each, 10.30 s grounded cutoff, zero movement and coverage.

| Home | Before lift (s) | Peak (m) | Coarse / close (%) | Two-angle surface (%) |
| ---- | --------------: | -------: | -----------------: | --------------------: |
| 1    |            1.25 |    0.797 |      0.370 / 0.370 |                 2.749 |
| 2    |            1.25 |    0.187 |              0 / 0 |                     0 |
| 3    |            2.00 |    0.285 |              0 / 0 |                     0 |
| 4    |            1.25 |    0.369 |      0.619 / 0.619 |                     0 |
| 9    |            1.45 |    0.558 |              0 / 0 |                     0 |
| 10   |            1.25 |    0.381 |              0 / 0 |                     0 |

On default walls the `c291e4d46` control already lost all six to `noDraughtStop`.
With explorer `60e20f770` all six ended `blocked`. No post-launch comparison is possible.

## Measured walk

[Both loops](../../tools/drone/e2e/Sources/Sortie/MeasuredSpin.swift) use 480×270 luma,
1:6:1 horizontal blur, ±3 counts of noise, reported translation drift (3 mm +
0.7 mm/s horizontally) and yaw drift. Only `measured` gets 96×54 depth (1.2% noise,
5% dropout, 5 m limit). Drop fixture bounds, mesh and synthetic ranges. Use a
1.25 m inward half-circle, one tilt up and a 40 cm placement pass. Stop at blocked
segments. The simulator supplies pad and boundary. It renders no aircraft outline.

[Swift results](../../tools/drone/phone-scan/Walk.swift), 18 per row. Return counts
exclude the tap. All 1,714 views per mode lacked a verified shaft bound. Both modes
had zero ready trackers, clear shafts, free cells and overlaps. A zero error count
here has no positive safety evidence. Only depth home 4 fit six planes. Short
walks are incomplete attempts. Last columns show tracker readiness using fixture
bounds and clear shafts / free cells using the old spin with the new proof.

| Site    | Mean seconds (range) | Pictures | With depth | Old → walk ready |    Legacy | Perfect poses |
| ------- | -------------------- | -------: | ---------: | ---------------: | --------: | ------------: |
| Homes   | 12.61 (6–17.5)       |   34,283 |  2,111,356 |          18 → 12 |    0 / 76 |       0 / 416 |
| Factory | 17.5                 |   14,328 |  2,355,322 |            6 → 0 |   0 / 107 |       0 / 502 |
| Ranch   | 17.5                 |    1,621 |  2,438,753 |          18 → 18 | 0 / 2,354 |    18 / 2,592 |

Legacy and perfect had zero inside centres and overlapping cubes. The legacy
motion includes low views and different image noise. This is a protocol comparison.
Adding six level pictures while lowering to pad height (+3 s) recovered factory
1, 4, 7, 8, 9 and 17 with fixture bounds. With measured depth it recovered zero.
There is no evidence to ask for that extra movement.

In an independent render at each physical pose, **two of 50,232** stereo lower
endpoints went through the first surface. The worst excess was 1.07 m at home
and 0.46 m in the factory. Eight upper endpoints at each site fell short. Ranch
had neither error. These are nominal two-sigma intervals, never hard bounds.
The map rejects phone stereo alone for air and pad support even if future profiles
certify scale. Keep the returns for geometry, conflicts and planning.

## Error at the pad

Support uses the tap alone. Require returns well inside four quadrants of an
18–35 cm ring, consistent heights and three samples per column within 4 cm
including twice the depth sigma. A shared height shift cancels locally.
Room datum, high spots, warnings and mesh can veto.

[SpinFit](../../apps/ios/App/Drone/SpinFit.swift) fixes placement and alternates
shared depth-backed point and gravity-aligned translation/yaw fits. Include
loop matches and relative AR priors. Require 24 withheld matches in five regions
per link. Add [rigid correction envelopes](../../apps/ios/App/Drone/SpinRegistration.swift)
along verified paths, separately over the shaft and full map. Conflicts or weak
geometry leave nil. Four textured floor pictures gave 103–113 cm on the shaft
and 158–163 cm overall. The old 125 cm pair now opens zero cells.

Scale about pad A costs ε(P−A), or 1.25 cm at 1.51 m for 0.83%. Charge up to
1.76 m including boundary voxels. Yaw costs δθ × (P−camera), correlated with
translation. Focal and depth biases do not generally cancel. At 1 m off axis
0.2% focal error costs 2 mm before tap error. At 3 m a 0.5% range bias costs
1.5 cm along the ray. Shared terms never shrink with sample count.

[Forecast](../../tools/drone/phone-scan/precision.py) in cm, worst shaft corner,
largest-axis 3σ displacement including translation/yaw covariance. Ideal horizontal
25-view geometry, final pose fixed, 0.5 px/axis, AR increments 1 cm/axis and 0.2°
per half second, optional 2% depths. Follow 16 home tracks per sector at 1.6/2.4 m
or five factory tracks at 2.9 m into adjacent views. Turn closes a 0.5 m circle.
Last column adds four persistent pad patches to the 1.25 m walk. Excludes shared
biases, tilt, approach and outliers. No forecast confers permission.

| At f=264 px      | Turn | Walk 1 m | 1.25 m | 1.5 m | With four patches |
| ---------------- | ---: | -------: | -----: | ----: | ----------------: |
| Home pictures    | 5.38 |    11.45 |  11.77 | 12.14 |             10.20 |
| Home + depth     | 2.40 |     3.76 |   3.62 |  3.49 |              2.02 |
| Factory pictures | 7.82 |    13.70 |  14.02 | 14.37 |             10.84 |
| Factory + depth  | 6.53 |     8.91 |   8.55 |  8.22 |              2.99 |

At native f=1414 (1920×1440), the same last column is 9.41/0.75/9.45/1.25 cm.
Read actual intrinsics. The phone adapter currently samples 480-wide luma and
optional aligned scene depth, e.g. 256×192. A longer chord helps depth, while
losing loop closure costs pose accuracy. Do not use forecast values as bounds.

## Scale and stereo

[BENCH](BENCH.md) records DJI’s **167 × 171 × 54 mm** with guards and transceiver.
The 5 mm hull allowance gives no size tolerance. For a square-on width at range Z,
p = 1414 × 0.171/Z. Exact model and continuous edges give zero sampling error. For ±e px
per edge, worst fractional range error is 2e/(p−2e). Entries give **% / cm at 3 m**.

| Z     |  px | Rounding only (½ px) |        1 px |         2 px |
| ----- | --: | -------------------: | ----------: | -----------: |
| 1 m   | 242 |          0.42 / 1.25 | 0.83 / 2.50 |  1.68 / 5.05 |
| 1.5 m | 161 |          0.62 / 1.87 | 1.26 / 3.77 |  2.54 / 7.63 |
| 2 m   | 121 |          0.83 / 2.50 | 1.68 / 5.05 | 3.42 / 10.27 |

A 1 mm tolerance alone costs 0.59%. [ARKit traces](https://www.fpvlabs.ai/how-accurate-is-an-iphone-really)
needed factors 0.98–1.01. Check against calibrated depth or a complete profile
outline. No tolerance, hidden edge or missing floor means no check. The Neo 2
profile lacks a measured tolerance. A 10 cm height increment checks gross errors
only (±3.8% over 1.32 m with known zero), after independent shaft clearance.

[SpinPictures](../../apps/ios/App/Drone/SpinPictures.swift) uses the two-baseline,
reverse and edge checks from `165ab6ec4`. Both phones emit the same keyframes.
Fit planes from measured adjacent triangles when ARKit supplies no mesh. No plane
opens air. Disagreement with depth closes the nearer site and removes the ray.
The outline needs both guard edges, measured foreground and neighbouring floor.
Missing, partly hidden or untoleranced profiles supply no scale check. Stereo alone
has a common sigma floor of 4.5% + √2 × 2%. At 75 cm that costs **at least 11 cm**
at two sigma, 7 cm over the support test even before pose and matching. A longer
step cannot remove it. Even 27.3 cm range would be inside the stereo near limit
of 33.3 cm. Require independent metric calibration. Ask for removable texture on
blank walls and rescan moving regions after they clear.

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

[Forecast](../../apps/ios/Modules/DroneTrack/Sources/CTracking/Survey.hpp) both sides,
ranking the weakest of three views. Never reverse at one pad. Try at most two 45 cm
steps. Rank four 1.5 m offsets where supported. The simulator checks walkability
and may use the first accessible offset. Every move gets a new scan. The tracker
still needs 24 in five regions across three agreeing views spanning 35 cm.
Direct pad matches require ≤5 cm pose error and ≤3% range sigma.

Factory legacy starts 1–18 gave six ready. All 12 others got “Move pad” first.
Follow stayed at six. Move carried the pad 12 times, reached **17/18** (16 failed)
by shifting +1.5 m along z, with one left step on 6 and one right on 13.
Seed 16 asked again and ran out of time. The 11 s CLI trials launched **0/18**
under either policy. Follow ended 18 grounded, move 12 grounded and six blocked.
Mean time through the last answer was 47.67 s fixed or 42.21 s moving,
including 60 s timeouts. On home 1 both measured CLI modes stopped at “Check scan accuracy”.
Prior factory traces suggest the following next observations.

| Ready seed | Next evidence to seek                                                                                                                        |
| ---------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| 1          | 72 on-pad attempts missed the 1.92–2.08 m layer. Film opposite high obliques across the full expanded shaft (83 cm half-width in one trace). |
| 7          | 71/98 live pictures covered only four regions. Face texture in a fifth, repeat low views and cover that same high layer.                     |
| 8          | All 100 offsets were 7.54–11.82 cm. Re-establish placement close to stable corners and move the pad if the bias persists.                    |
| 9          | 90/99 covered four regions. Turn toward distributed detail and re-centre the pad (4.575 cm off).                                             |
| 17         | All 57 requests missed the 4 cm gate at 4.201–4.964 cm. Re-seat, retap close and repeat the placement pass.                                  |

## Reproduce on four cloud CPUs

Swift 6.2, Python 3.12 with NumPy, Pillow and PyAV, full git history, fresh output folders.
Parked batch runs return nonzero. The paired run can be split by seed and `--only before`
or `--only shaft`. Leave reserved homes untouched.

```sh
python3 tools/drone/phone-scan/cost.py "$OUT/cost" $(seq 1 16) --jobs 4
OPENBLAS_NUM_THREADS=1 python3 tools/drone/phone-scan/precision.py
PHONE_WALK=1 PHONE_PERSON=1 PHONE_LOWER=1 PHONE_RANGE=1 bash tools/drone/phone-scan/run.sh
for response in follow move; do
  python3 tools/drone/e2e/batch.py "$OUT/$response" factory:1-18 --seconds 11 --scan-person "$response" --jobs 4
done
for mode in measured pictures; do
  python3 tools/drone/e2e/batch.py "$OUT/$mode" homes:1-16 --seconds 60 --phone-scan "$mode" --jobs 4
done
```

For the ray trace, run `PHONE_DIAGNOSE=1 bash tools/drone/phone-scan/run.sh` in a
`git archive 910c194a7` extraction. Its four old proof failures are expected. Save
stdout and supply its absolute path as `PHONE_TRACE` to the current Swift run.
