# Real recording gate

For the invented doorway exception study, see the [frozen method](METHOD.md) and [hover results and offline replay](DOORS.md).

For an approved app capture or standalone film, use the [offline private commands](PRIVATE.md). The public benchmark below downloads data.

Start with the [source register](DATA.md) and [measured availability audit](FINDINGS.md). From the repository root run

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
- For pictures without LiDAR, use the same scan times and camera but no depth. Model a phone with metric visual-inertial poses following the phone track’s PHONE-SCAN.md at codex/feat-drone-phone-scan. Apply a fixed +2% scale error about the final pose and seed 20270101 for a random walk of 1 cm per axis and 0.2° yaw per half second, with the last pose fixed. Use up to seven previous keys within 2.1 s and at least 10 cm away, round-trip optical flow and two-view reprojection under 1 px, positive z above 20 cm and sparse 5×5 patches. The 8% depth error and 2 cm pose allowance are inputs to stress, not certified bounds. This tests a proxy for phone odometry. It is not a measured ARKit run.
- The whole-route variant also reserves pairs 300 ms apart every four seconds, starting 2.4 s into the recording. Exclude flight exposures within 250 ms of all scan images. It represents revisiting a surveyed route. The time prefix represents starting in a small surveyed patch and leaving it. Neither samples an owner population. The actual witnessed fraction measures how well either approximates a complete survey.
- Native uses all original 640×480 timestamps and luma, corrected for the published RGB distortion. The C++ core downsamples. Feed takes nearest unique samples on a 10 Hz clock within 50 ms, no invented frames. Crop 60 rows top and bottom, area resize to 480×270, H.264 encode/decode with 1 Mbit/s target and ceiling, half-second buffer and 20-frame GOP. A proxy for the link. Actual bitrate is logged. Preserve exposure times plus 80 ms arrival delay in both trials. Remap depth nearest-neighbour in the RGB frame. Transform focal lengths and principal points through the crop, including half-pixel centres. TUM cautions that already registered depth is difficult to rectify.
- Main **helpers** derives delayed airframe velocity, relative height, attitude and gimbal from a path proxy. Take the latest 10 Hz tick delivered with 40 ms delay. Difference over the preceding 100 ms. Undo optical pitch about camera right within the gimbal stops, assign remaining motion to the body. Use the LongFlights.swift biases at e24edbfc2. Multiply body velocity by 1.026 and add (8,−4,−12) mm/s, add 35 + 18 sin(0.21t) mm to height, round both to tenths in SI. Bias pitch by .01 rad, heading by .43 + .0008t and gimbal by .009. Keep roll. No absolute position, GPS, timestamp order guarantee, camera offset or navigation tie. Timing and noise are repeatable proxies, not measurements of a Neo 2.
- Bare and speed-only retain fixed mounts of −45° for office, 0° for hall and −85° for floor and the blank plane. Speed-only takes the same packet schedule with velocity rounded in world axes to 0.1 m/s before yaw rotation. Bare receives no motion samples. All modes use simulated=false. The tested flight receives no reference images beyond the scan and no test poses or depths.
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

## Diagnosing availability

For the historical replay, offline comparison and simulated image controls as well, use

```sh
tools/drone/real/gate --audit e24edbfc2 b0046a143
```

The optional controls require the lab's existing simulated captures under `out/f/{metre/home,factory,metre/ranch}`, routes `out/c/replay/path/{0..7}.f64` and the local `bin/jail` service. The ordinary gate is independent of these assets. The audit installs pycolmap 4.2.1 and NumPy in the jail output mount. Only the isolated worker imports pycolmap. It has no home, network or secrets. It receives a FIFO containing calibrated scan keyframes and flight luma. No executable from a recording, downloaded model or ORB-SLAM code participates.

### What the controls measure

