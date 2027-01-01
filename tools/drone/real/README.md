# Real recording gate

Start with the [source register](DATA.md). From the repository root run

```sh
tools/drone/real/gate e24edbfc2 b0046a143
```

The arguments are trusted local tracker and distance commits or branch names. Supply further pairs on the same line to share decoding. The command installs the pinned Python 3.12 wheels with uv, fetches the selected public TUM and JB3D recordings, takes one compile slot and builds the Swift executable with four jobs. There is no aircraft, simulator, service or Apple framework dependency. Exit 0 requires every sequence and variant to pass. Exit 1 or an interrupted execution is never evidence of a pass. Only accept a completed table for the requested refs. To test the bench itself after setup run

```sh
TMPDIR=~/.cache/drone-scan/tmp OPENBLAS_NUM_THREADS=1 ~/.cache/drone-scan/real-env/bin/python -I tools/drone/real/test_real.py
```

The root is `~/.cache/drone-scan`. TUM recordings live under `data/tum`. Each stream has a private new extraction directory, expected length and archive SHA-256, checked member types, paths and size budgets. Only RGB PNGs, depth PNGs and the trajectory are retained. No archive file is persisted. The completion marker identifies the downloaded version. It does not authenticate subsequent local changes. Use a trusted cache. The selected JB3D ZIP is checked against Zenodo’s MD5 and deleted after extraction into a fresh folder under `data/jb3d`. Only the MP4, camera parameters and reference poses are retained.

The two branches do not share the same stereo ABI. In `real-build`, compose.py takes DroneKit, tracking and the observation fields from the tracker revision. It takes the stereo window, Patch.find quality output, warning ABI and publication, DroneExplore and DroneMission from the distance revision. It inserts readouts for the actual accepted pair and the free vote. No edits to the working product. Review these splice points after any interface or uncertainty formula change.

## TUM experiment

- Reserve the first two seconds. Take up to eight phone views at 250 ms spacing starting 150 ms in. Test RGB starts at 2.05 s. Never use tested images for the scan. Optical z uses 5,000 units/m, nearest depth within 15 ms. Mocap uses linear translation and quaternion SLERP between samples spanning at most 35 ms with one within 15 ms. Convert the z-up world to y-up and optical right/down/forward to right/up/back.
- RGB-D supplies the scan poses and registered depth from this prefix. Use 2% relative depth uncertainty and a 2 cm position allowance as input assumptions. The last key is the nominal pad. A diagnostic replay can proceed even if the scan cannot clear a pad. Refused scans count against availability.
- RGB alone uses forward/backward checked optical flow, essential matrix RANSAC and triangulation between the last and first usable earlier view. Max 1 px return error, at least 40 inliers. Supply sparse 5×5 patches at triangulated depths, 8% nominal error. There is no way to recover metres from this alone. Assume a fixed 20 cm span and 2 cm pose allowance to expose failures. The scorer uses the last scan pose for a rigid basis change only. No alignment to flight, scale fit, ARKit, phone VIO or surveyed launch target.
- Native uses all original 640×480 timestamps and luma, corrected for the published RGB distortion. The C++ core downsamples. Feed takes nearest unique samples on a 10 Hz clock within 50 ms, no invented frames. Crop 60 rows top and bottom, area resize to 480×270, H.264 encode/decode with 1 Mbit/s target and ceiling, half-second buffer and 20-frame GOP. A proxy for the link. Actual bitrate is logged. Preserve exposure times plus 80 ms arrival delay in both trials. Remap depth nearest-neighbour in the RGB frame. Transform focal lengths and principal points through the crop, including half-pixel centres. TUM cautions that already registered depth is difficult to rectify.
- Model a fixed mount of −45° for office, 0° for hall and −85° for the floor and downward Xtion. The profile has simulated=false. The speed trial uses the latest 10 Hz backward difference delivered with 40 ms lag, rounded to 0.1 m/s per world axis then converted by yaw to body right/up/back. The other supplies no velocity. Both get only fixed pitch and arrival timing besides luma and calibration. No flight heading, height, GPS or reference map. The Swift process cannot read flight truth from the pipe.
- Log usable visual locks over all test pictures. Compare camera centres and full orientation (shortest rotation in degrees) at exposure and again at delivery, against positionBound(age: 0). No interpolation of missing locks. Longest violation spans first to last consecutive violating timestamps, split by loss, missing truth or a gap over 150 ms. A single violation has zero span.
- Score positive published returns only, at the corresponding 64×36 ray. Discard absent depth, optical z outside 0.8–3 m, any invalid neighbour or spread over 3% of centre in a 7×7 native window. This suppresses edges and out-of-range Kinect depth. Timing error, residual misregistration and range-dependent sensor noise remain. Empty bins are missing evidence.
- Relative error is (published − reference) / published. Positive is dangerous. This tests the map's multiplicative depth term independently of position. The same ratio holds along the ray. Also report absolute error divided by reference. The stated sigma is the published grid value. Term diagnostics use per-site stereo values. Gap is the estimated primary reference separation actually used, including retries. Range is true slant. Cuts are lower-inclusive at 15, 25 and 40 cm and 1.5, 2 and 2.5 m.
- Apply the production fine survey votes after the complete scan and every delivered grid. Count a distinct 16 cm cell once if ever free. A reference surface requires filtered hits from two separate exposures at least 2 cm inside all faces, sampled on the native 64×36 lattice every second 10 Hz tick. This assumes a static scene. Include initial scan errors and report those separately. The observed volume denominator unions surface cells with 49 points along every 16th valid reference ray. Freed percentage is the intersection with this volume divided by its size. Wrong percentage is over all ever free. Missing surfaces, thin edges, occluded regions and incidental motion make this a partial test. Zero hits cannot certify clearance.
- Interpret three sigma as 99.7% empirical radial coverage and one/two sigma as 68/95% absolute depth coverage. Require both position times, both distance levels, observed free space, a reference surface and zero wrong cells. These are explicit benchmark conventions. A standard deviation alone supplies no distributional guarantee. A rotation with no depth cannot pass a distance test. Coverage is conditional on returned estimates, so always inspect lock rate and sample count.

