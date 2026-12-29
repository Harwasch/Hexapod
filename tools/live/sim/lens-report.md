# Lens constraints and rejected poses

**Keep automatic placement uncertain for a clipped wall like this one.** A lens constraint can greatly improve a rough pose. Neither a plausible range nor exact calibration rescued this reproduction. Keep the existing checks, including 4% coverage.

Local development diagnostics only, on synthetic scenes and public TUM RGB-D data. No camera data, production access, new evaluation split or worker changes. The three plant queries are retrospective SIFT forensics only. A future shipping decision needs a new frozen evaluation including wrong pairs.

## Synthetic feature-wall reproduction

| Input                        | First photo | Second | Third | Deduplicated pool | Free refinement |
| ---------------------------- | ----------- | ------ | ----- | ----------------- | --------------- |
| Constructed development wall | 39/51       | 44/50  | 41/51 | 63/120            | 8/8 clipped     |

The synthetic reproduction uses the same four starting focal lengths, rounded to 1200, 1025, 875 and 747 px. All eight free solves converged at a bound on **k1**, the first radial coefficient. They started with implausibly long focal lengths. A clipped flag alone cannot identify which parameter ran out of range on a real camera. The three individual coarse fits can also use different camera poses.

I selected a noise realization to reproduce the coarse pattern. This is a counterexample to inferring adequate geometry from counts. The invented scene has a textured area on a plane 2.8 m away. The true focal is 287 px at 640×360, centre (319.5, 179.5), radial coefficients −0.135 and 0.025. Sparse correspondences are supplied directly with 28 false assignments, 32 repeated observations, 5.95 cm axial noise, 0.75 px equivalent lateral noise and a deliberate 11.7 cm lateral offset in the third scan. Patches come from rendering the texture into three displaced pinhole views with separate noisy depths. No claim that these are a real camera's depths, lens or offsets.