- **Optics.** Every third adjacent 10 Hz pair, track up to 400 Shi–Tomasi corners by Lucas–Kanade flow with a half-pixel forward/backward check. Lift the source point using its screened native depth and intrinsics, change cameras with the reference poses and measure the residual to the independent target. Also try a missing crop offset, a one-sided distortion mismatch and one feed frame late. There is no post-hoc pose alignment. Surviving tracks are a selected sample. A low residual cannot validate every pixel.
- **Timing.** [TUM, sections VI–VII](https://www.cvg.cit.tum.de/_media/spezial/bib/sturm12iros.pdf#page=6) already corrected the mocap clock. They retained depth timestamps and observed about 20 ms later delivery on average. Compare nearest depth with a +20 ms association on the same surviving points. Report signed nearest offsets and p95 absolute offsets. Compare top and bottom third residuals and test a hypothetical 30 ms full-height readout in either direction, linearising both camera motions over ±15 ms. Kinect colour is rolling shutter with variable exposure. These perturbations cannot identify the actual readout.
- **Historical XYZ.** Build the tracker alone from c4d8b7659 and e24edbfc2. Use the original Pillow L resize, nearest pose within 15 ms, nearest depth, six 480×360 keys 4,9,…,29 and a fixed −45° mount. Count confidence above 0.5 separately from any pose. Compute RMS divided by reference on all positive pixels, then filter the exact same returns. A second ladder in ablation.csv uses the current composed gate. It holds the starting scan and lens calibration fixed, varies only the flight stream and reports both full counts and identical exposure indices. Native already resizes internally using integer bins. The size step uses an area filter at 480×360. Pixel counts alone cannot isolate the resampler.
- **Offline registration.** On the same rectified 480×270 feed, use [COLMAP](https://colmap.github.io/license.html) CPU SIFT and its robust absolute pose estimator and refinement. Lift scan SIFT features using the same RGB-D key times, scan poses and sampled registered z at the smaller resolution. Use RootSIFT nearest/second ratio below 0.8 per scan view, best match per unique query location, 3 px RANSAC and at least eight inliers. Score correctness outside the worker at ≤20 cm and ≤5° full orientation. A correct offline placement on a lost frame is a demonstrated opportunity. It does not establish real-time speed, a safe lock or an upper bound on all possible algorithms.
- **Image distribution.** Re-encode raw simulated luma with the same feed settings. Use ORB up to 800 per picture and a 0.75 Hamming ratio for adjacent pairs. Survival is accepted matches over prior descriptors with a matchable successor, without an inlier test. Bin by actual camera translation and rotation. Measure mean and spatial standard deviation of 8-bit luma, median absolute separable second differences divided by 6 and 0.67449 as a noise proxy, Laplacian variance as sharpness, and fraction of full 8×8 blocks below 5 grey levels standard deviation. Texture affects both sharpness and noise. Speed comparisons use observed maxima across these simulated paths and eight home routes. Keep consecutive runs of at least five measured intervals below both maxima, split at missing truth or 150 ms gaps. This filters outcomes at the actual recording cadence. It does not restart the tracker or remove preceding fast motion.

### Counting losses

Reproject each trustworthy 64×36 flight ray into the independent RGB-D scan. Count the surface once when a screened scan depth agrees within 5% and the two viewing rays differ by at most 30°. Divide by **all** 2,304 rays. This is a lower estimate of overlap. Use the same reference for both scan technologies. At least 20% makes a covered picture under this diagnostic convention. Report raw availability beside availability conditional on coverage.

For every loss, keep the actual gate decision and use this fixed priority to avoid double counting. The categories are evidence buckets, not independent causal estimates.

1. Under 20% observable, leave overlap unknown. Otherwise under 20% matched surface is **a**, insufficient witnessed overlap.
2. On covered pictures, **b** marks over 6° in one interval or Laplacian variance below 50. A smooth wall may also have a low score.
3. After the first miss following the last lock, **e** marks further covered, sharp opportunities with no later lock. A sequence that never acquired cannot count as a failed return.
4. **c** requires a refused scan or unsupported fit and fewer than 20 live corners or 14 tentative matches against the strongest individual scan key. The extra direct pass uses the tracker's own descriptors without changing its search budget.
5. **d** collects the remaining refusals. The recorded reason distinguishes speed, light/repetition, frozen frame, unsupported fit, drift, motion step, confirmation, pitch/upright and confidence terms. A large tentative count alone does not imply geometric consensus. For simultaneous confidence failures the first limiting term is shown.

Per-mode frame CSVs include the reference coverage, speed, turn, blur, feature counts, weak or accepted fit, scan landmark counts and pose error. The paired CSV replays the first scan on the identical interleaved test stream. Carving.csv identifies an actual crossing ray per voting keyframe for each originally free conflicting desk voxel, the deepest trusted endpoint inside its nearest face, lateral miss and clearance past the median endpoint projection. A ray clearing beside a surface does not establish penetration of the solid.

The audit writes independent optics, image and COLMAP tables under `out/real/audit`, and losses.csv, checks.csv, causes.csv and per-sequence joint CSVs alongside the gate results. The original six exclude desk2 and floor. COLMAP columns only apply to the prefix RGB-D comparison. Paired counts only apply to the whole-route RGB-D comparison. Static controls never change the pass thresholds.
