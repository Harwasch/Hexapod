# Why simulated position locks need a warning

**Simulated DroneTracker · position easier than real**

**No tested combination matches.** The stabilized home locked on 851/893
covered pictures. All 41 home replays completed, covering 34,035 exposures
across the control, 22 individual changes and 18 pairs. The closest full
public refusal mix still differed by 0.267 in total variation.
Three guessed calibration errors produced locks beyond their limits.
See [the live-pixel sweep](CALIBRATION.md) for the bench boundary and first observed overruns.

The supplied private aggregate is 79 locks in 721 covered pictures (10.96%),
zero beyond the stated error and median error 2.4 cm. There is no breakdown
of private refusals. The comparison of refusal reasons uses **public** data
only. These are two different targets.

## Comparison fixed before the runs

For this diagnostic, call a setting a candidate if the covered share is within
five percentage points of 79/721 on at least 100 covered pictures, no reported
lock exceeds its bound (including outside coverage), and the distribution of
covered refusals has total variation at most 0.15 from the public one. These are
screening choices, with no statistical or safety significance. Total variation
is half the sum of absolute differences of category proportions. Zero means
identical proportions. Retain the start failures even when they make matching
impossible. Also inspect the mix conditional on an accepted scan.

* Public reference from `tools/drone/real` at `74e7bade8`, cached
  `e24edbfc2-b0046a143` whole-route RGB-D helper CSVs on the six section F
  sequences. Of 2,393 pictures, 589 met the overlap test, 140 locked (23.77%).
  The 449 refusals were 219 without a supported fit, 105 scan refusals, 104
  waiting for confirmation, 10 uncertainty/quality, 4 quality alone, 4 ephemeral
  and 3 spread/quality. With accepted scans only that leaves 344 refusals.
* A single simulated start either throws before tracking or allows the whole
  replay into the tracker. The public mixture has 105/449 = 23.4% start
  refusals. That alone puts a lower bound of 0.234 on the distance from any
  single accepted start. A representative suite needs multiple independent
  scans, including genuinely unusable ones. Arbitrarily duplicating failed
  starts would manufacture a match.
* The coverage witness follows `diagnosis.py` on a 64×36 ray grid. At least
  20% of all rays must see a surface also witnessed within 4 m of the live
  camera, at most 30° apart, with phone z above 0.7 m and within 5% of
  measured depth. Use the original phone depth before injecting errors so
  degraded depth cannot shrink its own denominator. Recompute on retained
  views when keys are removed. This uses simulated phone depth and known
  live geometry. Public coverage uses screened RGB-D and independent poses.
  The private coverage implementation is unknown.
* Known means `usableLock` on delivered pictures. Compare body error at
  exposure against `positionBound(age: 0)`. A wholly refused start gets zero
  locks on all delivered pictures. A killed, missing or incomplete replay
  gives no result. Count the native tracker exit on each delivered refusal,
  including a Swift-side rejection after a native candidate. No reason is
  inferred from a lock rate.

## Controlled replay

Tracker `ea9853aa5`, simulator `f302b3e0a` with the harness sensor overlays,
guard build `81e0b7f2a`, explorer `f66b93ba7`, ground join `829b2b1cb`.
The diagnostic copies the pinned sources to scratch, inserts observation
prints at the native gates, and replaces the entry point with offline replay.
It issues no commands and makes no changes to the flight packages.
Public results used an earlier tracker, another camera and a different
helper stream. Even an exact numerical match would not identify the private
room's cause.

Use the original seed-2 home and stationary factory traces from
[the picture comparison](PICTURES.md). Re-render at 480×270, 10 Hz through
the actual HEVC round trip with the original delivery mask and perfect
helper readings. The home trace contains 900 exposures. The earlier
849/893 result was before the final temporal stabilization. The reference
for this comparison is the stabilized sensor.

All stress endpoints below are **guesses**. “Best” is the unchanged control,
“worst” the selected adverse endpoint, irrespective of observed performance.
They are neither measured Neo 2 tolerances nor physical limits. For wall
repetition, the control already repeats patterns so test the opposite
direction. For speed, keep the launch and follow the recorded route in
every third sample after index 40 at the original cadence, scaling body
velocity with time. For turning and shake, retain positions and change yaw
after index 40 with corresponding heading and body velocity. Keep the
delivery schedule by output index. These are image replays, with no claim
that the aircraft could fly the perturbed motions.

## Reading the results

The instrumented baseline reproduced the existing control at every one of
900 home and 100 + 100 factory indices, including delivery, lock, error
and bound. Seven home exposures had no delivery. All 893 baseline
deliveries meet the witness threshold. Keep in mind how favourable that
is compared with the public 589/2,393. Even on covered frames there is
a large gap. Public and simulated medians are not interchangeable.