## Outdoor flight

JB3D Flight to Tower has no independent surface truth. Score pose only (`POSE-PASS` requires both position coverage tests), with no contribution to the TUM fit or cell counts. Its reconstructed poses may share errors with the imagery. This is a comparability check, with no claim of centimetre accuracy. The initial sparse pose section is skipped. Use seven prefix views at frame indices 114 to 162 in steps of eight, then test from 172 to the end. Follow the [publisher’s time-index convention](https://github.com/JB3D-Dataset/Multi-View-Stereo) using presentation timestamps and average frame rate. Invert COLMAP extrinsics and use the supplied RADIAL calibration. Assume a fixed −30° camera mount. For this 3840×2160 clip, downsample to the core's 480×270 before lens correction in both modes. Native retains the original cadence, feed applies the same 10 Hz H.264 transform as TUM. Phone views are letterboxed to 640×480 with adjusted intrinsics.

The `prefix` mode triangulates sparse depths from prefix optical flow with the supplied prefix poses, requiring reprojection within 1 px in both views. Only prefix positions and rotations enter those keyframes. The `rgb` mode uses the same image-only initializer as TUM. Neither supplies a real phone scan. At outdoor distances the tracker’s spin landmark cutoff of 15 m may leave no usable keys.

## Evidence

`out/real/TRACKER-DISTANCE/` contains full refs, per-sequence interim CSVs and the following final reports. Rows aggregate individual readings within a mode. Repeated measurements and pictures are correlated.

| File          | Contents                                                                                                      |
| ------------- | ------------------------------------------------------------------------------------------------------------- |
| flight.csv    | Outdoor flight, pose only                                                                                     |
| counts.csv    | Per-sequence pose counts, arrival, turn, refusals, free cells and encoded bits/s                              |
| summary.csv   | Sequence, domain and pooled coverage, counts and gate result                                                  |
| distances.csv | Signed, absolute, reference-normalized, reported, common and pixel percentages, RMS and bias by gap and range |
| fit.csv       | Coefficients and held-out coverage, without changing the gate                                                 |

Fit absolute relative error quantiles at 68/95/99% with nonnegative coefficients by minimizing pinball loss. For primary gap g metres, pixel P (including rotation), translation T and disagreement D as logged, the curve is

```text
sqrt(A² + (B/g)² + (C P)² + T² + D²)
```

Use only xyz, room, desk2 and the blank plane for fitting. Check on desk, rpy, floor and the hall. A/0.062 and C compare the fitted floor and pixel weight to the proposed 6.2% and unit coefficients. The additional calibrated gap length holds A and C fixed and takes the training quantile of the remaining absolute error in quadrature times gap, rounding up to the next sample. Its check coverage uses only the holdout. The actual common term depends on the scan uncertainty. Terms can trade off and a low fitted weight cannot justify removing a sensor error. Never count an empty sequence as support or extrapolate a fit to a missing gap. The estimates are descriptive, with no independence or tail guarantee.

This test cannot establish Neo 2 lens calibration, shutter timing, actual link bitrate or latency, packet loss, vibration, propellers, rolling-shutter coupling, gimbal dynamics, flight control or braking. It grants none of the proofs in [BENCH](../../../docs/drone/BENCH.md).