The range control holds each of 14 log-spaced focal seeds between 180 and 480 px throughout optimization with a centred, distortion-free lens. The interval allows headroom around rectified equivalents of the [75.2° and 83° indoor models](https://www.tp-link.com/uk/compare/?productIds=76774%2C77300&typeId=19) and [120° C125](https://www.tp-link.com/us/home-networking/cloud-camera/tapo-c125/). Published FOV alone supplies no radial calibration. Fixed uses the generating lens. The band varies focal only, within ±3%, keeping the generating distortion and centre. Hitting the bound still rejects.

| Lens       | Peak coarse pool | Pooled trial at 2 px | Hull  | Min covariance m² | RMS px | Error cm / ° at rejection | Decision                                         |
| ---------- | ---------------- | -------------------- | ----- | ----------------- | ------ | ------------------------- | ------------------------------------------------ |
| Free       | 63/120           | 53/120               | 7.33% | 0.003463          | 1.05   | 560.54 / 0.91             | refineLens                                       |
| Held range | 62/120           | 47/120               | 7.23% | 0.002726          | 1.11   | 194.60 / 1.49             | bundleSpread                                     |
| True       | 61/120           | 46/120               | 6.42% | 0.002270          | 1.17   | 9.51 / 1.86               | pooled spread, another seed reached bundleSpread |
| ±3%        | 61/120           | 46/120               | 6.42% | 0.002270          | 1.16   | 12.91 / 1.83              | refineLens                                       |

Pooled metrics refer to the first ranked pooled seed. For clipped trials I measured support afterwards for diagnosis only. Pose errors use the best candidate for the whole attempt under the rule below.

- Free ended at 849 px on the selected failed iterate. The band hit +3% (295.61 px) in all four trials. Both stopped before sparse acceptance.
- The range chose its longest discrete seed, 480 px. The lens stays fixed at that seed throughout, so no optimized parameter clipped. The pool passed chance with 45 independent groups, sparse count, RMS, hull, spread and positive depth. It won on all 152 observations with 64 inliers across two photos, score 44.77, RMS 1.096 px and an in-frame centre. 465 patches from two photos passed the 48 minimum. The first joint update failed at position σ 11.966 mm against 6.667 mm.
- With exact optics the pooled seed passed count, 44 independent groups, RMS and hull, then failed spread below 0.0025 m². Two individual seeds also failed spread. The other seed had 32/50 inliers, 32 independent groups, RMS 1.084, hull 6.75%, spread 0.002530 m² and positive depths. It won with 61 inliers across two photos, score 42.31, RMS 1.107 px and an in-frame centre. 454 patches from two views reached the first joint update. σ was 6.970 mm, over the same limit.
- Neither joint update reached stability, uncorrected patch support, patch coverage, patch spread, positive depth, strict stability, lens monotonicity, independent frame baseline or final count, centre and RMS. No acceptances or wrong placements. A genuinely flat wall can show apparent spread from noise alone. A gate record lacks both the active bound index and the pooled support geometry at the failed iterate. Those two measurements would distinguish a radial bound from focal clipping and show how much of the image and scene the matches span.

## Setup audit

I checked [TUM's format and calibration](https://cvg.cit.tum.de/data/datasets/rgbd-dataset/file_formats). All nine are Freiburg 1. Depth is already registered to colour by OpenNI, 5000 units per metre, zero missing. The published scale correction is already applied. T2 converts to integer millimetres and samples 160×120. The old scale, centre crop, pose direction and axes checked out. Camera-to-world translation and quaternion xyzw become the internal pose with Y and Z flipped once. The projection reverses that convention. The query keeps columns 0–639 and rows 60–419. There is no stretch or focal rescaling.

The old replay uses TUM's recommended ROS pinhole approximation (525, 525, 319.5, 239.5). For the measured RGB model I used (517.3, 516.5, 318.6, 255.3), cropped cy 195.3, OpenCV distortion (0.2624, −0.9531, −0.0054, 0.0026, 1.1633). Invert RGB rays at the registered depth pixels for both landmarks and patch tangents. Retain axial depth and project through all five coefficients. This is the best published lens proxy. Registration and motion prevent treating it as exact per-frame truth.

The old nearest-pose lookup lacked a gap guard. Plant reference 237 had no close tracking sample (46 ms nearest). I excluded brackets longer than 30 ms and used linear translation plus quaternion SLERP at RGB time. This left 11 retrieved views each for plant 113 and 324, 12 for the others. I kept historical replays intact. Depth is the unique nearest timestamp within 20 ms on these selections. Maximum absolute offsets across each sequence's selected frames were 16.34, 17.98 and 15.95 ms. Query depth minus colour in milliseconds was −9.14, −7.96, −2.21 for xyz, −16.59, −11.94, −4.28 for desk2 and −11.66, −3.39, −0.20 for plant. Registration does not remove motion between exposures.

Interpolating the trajectory separately at each timestamp gives a scale for motion. The desk2 114 camera moved 11.79 mm and 0.429° between its RGB and depth timestamps. Desk2 294 moved 3.50 mm and 0.577°. With a 517 px focal, pure pitch or yaw of those magnitudes would move a central feature by roughly 3.9 and 5.2 px. The actual pixel motion also depends on the axis of rotation and the scene. Only reference depth enters the solve. These examples illustrate the acquisition timing of the handheld references. Across all nine queries, changing the query truth from nearest to interpolated moved the target itself by only 0.19–2.70 mm and 0.008–0.196°. The large differences in fitted position involve changes to reference geometry and seed selection. The rejected plant reference was inside a 200 ms tracking gap.

### Reprojection at ground truth

Errors are median / p90 pixels. SIFT uses burst landmarks counted once per reference. XFeat uses the fused image for comparability with the earlier support study. Raw includes false correspondences. Valid excludes points behind the query or outside normalized radius 0.8, where extrapolating radial distortion would be meaningless. Consensus additionally uses a two-image MAGSAC fundamental matrix at 1.5 px with at least 12 supporters from 16 matches, without using depth or ground-truth poses to fit it. It can retain outliers. No cut on the measured reprojection error defines this subset. The last four columns use the same consensus observations.

| Query           | Valid / total | Raw RGB        | Consensus n | ROS nearest  | RGB nearest  | ROS interpolated | RGB interpolated |
| --------------- | ------------- | -------------- | ----------- | ------------ | ------------ | ---------------- | ---------------- |
| SIFT xyz-114    | 2822/2832     | 4.28 / 77.34   | 2313        | 3.33 / 9.90  | 3.50 / 11.64 | 3.15 / 9.19      | 3.64 / 11.39     |
| SIFT xyz-294    | 1551/1551     | 4.78 / 153.94  | 1240        | 3.70 / 7.62  | 3.82 / 8.12  | 3.24 / 8.16      | 4.12 / 8.42      |
| SIFT xyz-486    | 1975/1989     | 3.11 / 23.25   | 1736        | 3.16 / 5.51  | 3.26 / 5.82  | 2.75 / 5.29      | 2.87 / 5.16      |
| SIFT desk2-114  | 676/711       | 12.32 / 384.35 | 359         | 5.40 / 52.40 | 7.65 / 44.43 | 4.82 / 51.32     | 6.83 / 43.38     |
| SIFT desk2-294  | 355/441       | 40.20 / 446.75 | 161         | 6.17 / 32.31 | 6.79 / 31.17 | 5.88 / 31.55     | 7.42 / 30.43     |
| SIFT desk2-486  | 791/850       | 4.98 / 251.99  | 518         | 2.73 / 6.19  | 3.81 / 6.49  | 2.61 / 6.23      | 3.35 / 6.71      |
| SIFT plant-113  | 245/417       | 21.23 / 371.49 | 120         | 5.52 / 18.63 | 5.91 / 12.71 | 5.00 / 19.59     | 5.40 / 11.77     |
| SIFT plant-324  | 292/437       | 8.38 / 388.82  | 163         | 6.06 / 21.69 | 5.66 / 17.02 | 6.58 / 21.44     | 5.08 / 16.67     |
| SIFT plant-530  | 307/447       | 7.38 / 360.74  | 169         | 4.43 / 8.74  | 4.00 / 7.31  | 4.21 / 8.40      | 4.36 / 7.85      |
| XFeat xyz-114   | 5705/5726     | 4.69 / 11.52   | 4362        | 3.66 / 7.92  | 4.21 / 10.16 | 3.57 / 7.66      | 4.25 / 10.07     |
| XFeat xyz-294   | 6514/6521     | 4.62 / 9.19    | 5050        | 3.78 / 7.24  | 3.89 / 7.90  | 3.53 / 7.55      | 4.26 / 8.18      |
| XFeat xyz-486   | 4726/4753     | 3.77 / 8.77    | 3441        | 3.59 / 6.45  | 3.66 / 6.82  | 3.32 / 6.28      | 3.31 / 6.50      |
| XFeat desk2-114 | 1356/1365     | 7.40 / 169.97  | 745         | 5.65 / 14.38 | 6.82 / 16.07 | 5.16 / 13.80     | 5.97 / 15.47     |
| XFeat desk2-294 | 1382/1447     | 7.62 / 169.24  | 866         | 6.37 / 14.83 | 6.45 / 16.74 | 6.22 / 15.31     | 6.90 / 17.27     |
| XFeat desk2-486 | 2539/2573     | 4.77 / 30.84   | 1686        | 3.75 / 9.29  | 4.56 / 9.45  | 3.50 / 9.16      | 4.16 / 9.43      |

### Where the error remains

The first three columns of measurements below are median / p90 on the same consensus. Perpendicular is the rectified distance to the ground-truth epipolar line, which changing axial depth alone cannot remove. Native substitutes the nearest full-resolution depth pixel at the keypoint, omitting missing samples. ΔZ compares that sample to the T2 tangent estimate in mm. Δtime is the pixel shift between nearest and interpolated poses with the same RGB lens. Counts are per-photo assignments across all views before image consensus, including repeats across photos.

| Query           | Perpendicular px | Native px    | ΔZ mm        | Δtime px    | <2 px | <5 px / total |
| --------------- | ---------------- | ------------ | ------------ | ----------- | ----- | ------------- |
| SIFT xyz-114    | 2.08 / 7.67      | 3.65 / 11.37 | 1.74 / 5.40  | 0.57 / 1.14 | 558   | 1590/2832     |
| SIFT xyz-294    | 1.88 / 5.58      | 4.11 / 8.44  | 1.88 / 5.66  | 1.63 / 3.84 | 284   | 835/1551      |
| SIFT xyz-486    | 1.36 / 3.60      | 2.92 / 5.26  | 2.37 / 6.79  | 0.91 / 1.41 | 534   | 1556/1989     |
| SIFT desk2-114  | 3.46 / 11.23     | 7.03 / 43.80 | 1.52 / 4.01  | 0.99 / 3.31 | 20    | 142/711       |
| SIFT desk2-294  | 3.19 / 8.07      | 7.29 / 30.74 | 3.08 / 10.23 | 2.15 / 3.27 | 1     | 42/441        |
| SIFT desk2-486  | 2.17 / 3.93      | 3.32 / 6.68  | 1.63 / 5.19  | 1.23 / 1.74 | 71    | 398/850       |
| SIFT plant-113  | 2.70 / 5.71      | 5.48 / 11.78 | 5.51 / 19.35 | 0.82 / 1.21 | 6     | 51/417        |
| SIFT plant-324  | 3.46 / 9.29      | 5.08 / 16.34 | 7.65 / 17.47 | 1.55 / 2.08 | 27    | 90/437        |
| SIFT plant-530  | 2.69 / 7.03      | 4.44 / 7.90  | 6.48 / 17.92 | 0.72 / 1.35 | 27    | 118/447       |
| XFeat xyz-114   | 2.44 / 7.12      | 4.24 / 10.03 | 1.96 / 6.23  | 0.62 / 1.27 | 760   | 3059/5726     |
| XFeat xyz-294   | 1.97 / 5.37      | 4.25 / 8.18  | 1.76 / 5.45  | 1.78 / 2.32 | 994   | 3593/6521     |
| XFeat xyz-486   | 1.57 / 4.19      | 3.32 / 6.55  | 2.47 / 7.06  | 0.91 / 1.39 | 880   | 3234/4753     |
| XFeat desk2-114 | 2.46 / 5.87      | 6.06 / 15.51 | 1.62 / 6.26  | 2.15 / 3.43 | 63    | 397/1365      |
| XFeat desk2-294 | 3.70 / 8.61      | 6.91 / 17.24 | 2.26 / 6.41  | 2.12 / 3.11 | 39    | 322/1447      |
| XFeat desk2-486 | 2.28 / 5.09      | 4.18 / 9.57  | 1.74 / 5.26  | 1.32 / 1.84 | 262   | 1340/2573     |

Every consensus subset had a median error above 2 px for the measured RGB lens. Switching to native depth changes median error by at most 0.20 px here. Sampling alone cannot explain the gap. Perpendicular medians of 1.36–3.70 px point to a mix of correspondence localization, residual calibration, motion and pose errors. Interpolation moves projections by up to 2.15 px at the median. These data do not identify absolute motion-capture bias or separate it from timing. The disparity between raw and consensus tails demonstrates substantial contamination, particularly on desk2 and plant.

The earlier high match counts used a **5 px** criterion and counted distinct query pixels across photos with XFeat. The 20–27 cm errors were **different queries and SIFT**. The following recalculates distinct XFeat pixels and their convex hulls under the revised reference and scoring model.

| Query     | Earlier pixels / % | Revised pixels / % |
| --------- | ------------------ | ------------------ |
| xyz-114   | 1109 / 70.66       | 1031 / 70.15       |
| xyz-294   | 1219 / 82.30       | 1168 / 76.19       |
| xyz-486   | 848 / 79.10        | 867 / 79.50        |
| desk2-114 | 398 / 66.70        | 355 / 63.24        |
| desk2-294 | 332 / 58.80        | 268 / 45.39        |
| desk2-486 | 889 / 71.69        | 867 / 72.50        |

## Lens solves

All entries give position error in cm / rotation error in degrees followed by the deciding gate. There were **zero accepted and zero wrong** among these public-image solves. These are rejected iterates, never a saved pose. The acceptance target remains 2 cm and 0.5° for evaluation.

I kept the retrieved photos and query burst matched across modes. Fixed and band use the measured RGB lens in RANSAC, sparse adjustment and the patch normal matrix. Fixed removes all lens derivatives. Band allows just shared log focal scale with bounds in sparse refinement and rejects a bundle step leaving the band. Free uses the shipping 14 seeds and fits log focal, two radial coefficients and principal point. Truth is used for scoring. The known-lens controls also use the published calibration. No thresholds or checks were removed.

When patch matching starts, I report the last patch iterate, including a failed uncertainty update. At a band violation during bundle adjustment I give the last in-band pose. Otherwise I prefer completed refinements, ranking by the existing summed truncated quadratic support on all matches. If none completed I give the strongest failed iterate. When several seeds failed different gates the table names that candidate's stop. Count includes the independent support check. Spread is sparse 3D spread. Ratio is the uncorrected 60% patch check. BundleSpread is position uncertainty. Focal columns are px.

### SIFT

| Query     | Fixed              | ±3%                    | Band fx | Free                      | Free fx |
| --------- | ------------------ | ---------------------- | ------- | ------------------------- | ------- |
| xyz-114   | 1.22 / 0.86 spread | 1.04 / 0.79 spread     | 512.03  | 3.07 / 3.56 count         | 533.85  |
| xyz-294   | 2.20 / 1.21 count  | 2.13 / 1.18 count      | 515.62  | 9.32 / 2.82 spread        | 560.15  |
| xyz-486   | 1.33 / 0.54 spread | 1.71 / 0.59 spread     | 511.25  | 12.46 / 4.85 count        | 563.59  |
| desk2-114 | 0.78 / 0.60 spread | 4.32 / 1.72 spread     | 515.55  | 8.80 / 1.62 spread        | 573.16  |
| desk2-294 | 2.12 / 1.74 spread | 2.16 / 1.71 spread     | 512.16  | 10.85 / 5.73 bundleSpread | 576.18  |
| desk2-486 | 1.59 / 0.74 spread | 2.54 / 1.02 spread     | 530.03  | 7.49 / 2.32 spread        | 567.51  |
| plant-113 | 3.20 / 0.98 ratio  | 2.68 / 0.73 ratio      | 524.21  | 5.07 / 2.55 ratio         | 543.75  |
| plant-324 | 2.46 / 0.62 ratio  | 4.74 / 0.86 refineLens | 501.78  | 7.31 / 0.97 ratio         | 506.43  |
| plant-530 | 3.09 / 0.86 ratio  | 7.30 / 1.46 bundleLens | 532.27  | 14.06 / 3.95 bundleSpread | 553.59  |

Medians in the same order were 2.12 / 0.86, 2.54 / 1.02, 8.80 / 2.82 cm / degrees.

### Scaled XFeat, offline diagnostic on the six development queries only

| Query     | Fixed              | ±3%                | Band fx | Free                   | Free fx |
| --------- | ------------------ | ------------------ | ------- | ---------------------- | ------- |
| xyz-114   | 0.84 / 0.60 spread | 0.76 / 0.59 spread | 516.45  | 4.12 / 3.00 refineLens | 543.53  |
| xyz-294   | 1.31 / 0.84 spread | 2.40 / 0.56 spread | 505.32  | 7.39 / 2.81 spread     | 553.43  |
| xyz-486   | 0.73 / 0.21 ratio  | 1.07 / 0.30 ratio  | 512.31  | 1.73 / 0.56 refineLens | 528.93  |
| desk2-114 | 1.72 / 1.04 spread | 2.69 / 1.02 spread | 509.79  | 4.64 / 2.99 spread     | 552.7   |
| desk2-294 | 2.09 / 1.66 spread | 4.06 / 1.99 spread | 531.77  | 7.52 / 3.97 spread     | 555.95  |
| desk2-486 | 1.24 / 0.67 spread | 1.21 / 0.68 spread | 518.59  | 8.43 / 4.42 spread     | 570.39  |

Medians in the same order were 1.27 / 0.75, 1.81 / 0.63, 6.02 / 3.00 cm / degrees.

### Change from the earlier setup

The old free solve uses the unmodified cached rays and nearest poses. The new free solve changes the reference rays and timing together. The extra fixed ROS control uses the same interpolation and gap guard as the measured RGB controls, with TUM's recommended 525 px convention on both sides. This isolates the calibration choice at fixed timing.

| Query     | Original free             | Revised free              | Fixed ROS           | Fixed RGB          |
| --------- | ------------------------- | ------------------------- | ------------------- | ------------------ |
| xyz-114   | 0.93 / 2.33 spread        | 3.07 / 3.56 count         | 1.14 / 0.67 count   | 1.22 / 0.86 spread |
| xyz-294   | 9.06 / 2.97 spread        | 9.32 / 2.82 spread        | 2.14 / 1.25 rms     | 2.20 / 1.21 count  |
| xyz-486   | 2.27 / 1.92 spread        | 12.46 / 4.85 count        | 1.23 / 0.60 spread  | 1.33 / 0.54 spread |
| desk2-114 | 5.29 / 1.49 spread        | 8.80 / 1.62 spread        | 2.44 / 1.11 spread  | 0.78 / 0.60 spread |
| desk2-294 | 8.90 / 2.25 stability     | 10.85 / 5.73 bundleSpread | 0.72 / 0.84 count   | 2.12 / 1.74 spread |
| desk2-486 | 7.04 / 4.45 spread        | 7.49 / 2.32 spread        | 0.90 / 0.14 spread  | 1.59 / 0.74 spread |
| plant-113 | 26.92 / 3.72 ratio        | 5.07 / 2.55 ratio         | 12.68 / 2.32 spread | 3.20 / 0.98 ratio  |
| plant-324 | 19.98 / 2.25 bundleSpread | 7.31 / 0.97 ratio         | 0.76 / 0.84 ratio   | 2.46 / 0.62 ratio  |
| plant-530 | 20.37 / 5.55 bundleSpread | 14.06 / 3.95 bundleSpread | 5.65 / 1.41 ratio   | 3.09 / 0.86 ratio  |

The original plant errors reproduce. Changing the reference setup reduced those three free-fit errors, but some xyz and desk2 estimates got worse. The ROS approximation often gave lower residuals and a lower median position error with fixed intrinsics (1.23 cm versus 2.12 cm). The data do not support treating the laboratory RGB calibration as a perfect model for registered Kinect points.

### Depth geometry at fixed RGB calibration

The following uses the deduplicated pooled seed where it reached refinement, before final patch adjustment. One seed may fail even if a different seed gets further.

| Query           | 2 px inliers | Hull % | Spread m² | RMS px | Final patch support |
| --------------- | ------------ | ------ | --------- | ------ | ------------------- |
| SIFT xyz-114    | 268          | 62.17  | 0.001235  | 1.13   | —                   |
| SIFT xyz-294    | 210          | 55.48  | 0.000641  | 1.08   | —                   |
| SIFT xyz-486    | 316          | 37.73  | 0.000564  | 1.14   | —                   |
| SIFT desk2-114  | 53           | 47.8   | 0.001636  | 1.29   | —                   |
| SIFT desk2-294  | —            | —      | —         | —      | —                   |
| SIFT desk2-486  | 125          | 54.71  | 0.000801  | 1.18   | —                   |
| SIFT plant-113  | 50           | 14.1   | 0.000432  | 1.06   | 50/116              |
| SIFT plant-324  | 28           | 14.19  | 0.026998  | 1.15   | 39/148              |
| SIFT plant-530  | 46           | 21.5   | 0.018480  | 1.17   | 105/284             |
| XFeat xyz-114   | 302          | 65.7   | 0.001880  | 1.43   | —                   |
| XFeat xyz-294   | 456          | 74.57  | 0.001241  | 1.28   | —                   |
| XFeat xyz-486   | 458          | 70.42  | 0.007578  | 1.29   | 427/1000            |
| XFeat desk2-114 | 162          | 59.28  | 0.001067  | 1.39   | —                   |
| XFeat desk2-294 | 227          | 42.38  | 0.001255  | 1.31   | —                   |
| XFeat desk2-486 | 289          | 58.79  | 0.001319  | 1.34   | —                   |

Five of six XFeat pools failed the 0.0025 m² spread floor despite 162–456 inliers. Even xyz 486, within 0.73 cm and 0.21° at fixed calibration, failed at 427/1000 patches. Its uncorrected patch spread was only 0.000926 m². All three fixed plant poses failed the patch ratio, with 26–43% support. The free plant 530 fit instead failed at σ 11.45 mm. SIFT desk2 294 free failed at σ 8.45 mm.

**Lens calibration helps, but did not solve placement.** I therefore did not treat these sequences as a successful calibration trial or assign accuracies to joint learning, sharing by camera model or plumb lines. Straight lines alone cannot fix the focal scale of an ideal pinhole. Across these nine SIFT queries every fixed RGB pose still exceeded at least one truth tolerance. The more pressing problem is confirmation across distinct, accurately aligned depths. For an approximately front-facing surface of known size, image size scales with focal divided by distance. A 1% focal error produces about 2, 3 or 4 cm axial bias at 2, 3 or 4 m. Spending the entire 2 cm budget on focal gives 1%, 0.67% or 0.5% respectively. At 2.8 m, a 3% error alone can cost 8.4 cm, with only about 2.05 px available at a 287 px focal for 2 cm accuracy. This first-order sensitivity excludes distortion, scan drift and orientation error.

## Adjust camera fallback, measurement only

A rough candidate here means a completed sparse refinement or a subsequent patch iterate. I excluded raw coarse poses, failed sparse lens fits and placeholder identities. The stricter comparison requires reaching patch checks. No preview or storage was implemented. Correct previews require both ≤30 cm and ≤10°. Any suggested pose on an unrelated pair counts as misleading.

| Cases                   | n   | Unsure | Rough | Useful | Reached patches | Useful there |
| ----------------------- | --- | ------ | ----- | ------ | --------------- | ------------ |
| Original development    | 31  | 7      | 2     | 2      | 1               | 1            |
| Three-visit development | 8   | 2      | 2     | 1      | 0               | 0            |
| xyz and desk2           | 6   | 6      | 6     | 6      | 1               | 1            |
| Development positives   | 45  | 15     | 10    | 9      | 2               | 2            |
| Clipped wall control    | 1   | 1      | 0     | 0      | 0               | 0            |
| Plant retrospective     | 3   | 3      | 3     | 3      | 3               | 3            |
| Wrong room              | 8   | 8      | 2     | 0      | 0               | 0            |
| Wrong place             | 6   | 6      | 0     | 0      | 0               | 0            |

On the 45 positive development cases, 30 were correct, 15 uncertain and zero wrong. A broad preview would help 9/10 rough candidates, or 9/15 of positive abstentions. Across the 45 positive and 14 negative cases together, it would suggest 12 poses, nine useful, one outside tolerance and two in unrelated rooms. Including the additional clipped wall makes that 9/16 abstentions. The missed rough pose was the reverse three-visit view at 59.34 cm and 13.30°. The other reverse view was within 21.97 cm and 1.45°. The clipped wall's clipped free candidate would miss by 5.61 m if such failures were shown.

The eight wrong-room controls cycle through the four development rooms with shared layout and decor, using day and IR queries from the preceding room. The six wrong-place controls use public xyz and desk2 queries against those synthetic scans. Two wrong rooms produced misleading refined candidates, both rejected at count. No wrong pair reached patches. Across the development positives a patch-only preview would help just 2/15 abstentions. This small sample cannot establish safety. I would keep failed sparse fits out of automatic placement and avoid offering unrestricted previews.

| Lens  | Wrong-room rough / 8 | Wrong-place rough / 6 | Wrong pairs reaching patches | Wrong accepted |
| ----- | -------------------- | --------------------- | ---------------------------- | -------------- |
| free  | 2                    | 0                     | 0                            | 0              |
| fixed | 2                    | 0                     | 0                            | 0              |
| band  | 1                    | 0                     | 0                            | 0              |
| range | 2                    | 0                     | 0                            | 0              |

## Reproduction and provenance

Only synthetic scenes and already cached public [TUM RGB-D](https://cvg.cit.tum.de/data/datasets/rgbd-dataset) by J. Sturm, N. Engelhard, F. Endres, W. Burgard and D. Cremers, IROS 2012, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
Archives include [xyz](https://cvg.cit.tum.de/rgbd/dataset/freiburg1/rgbd_dataset_freiburg1_xyz.tgz), [desk2](https://cvg.cit.tum.de/rgbd/dataset/freiburg1/rgbd_dataset_freiburg1_desk2.tgz), [plant](https://cvg.cit.tum.de/rgbd/dataset/freiburg1/rgbd_dataset_freiburg1_plant.tgz), [desk](https://cvg.cit.tum.de/rgbd/dataset/freiburg1/rgbd_dataset_freiburg1_desk.tgz).
The offline derivatives include cropping, recolouring, overlays, H.264 compression and downsampled depth. The CPU-only XFeat control uses the existing pinned [Kornia export](https://huggingface.co/kornia/xfeat/tree/1296058905af4117b33e252336f4efa6c01b5beb) and Apache-2.0 implementation and weights documented with hashes in matcher-report.md. No learned matcher was added to the worker.

With the existing cached development inputs, run from tools/live under heavy, four CPUs, 4 GiB address space for the measurements and one thread per numerical library. Use python -m sim.tum_audit, then python -m sim.lens_probe with each of wall, public, dense, baseline, fallback, rooms and places. The audit and solver output only numbers and case, mode and gate labels. No selector changes. Public data cache remains below 3 GB.