Known counts all deliveries. Covered known restricts both numerator and
denominator. Over counts errors beyond the tracker's bound on **all**
locks. Median is position error on locked covered pictures. TV gives
distance to the full public mix, then to the public mix after excluding
refused scans. A dash means no distribution is available.

The refusal labels use the native gates. `fit` means no supported fit,
`wait` means waiting for confirmation, `scan` means a rejected scan,
`post` means a rejected native candidate, and `image` combines low light,
periodicity and near-identical pixels. Support, spread and uncertainty
refer to the corresponding quality tests. The remaining names are direct
exit labels. Refusals in the last column are restricted to covered frames.

**Simulated DroneTracker · position easier than real**

| One change, control → stress | Known | Covered known | Over | Median cm | TV / accepted | Covered refusals |
|---|---:|---:|---:|---:|---:|---|
| `base` Stabilized reference | 851/893 | 851/893 (95.3%) | 0 | 1.20 | 0.322 / 0.173 | fit 30, wait 8, support 4 |
| `height` Phone lowered to pad in 6 views → omit 6 | 815/893 | 815/893 (91.3%) | 0 | 0.85 | 0.410 / 0.261 | fit 67, wait 8, support 3 |
| `angles` Full sweep → forward sector (forward cosine ≥0.69) | 747/893 | 747/840 (88.9%) | 0 | 1.36 | 0.471 / 0.446 | uncertainty 26, fit 25, wait 23, support 15, spread 4 |
| `holes` Ordinary holes → delete 70% of grid locations | 24/893 | 24/893 (2.7%) | 0 | 1.80 | 0.638 / 0.560 | wait 636, uncertainty 138, fit 93, support 1, ephemeral 1 |
| `noise` Original ranges → add uniform ±4% noise | 840/893 | 840/893 (94.1%) | 0 | 1.31 | 0.279 / 0.161 | fit 32, wait 12, support 8, spread 1 |
| `drift` Original sweep → add +3 mm/s along x | 766/893 | 766/893 (85.8%) | 0 | 3.14 | 0.427 / 0.388 | fit 66, uncertainty 40, post 12, wait 8, support 1 |
| `scale` Depth factor 1 → 1.04 | 792/893 | 792/893 (88.7%) | 0 | 1.44 | 0.371 / 0.327 | fit 53, uncertainty 29, wait 12, support 7 |
| `bound` Stated position 12 mm + 1 mm/s → fixed 60 mm | 834/893 | 834/893 (93.4%) | 0 | 1.16 | 0.478 / 0.329 | fit 53, support 4, wait 2 |
| `sigma` Stated relative range error 1.2% → 4% | 807/893 | 807/893 (90.4%) | 0 | 1.12 | 0.467 / 0.331 | fit 53, uncertainty 27, support 4, wait 2 |
| `focal` Matched focal lengths → +3% on both axes | 828/893 | 828/893 (92.7%) | 90 | 7.11 | 0.405 / 0.277 | fit 40, post 12, wait 7, support 6 |
| `centre` Principal point x matched → +8 px | 824/893 | 824/893 (92.3%) | 6 | 5.56 | 0.396 / 0.319 | fit 39, post 12, support 10, wait 8 |
| `distortion` Rectified → radial pull 1/(1 + 0.08 r²) | 575/893 | 575/893 (64.4%) | 29 | 5.96 | 0.422 / 0.345 | wait 128, fit 103, uncertainty 70, support 15, post 1, step-turn 1 |
| `readout` Readout 12 → 24 ms | 851/893 | 851/893 (95.3%) | 0 | 1.23 | 0.488 / 0.340 | fit 38, support 3, wait 1 |
| `delay` Picture time as recorded → 120 ms later | 750/893 | 750/893 (84.0%) | 0 | 1.27 | 0.512 / 0.363 | fit 142, frozen 1 |
| `telemetry` Current packet → two frames stale (200 ms) | 708/893 | 708/893 (79.3%) | 0 | 1.21 | 0.512 / 0.363 | fit 182, frozen 3 |
| `light` Constant → halve RGB every other second | 733/893 | 733/893 (82.1%) | 0 | 1.22 | 0.741 / 0.736 | image 90, fit 39, quality 19, support 8, spread 4 |
| `exposure` Shutter 1/120 → 1/60 s | 850/893 | 850/893 (95.2%) | 0 | 1.23 | 0.442 / 0.294 | fit 37, support 3, wait 3 |
| `speed` Route speed 1× → 3× | 306/323 | 306/323 (94.7%) | 0 | 1.33 | 0.512 / 0.363 | fit 15, speed 1, support 1 |
| `turn` Add yaw 0 → 30° sin(2t), peak 60°/s | 721/893 | 721/893 (80.7%) | 0 | 1.86 | 0.303 / 0.233 | wait 91, fit 77, uncertainty 2, ephemeral 1, support 1 |
| `shake` Add yaw 0 → ±2° at 3 Hz | 843/893 | 843/893 (94.4%) | 0 | 1.44 | 0.483 / 0.332 | fit 42, support 6, uncertainty 1, quality 1 |
| `plain` Renderer pattern → constant grain, same shading | 0/893 | 0/893 (0.0%) | 0 | — | 0.512 / 0.363 | fit 887, image 6 |
| `unique` Distinct walls → repeated (control), tested distinct | 844/893 | 844/893 (94.5%) | 0 | 1.28 | 0.288 / 0.139 | fit 33, wait 11, support 5 |
| `physical` Validated simulated helper bounds → unvalidated | 851/893 | 851/893 (95.3%) | 0 | 1.20 | 0.322 / 0.173 | fit 30, wait 8, support 4 |

**Simulated DroneTracker · position easier than real**

| Paired changes | Known | Covered known | Over | Median cm | TV / accepted | Covered refusals |
|---|---:|---:|---:|---:|---:|---|
| `angles+delay` | 741/893 | 741/840 (88.2%) | 0 | 1.35 | 0.506 / 0.355 | fit 89, support 7, spread 2, frozen 1 |
| `angles+light` | 575/893 | 575/840 (68.5%) | 0 | 1.40 | 0.452 / 0.380 | image 84, wait 83, fit 81, spread 12, support 4, quality 1 |
| `angles+shake` | 741/893 | 741/840 (88.2%) | 0 | 1.70 | 0.405 / 0.254 | fit 75, wait 10, spread 8, support 6 |
| `angles+speed` | 277/323 | 277/305 (90.8%) | 0 | 1.42 | 0.353 / 0.328 | fit 11, uncertainty 7, wait 7, support 2, speed 1 |
| `angles+telemetry` | 711/893 | 711/840 (84.6%) | 0 | 1.32 | 0.374 / 0.223 | fit 100, wait 17, support 7, frozen 3, spread 2 |
| `angles+turn` | 508/893 | 508/781 (65.0%) | 0 | 1.98 | 0.267 / 0.119 | fit 154, wait 112, support 3, uncertainty 2, spread 2 |
| `height+shake` | 808/893 | 808/893 (90.5%) | 0 | 1.11 | 0.492 / 0.340 | fit 79, support 4, quality 1, uncertainty 1 |
| `height+speed` | 268/323 | 268/323 (83.0%) | 0 | 0.80 | 0.512 / 0.363 | fit 53, speed 1, support 1 |
| `height+turn` | 679/893 | 679/893 (76.0%) | 0 | 1.58 | 0.276 / 0.170 | fit 112, wait 100, ephemeral 1, support 1 |
| `holes+delay` | 15/893 | 15/893 (1.7%) | 0 | 1.73 | 0.501 / 0.352 | fit 867, uncertainty 10, frozen 1 |
| `holes+light` | 10/893 | 10/893 (1.1%) | 0 | 1.62 | 0.491 / 0.342 | fit 774, image 90, wait 18, ephemeral 1 |
| `holes+shake` | 24/893 | 24/893 (2.7%) | 0 | 1.80 | 0.489 / 0.340 | fit 849, uncertainty 16, wait 3, ephemeral 1 |
| `holes+speed` | 24/323 | 24/323 (7.4%) | 0 | 1.80 | 0.622 / 0.545 | wait 214, uncertainty 41, fit 37, support 6, speed 1 |
| `holes+telemetry` | 0/893 | 0/893 (0.0%) | 0 | — | 0.512 / 0.363 | fit 890, frozen 3 |
| `holes+turn` | 24/893 | 24/893 (2.7%) | 0 | 1.80 | 0.483 / 0.335 | fit 844, uncertainty 16, wait 9 |
| `light+shake` | 722/893 | 722/893 (80.9%) | 0 | 1.48 | 0.722 / 0.711 | image 89, fit 41, quality 16, uncertainty 10, support 8, spread 7 |
| `light+speed` | 237/323 | 237/323 (73.4%) | 0 | 1.38 | 0.520 / 0.468 | image 31, wait 24, fit 19, quality 7, support 2, spread 1, uncertainty 1, speed 1 |
| `light+turn` | 649/893 | 649/893 (72.7%) | 0 | 1.87 | 0.532 / 0.520 | image 89, fit 88, uncertainty 25, wait 17, quality 15, support 7, spread 3 |

## What changed and what remains unexplained

* The simulated phone supplies 47 keys of a static, textured room with
  accurate geometry, including six while lowering the camera. The sweep
  witnesses every delivered baseline view. Removing those six views makes
  the start check say “Face nearby texture”, yet offline playback still
  locks 815 times. A prescribed trace can continue past an unflyable
  start. The two stated-error stresses both say “Check scan accuracy”.
  A start warning does not necessarily mean that `begin` threw.
* The public rooms are heterogeneous. XYZ supplied 127/196 covered locks,
  the room 0/123, the desk 2/38, rotation 9/118, the hall 2/9 and the blank
  scene 0/105. The last scene accounts for all 105 refused starts. Removing
  it gives 140/484 on accepted starts. The private observation gives no
  information about how its refusals split across these gates.
* Plain simulated surfaces yielded zero locks. The scan was accepted for
  replay and 887 misses lacked a supported fit. Missing depth produced
  24 locks, with 636/869 refusals waiting for confirmation (73.2% compared
  with 104/449 or 23.2% in public). Neither failure looks like the pooled
  real runs. The missing-depth stress is a deterministic mask over the
  original samples. Its spatial pattern may matter as much as its density.
* Doubling the readout or shutter time alone had little effect here.
  Timing mismatch cost more. At a 200 ms telemetry offset many samples
  fall outside the tracker's 150 ms freshness test. Moving faster along
  the same route still left 306/323 locked. Adding turns cost more than
  speeding up, with 91 refusals pending confirmation. The `physical`
  control only withdraws the simulated guarantee on helper readings.
  It does not inject a measured physical sensor stream.
* **Three single changes fail the error-bound test.** The largest error
  relative to its own limit was 10.44 cm against 8.91 cm at index 24 for
  focal length, 10.44 against 9.27 at index 24 for centre and 20.75
  against 14.02 at index 156 for distortion. The first overruns were at
  24, 24 and 127. Incorrect intrinsics can leave a high lock rate while
  making the stated confidence unsafe. No count is evidence of actual
  Neo 2 miscalibration.

## Can two changes reproduce the gap?

I paired missing or restricted scan information with motion and timing,
and tested lighting with motion. The 18 selected pairs leave other combinations
untested. None of the single or paired settings reproduced both targets.

* `holes+speed` gives 24/323 (7.4%). Both this run and `holes` locked on
  exactly the same frames. The last was frame 24. Speed first changed
  at frame 41. The change in share comes entirely from fewer later pictures.
  Of 299 refusals, 214 were waiting for confirmation. Even excluding
  refused scans the mix is 0.545 away from public.
* `angles+turn` gives a much closer mix among accepted scans (0.119),
  yet 508/781 covered pictures (65.0%) still locked. It has 154 unsupported
  fits and 112 pending confirmations in 273 covered misses.
* These observations do not identify a smallest matching combination.
  A next measurement would pair the same tracker revision and packet
  schedule with several independent scans per scene and log both refused
  starts and frame-level gates. Aggregate private counts alone cannot
  distinguish a poor scan from loss during motion. Keep the warning.

## Reproducing the diagnostic

Use the repository root, the same Python environment as the E2E pilot and
the shared compile queue. Supply an empty OUT directory, PATHS containing
`metre/home/trace.jsonl` and `factory/trace.jsonl` (expand the saved
files first), and PUBLIC containing only the six named metric exports.
The build records the resolved revisions and checks the Swift async frames.
Each path has a 210 s timeout. Missing inputs, incomplete traces and stopped
processes must be investigated before comparing any numbers. The program
will not overwrite a treatment directory.

```sh
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 HEAVY_CPUS=4
audit=tools/drone/e2e/position_audit.py
queue="$HOME/.cache/drone-scan/bin/compile"
"$queue" timeout -k 5 1150 python3 "$audit" "$OUT" --build --paths "$PATHS" --public "$PUBLIC"
```

Run further batches separately on the same OUT directory, for example

```sh
"$queue" timeout -k 5 1150 python3 "$audit" "$OUT" --paths "$PATHS" --public "$PUBLIC" --arms angles+speed angles+shake angles+turn
```

Each treatment folder contains its input overrides, native trace, exit,
per-picture decisions and summary. The treatment name selects additional
fixed perturbations in `benchmark/Position.swift` and `position_audit.py`.
The assumptions digest covers the base truth file only. The effect names
plus the harness revision are required for reproduction.
