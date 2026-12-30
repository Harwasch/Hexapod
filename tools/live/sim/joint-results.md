# Joint placement, stage 1

**Round 5.** [Keep per-scan refinement](#round-5-final-results). The bent-scan surface gain from freeing every camera was 3.05%. Solving the visits independently retained 98.4% of that gain.

**Round 4.** The default-off switch can add a joint link after live refuses. It cannot reject a live link. The contradiction test failed on a genuine bent walk. Camera corrections helped on bends but missed the saving criterion on ordinary walks. See [TUM](#r1-cross-sequence-revisits), [wrong rooms and RGB](#r2-to-r4-identity-and-contradictions), [camera errors](#r5-camera-and-surface-error), [area estimates](#r6-area-estimates) and [database checks](#what-the-switch-does).

**Round 3.** The joint check rejected all 40 new wrong-room pairs. Fallback preserved 20 wrong live joins. Only 5/36 unspoiled areas passed. No existing on-screen join improved. [Planted trials](#planted-error-12-rooms-and-576-perturbations) · [Wrong rooms](#wrong-room-comparisons) · [Development](#round-3-development) · [Final](#round-3-final-one-run) · [Limits](#what-this-permits)

## Round 2 archive

**Failed on development pair four.** Live joined two different simulated rooms. The joint checker also said same place. The proposed move lost to live on the paired error check, so the wrong live join stood. The run exited 1 there. No decision rules were changed after that result. There were no writes to a place.

### Development

Errors are millimetres at the mean true camera centre, worst millimetres over the eight room corners and rotation in degrees. The joint decision column includes fallback. The trial column shows the unaccepted joint fit. Different rooms have no correct transform. Each pair has two visits of 18 photos. Seconds exclude generation and scoring. Peak MB is the child process high-water mark including generation, imports and both methods.

| Case          | Live and error      | Same place, supporting/held | Joint decision and error | Trial error       | Certified areas, true error | Live/joint s | Peak MB |
| ------------- | ------------------- | --------------------------- | ------------------------ | ----------------- | --------------------------- | ------------ | ------- |
| Shift 60 mm   | Join 48.6/68.1/0.22 | Yes 188/197                 | Keep 48.6/68.1/0.22      | 50.0/61.8/0.13    | 0, —                        | 3.08/4.34    | 246     |
| Shift 80 mm   | Join 69.9/72.3/0.15 | Yes 234/247                 | Keep 69.9/72.3/0.15      | 70.0/72.6/0.16    | 0, —                        | 4.23/4.19    | 253     |
| Size 20% high | Refuse —            | No 7/231                    | Refuse —                 | 170.7/1372.7/0.06 | 0, —                        | 4.84/3.45    | 275     |
| Similar rooms | Wrong join —        | **Wrong yes 51/71**         | Keep wrong join —        | —                 | 0, —                        | 4.18/3.70    | 255     |

**Live wins.** Live had smaller centre error on both shifted visits and smaller worst-corner and rotation error at 80 mm. The 60 mm trial improved the worst corner and rotation. Neither shift met the indoor detail requirement. The inferred-size trial missed the far corner by over a metre. Both methods refused that visit. No areas earned a relative pass, so there are no certified-area truth errors to report.

Mean paired improvements and one-sided uncertainty in millimetres were −0.45 ± 1.71, −0.02 ± 0.76, 37.70 ± 76.27 and −3.13 ± 3.19 in table order. The loss caps each track at 200 mm for the placement comparison only. Uncertainty takes the larger one-sided 95% Student bound from deleting whole regions and deleting whole revisit bursts.

**Why the negative passed.** The rooms share their layout and selected floor, rug and picture textures. The null assumes independent votes with agreement probability at most one half for an unrelated place. Against each rival, only disagreements vote. Hoeffding's inequality and a 1% family error budget require wins minus losses greater than sqrt(2 n ln(100 k)), for n votes and k comparisons including no match. There was no distinct rival. The 51 wins and 20 losses beat the required 25.57 by 5.43. Spatially separated matches on reused material can agree together. The assumed chance bound does not establish a 1% field error rate. The three held reprojection p95s on this pair were 395, 924 and 902 pixels at a 1920-pixel long edge.

### Unrun cases

| Split                 | Cases                                                                                                                                               | Result   |
| --------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- | -------- |
| Remaining development | Dominant moved cabinet, narrow overlap, walk, stationary, wrong place, RGB against LiDAR, ten scans, TUM desk                                       | Stopped  |
| Final                 | Shift 70 mm, size, similar rooms, cabinet, narrow overlap, walk, stationary, wrong place, RGB against LiDAR, ten scans, TUM desk2, xyz, plant, room | Unopened |

### Method and limits

The case lists and seeds in `sim/joint.py` were frozen before scoring. Both methods receive the same T2KF bytes and reported poses. The comparison replaces database reads with in-memory visits and runs the real `place_graph.compare`, `relocalize` matching and `place_graph.optimise` with prior visits fixed and no wall-clock cutoff. The joint fit uses training-only live fits or measured-landmark resection. The full live placement is used only for comparison and fallback.

Two consecutive frames of every six are withheld on both sides. Reference landmarks are separated by alternating 50 cm cells with a 4 cm boundary gap. A 10 cm reference cell contributes at most one held vote. Reusing a query pixel is disallowed. This limits duplicates but cannot prove independence. Three training-derived regions must be separated by at least a metre with triangle height at least 0.5 m. Each needs ten supporting tracks and the total must reach 40.

The area check uses uncentred 3D differences, their p95 and its one-sided 95% binomial order-statistic upper bound, a 2 px reprojection p95 and a refit omitting the region. Missing range counts as unbounded for that track. All four pairs had unbounded 3D upper bounds in all areas. Each area was recorded as **not accurate enough to share detail**. The test cannot observe a bias common to both scans. Shared bias remains **unknown** even if the relative check passes. Survey scoring uses a separate grid of 11 points per axis and the hidden frame transforms.

For TUM the planned inputs use disjoint time windows, unrelated yaw and translation, independent seeded linear drift ending at 24 mm, up to 0.008 radians yaw drift and 2 mm per-axis position noise. Nearest depth and motion capture timestamps, nominal 525 px focal length and handheld tracking introduce truth errors. The harness reports maximum time mismatches for each pair. No Kinect data were scored. Ten-scan cost, true RGB-only joins and long-walk performance remain unverified.

### Reproduction

From `tools/live`, with both locked Python 3.12 environments available, run `heavy python -m sim.joint falsify` with the live interpreter and the API dependencies on `PYTHONPATH`. Use one numerical thread and one case worker. The sandbox lacked a systemd user bus, so `heavy` used its low-priority fallback. The harness exits immediately on a wrong-room join or a biased certification.

## Round 3 protocol, fixed before measurement

The round 2 run above remains a failure. The following plan replaces its rules only for round 3. Record every failure and continue. Score planted errors and negatives, finish development, then run the unopened final split once. All inputs are simulated or public. Indexing starts at zero.

### Cases and truth

- New ordinary rooms use seeds 31001, 31002, 31003, 31004, 31005, 31006. Sparse rooms use 32001, 32002, 32003 and remove texture from large background surfaces. Repeated rooms use 33001, 33002, 33003 and repeat the same furniture and texture at regular spacing. Two walks of 18 views each. The clean control uses noisy RGB and depth, independently framed local motion without extra drift and the original placement. This isolates planted error from unrelated drift. Only the measuring harness knows the relation between frames.
- Recheck the same held photographs at 0 and at 20, 30, 40, 60, 80, 150 mm along each of +X, −X, +Y, −Y, +Z, −Z. Also yaw ±0.5°, ±1°, ±2° about the mean query centre. The errors enter the displayed placement, including the leave-out placements. No new solve or rematching for rigid trials. A constant change in local coordinates would cancel in registration. Separately change the reported path linearly from zero to each of the six displacements along +X and rerun the solve, keeping images and depth unchanged. The two old development shifts and final shift become growing bends with their original seeds and sizes.
- Score the largest error over the area's observed far points under the known transforms, including the time-dependent path offset at the contributing query frames. Use the same held observations to challenge the original placement. Count a catch only when no claimed bound is beaten by truth and the perturbed result does not win over the original. Break out absent evidence, overconfident bounds and better-than-original verdicts. Report useful clean passes over all three areas per room. “Reliable” below requires every tested room and direction at that size and above, with useful clean passes in that room type. This is a finite challenge, not population calibration.
- The 20 shared-material negatives use 34001 through 34020 inclusive. The 20 layout-only negatives use 35001 through 35020 inclusive. Same room dimensions, furniture layout and poses protocol as the ordinary walks. The first set shares floor, rug and one picture. Other textures use seed plus 1000. Real live comparison retains its shortlist, agreement and graph. Log all joins with raw fit statistics. Keep the identity verdict, proposal and eventual live fallback distinct.
- Development seeds 18031…18042 and final seeds 27181…27194 keep the order in `sim/joint.py`. Additional development corridor 36001 spans 60 m with two overlapping reference visits and a through walk, 40 photos each. Score both ends separately since centre error hides yaw. Independent per-visit generators use (room seed, visit). TUM keeps the earlier timing and drift protocol. No tolerance changes from development or final outcomes.

### Changed rules and reasons

1. **Contradictions.** Sample smooth held depth in the reference against nearby held query views independently of feature matches. Reproject textured patches, reject occlusions and require axial agreement within the existing 100 mm identity radius on measured pairs. Compare zero-mean normalized intensities so gain and brightness cancel. Allow two pixels of local search at a 320 px long edge for sampling and pose error. Require standard deviation at least 8 grey levels (over twice the simulated image noise) and correlation above 0.5 (midway between independent and identical). Collapse repeated patches into one median per half-metre surface cell. Require a strict majority of agreeing cells in each of the three regions, at least three testable cells per region so a single changed cell can be outvoted. A contradicting region vetoes the match. Missing context is a refusal. For RGB-only queries there is no reliable occlusion test, so require positive appearance support and keep depth accuracy unknown.
2. **Chance and aliases.** Keep the 40 distinct held tracks, 10 per separated region and training-only alternatives. Change the null and head-to-head votes to one majority per occupied half-metre landmark cell. Use the exact one-sided binomial tail under equal odds with a 1% family budget divided across rivals and the null. With an overlapping repeated-room rival, demand distinguishing evidence across regions rather than a single decoration. This remains a model of chance, not a guarantee of independence. Identical visible rooms without a unique connection are unidentifiable. Refuse an unresolved competing route.
3. **Area displacement.** Estimate the signed offset and small rotation of the discrepancies in the fixed displayed frame by robust regression on independent depth tracks. Evaluate their combined effect at the area's outer observations. Never move a camera or subtract the field to score it. Also measure held depth disagreement at smooth overlapping surfaces and retain burst-level error so a bend cannot average away. Use fixed-seed whole-group bootstrap weights on both camera bursts and half-metre landmark cells, with 256 draws and a one-sided 95th percentile. Insufficient spatial or temporal support yields unknown. Report the bound in mm. Keep the worse leave-one-region-out check, the 2 px coherent reprojection check at 1920 width and 20/50 mm indoor/outdoor limits. These concern relative placement only. Shared bias stays unknown.
4. **Outliers.** Count disagreements in every area, including missing-range ray checks where possible. Distinct tracks supporting another coherent displacement block detail even if the main majority fits. Retain the paired, burst/region jackknife gain test and unchanged live fallback. A rigid move cannot repair a wrong size.
5. **Blocks.** Above 80 inputs, partition training factors into overlapping camera blocks of at most 80 cameras. Each factor contributes once. Eliminate private 3D points locally, solve the shared sparse camera system together, then back-substitute point changes. Shared camera indices connect the blocks, avoiding accumulated independent pairwise moves. Refuse a disconnected layout or resource stop. Report actual process peaks including image data, matching and the live baseline. Four case workers maximum with single-threaded numerical libraries.

### Implementation choices fixed before running

- A picture spans four mesh boxes (15–18). Copy all four for the new shared-material set, including the visible front. For the old alike seeds retain the exact original backing (15 only) to replay the failure. The layout-only set keeps geometry, materials' base colours and lighting, but changes every random pattern. Sparse cases flatten the floor, walls and rug. Repeated cases use a row of identical cabinets.
- Use the nearest held reference by camera centre and viewing direction for each held query. Compare 11×11 patches on smooth cells, including those with no descriptor match. Keep the depth-only check separate from texture. For the cell null count ties against the placement. For rivals compare only exclusive support, requiring a winning cell in each region. The triangle and minimum support tests stay unchanged. Insufficient distinguishing overlap is a refusal even when a route looks plausible.
- Require at least ten measured tracks, three cells and three bursts on both sides for a numerical area bound. Two observations would give only one interval. Use 15 mm as the depth noise scale from the bundle, three robust scales for outliers, and three distinct outliers within two depth noise scales of a common residual for a coherent veto. Report ray disagreements for missing depths. Bootstrap with independent exponential weights per whole group (seed 0), preserving the design rank. Take the maximum of the measured field and its 95th percentile, signed burst offsets, smooth depth offsets and leave-out displacement. Check the coherent field's reprojection p95 to avoid grading unrelated descriptor mismatches. A finite estimate alone never certifies an area without identity, range and coverage.
- For each perturbed path use the candidate against the original placement on that same reported path. Report when the candidate beats it. For a bend that can be a real improvement over a now imperfect reference. For scoring use the worst relative displacement at the held observations, since a rigid correction cannot straighten the path. Count missing or unbounded trials separately so refusal alone cannot establish sensitivity. On the broader comparison also show centre and corner errors in the independent survey frame. All relative bounds exclude common bias.
- Split the large solve at 40 distinct reference cameras (one stored visit's maximum) or 80 total cameras. Check the block overlap graph by shared camera IDs, and require 12 stable training tracks per visit as in the pair solver. A visit without a usable connection invalidates the whole solve. Use the same soft-L1 pixel, range, anchor and motion losses with sparse Schur steps, stopping on fractional cost change below 1e−5 or refusing at 30 iterations. If a leave-out variant loses its connection the corresponding detail bound is unavailable.

### Development correction before the second planted run

**Failed first diagnostic.** The static field with a median per burst caught 432/432 translations by the no-understatement rule. It understated one or more areas on six rotations and 35 bends, including 10/12, 11/12 and 11/12 at 60, 80 and 150 mm. None of those areas passed detail. Clean passes were 4/18 ordinary, 2/9 sparse and 0/9 repeated. On sparse 32003 at 20 mm the candidate beat the original transform on the already bent path. These are development observations. The final cases remain unopened.

- A static field and burst medians estimate the middle of a moving signal. To measure the extremes add a free 3-vector slope against query acquisition order, centred and scaled by the observed span. Keep offset, small rotation and slope together in every grouped draw. Score all held point/time pairs, including those lacking a second depth. A singular design gives no bound. Propagate each camera's existing 2 px and 15 mm measurement scales through its ray to weight the 3D regression. Uniform XYZ weights gave the noisy depth axis as much influence as well-constrained transverse observations. There is no new error threshold, direction, size, seed-specific branch or change to the solve.
- A genuinely unspoiled comparator requires the original camera path too. For bends, reconstruct the same held observations in the original reported cameras in the scorer only. Apply the identical paired gain test against that control. Also report every win against the original transform on the bent path. For rigid trials the two baselines coincide. The checker receives only reported observations and placements. Ground truth stays outside the solver.

### Survey scoring clarification before the live comparisons

For the full comparison, the fixed centre, corner and rotation survey describes the displayed rigid transform. For each held area also transport its observed reference point through the two true camera poses at that track's times, then through the two reported poses and the candidate. This separately scores actual relative surface displacement including drift on **both** walks, the planting and any scale error. An angular or translation error in local tracking need not appear in the rigid transform's survey score. No true pose enters the solver or checker. The planted set has no other drift so its direct formula already gives this quantity.

## Round 3 results

### Planted error, 12 rooms and 576 perturbations

Each nonzero cell gives **caught / trials**. Parentheses give four counts in order. The first is catches with all three numerical bounds. The second is trials with no numerical bound anywhere. The third is trials with at least one understated bound. The fourth is wins over the clean placement. The first fraction includes abstentions, so use the first parenthesis count to judge coverage. Translations and end-to-end bends are in mm, rotations in degrees. The clean row counts good areas passed, with all three areas per room in the denominator.

| Planted   | Ordinary            | Sparse              | Repeated            |
| --------- | ------------------- | ------------------- | ------------------- |
| control 0 | 5/18 areas          | 0/9 areas           | 0/9 areas           |
| shift 20  | 36/36 (36, 0, 0, 0) | 18/18 (12, 0, 0, 0) | 18/18 (18, 0, 0, 0) |
| shift 30  | 36/36 (36, 0, 0, 0) | 18/18 (12, 0, 0, 0) | 18/18 (18, 0, 0, 0) |
| shift 40  | 36/36 (36, 0, 0, 0) | 18/18 (12, 0, 0, 0) | 18/18 (18, 0, 0, 0) |
| shift 60  | 36/36 (36, 0, 0, 0) | 18/18 (12, 0, 0, 0) | 18/18 (18, 0, 0, 0) |
| shift 80  | 36/36 (36, 0, 0, 0) | 18/18 (12, 0, 0, 0) | 18/18 (18, 0, 0, 0) |
| shift 150 | 36/36 (36, 0, 0, 0) | 18/18 (11, 0, 0, 0) | 18/18 (17, 0, 0, 0) |
| yaw 0.5   | 11/12 (11, 0, 1, 0) | 6/6 (4, 0, 0, 0)    | 6/6 (6, 0, 0, 0)    |
| yaw 1     | 11/12 (11, 0, 1, 0) | 6/6 (4, 0, 0, 0)    | 6/6 (6, 0, 0, 0)    |
| yaw 2     | 11/12 (11, 0, 1, 0) | 6/6 (4, 0, 0, 0)    | 6/6 (6, 0, 0, 0)    |
| bend 20   | 6/6 (6, 0, 0, 0)    | 3/3 (2, 0, 0, 0)    | 3/3 (3, 0, 0, 0)    |
| bend 30   | 6/6 (6, 0, 0, 0)    | 3/3 (2, 0, 0, 0)    | 3/3 (3, 0, 0, 0)    |
| bend 40   | 6/6 (6, 0, 0, 0)    | 3/3 (2, 0, 0, 0)    | 3/3 (3, 0, 0, 0)    |
| bend 60   | 6/6 (6, 0, 0, 0)    | 3/3 (2, 0, 0, 0)    | 3/3 (3, 0, 0, 0)    |
| bend 80   | 6/6 (6, 0, 0, 0)    | 3/3 (2, 0, 0, 0)    | 3/3 (3, 0, 0, 0)    |
| bend 150  | 6/6 (6, 0, 0, 0)    | 3/3 (2, 0, 0, 0)    | 3/3 (3, 0, 0, 0)    |

### Unspoiled controls

Each area shows bound in mm / disagreeing tracks in percent. A c marks a coherent second group, ✓ a relative pass. A dash means unknown. True displacement is zero.

| Seed  | Identity                       | Areas 1 · 2 · 3                           |
| ----- | ------------------------------ | ----------------------------------------- |
| 31001 | yes                            | 19.03/4.0✓ · 28.95/14.8c · 26.28/17.4c    |
| 31002 | yes                            | 14.49/4.0✓ · 21.05/13.3c · 27.54/13.4     |
| 31003 | yes                            | 16.09/4.7✓ · 17.66/8.6c · 22.11/10.3      |
| 31004 | yes                            | 21.29/0.0 · 27.88/9.8c · 35.21/10.0       |
| 31005 | yes                            | 10.48/1.4✓ · 27.05/17.7 · 15.42/8.6c      |
| 31006 | yes                            | 14.96/5.4✓ · 36.11/15.6 · 17.70/17.1c     |
| 32001 | yes                            | 34.92/17.4c · 61.63/37.5 · 17.99/0.0      |
| 32002 | insufficient separated regions | 25.06/8.6c · 48.70/24.1 · —/100.0         |
| 32003 | yes                            | 20.65/6.6 · 131.63/20.0 · 16.35/4.8       |
| 33001 | rival or no overlap            | 12.73/50.4c · 3438.11/45.9c · 36.45/10.7  |
| 33002 | rival or no overlap            | 21.98/52.4c · 17.61/38.8c · 3626.45/45.5c |
| 33003 | rival or no overlap            | 2010.64/36.8 · 4044.52/48.1 · 11.60/31.4c |

### Every understated area

| Seed  | Kind | Size and sign | Area | Bound mm | Truth mm | Disagree % | Pass |
| ----- | ---- | ------------- | ---- | -------- | -------- | ---------- | ---- |
| 31001 | yaw  | −0.5°         | 3    | 51.162   | 51.415   | 17.4       | No   |
| 31001 | yaw  | −1°           | 3    | 102.199  | 102.828  | 18.2       | No   |
| 31001 | yaw  | −2°           | 3    | 204.172  | 205.649  | 29.8       | No   |

**Smallest reliable catch.** Ordinary rooms caught 20 mm translations and 20 mm end-to-end bends through the largest tested sizes, with no reliable yaw threshold, while sparse and repeated rooms established no useful threshold because neither passed any clean area.

**Read the three counts together.** The 573/576 catches include 50 trials with missing estimates. Only 5/36 clean areas passed. Across the scored sets in rounds 3 and 4, 0/1,587 areas known to exceed 20 mm passed. In the two round 3 comparison splits, 11/28 finite estimates were too low. The archived “bound” is an estimate.

There were 523 catches with all three estimates. Of 1,728 perturbed areas, 1,678 had a finite estimate and three understated the displacement. All three misses came from turning the same walk in the same direction. Their bounds missed truth by 0.253, 0.629 and 1.477 mm. No perturbed area earned a relative pass. This includes small corrections that would still have been within tolerance. No perturbed placement beat the clean control. Only 32003 at a 20 mm bend beat the original transform **on the already bent path**. A 95% resampling bound is an estimate, with no guarantee of simultaneous coverage across all places or sizes.

**False alarms.** The checker rejected 31/36 good areas. Of the 13 ordinary misses, ten exceeded the bound threshold and the other three had a coherent second group. The two sparse visits that passed identity each lost two areas on the bound and one on reprojection. Sparse 32002 lacked separated support. None of the three repeated visits cleared the rival and chance test. In the perturbed trials 32002 always lacked at least one numerical bound, as did 32003 and 33003 under a 150 mm shift in −Z. The coverage and common bias limitations make a centimetre promise unsafe.

### Wrong-room comparisons

| Shared content                             | Real live joins | Joint identity | Joint proposals | Wrong joins left on screen |
| ------------------------------------------ | --------------- | -------------- | --------------- | -------------------------- |
| Worst case, layout, floor, rug and picture | 20/20           | 0/20           | 0/20            | 20/20                      |
| Layout only                                | 0/20            | 0/20           | 0/20            | 0/20                       |

**All 20 live joins were failures.** Every one of the 40 negative pairs contradicted at least one held region. Nine of the shared-material cases cleared the other identity gates and failed on that veto. Ten failed the cell or rival test and one lacked separated support. All 20 layout-only pairs failed the 40-track gate. A high fraction can come from many agreeing pairs on the same material. Live's agreement fit reports a fraction of supporting pair weight, while the pooled fit reports a fraction of correspondences. The following table lists every join using the actual winning live fit statistics. No joint fit earned identity.

| Seed  | Method | Inliers | Fraction | RMS mm | Spread m | Agreeing/tested cells | Joint reason                   |
| ----- | ------ | ------- | -------- | ------ | -------- | --------------------- | ------------------------------ |
| 34001 | Live   | 7101    | 0.914    | 24.75  | 0.616    | 8/29 · 7/19 · 6/11    | contradicting region           |
| 34002 | Live   | 8108    | 0.905    | 24.94  | 0.604    | 11/34 · 9/21 · 3/11   | rival or no overlap            |
| 34003 | Live   | 7697    | 0.897    | 25.65  | 0.611    | 12/30 · 9/22 · 2/9    | rival or no overlap            |
| 34004 | Live   | 6409    | 0.948    | 27.88  | 0.598    | 4/14 · 13/24 · 11/27  | insufficient separated regions |
| 34005 | Live   | 8555    | 0.973    | 26.72  | 0.756    | 0/7 · 8/22 · 14/37    | contradicting region           |
| 34006 | Live   | 5965    | 0.944    | 32.31  | 0.674    | 10/26 · 9/25 · 1/5    | rival or no overlap            |
| 34007 | Live   | 7200    | 0.948    | 27.28  | 0.774    | 3/14 · 11/22 · 12/37  | contradicting region           |
| 34008 | Live   | 6443    | 0.891    | 27.12  | 0.707    | 1/10 · 12/20 · 12/32  | contradicting region           |
| 34009 | Live   | 6395    | 0.946    | 27.33  | 0.703    | 10/33 · 10/23 · 1/10  | contradicting region           |
| 34010 | Live   | 6132    | 0.955    | 26.38  | 0.657    | 12/34 · 11/22 · 1/7   | rival or no overlap            |
| 34011 | Live   | 1331    | 0.617    | 17.40  | 0.535    | 16/35 · 9/20 · 1/8    | contradicting region           |
| 34012 | Live   | 5852    | 0.953    | 27.83  | 0.645    | 5/12 · 15/41 · 10/16  | rival or no overlap            |
| 34013 | Live   | 6493    | 0.976    | 25.58  | 0.774    | 12/33 · 14/22 · 2/9   | contradicting region           |
| 34014 | Live   | 6044    | 0.931    | 24.96  | 0.700    | 10/33 · 10/20 · 2/8   | rival or no overlap            |
| 34015 | Live   | 6205    | 0.940    | 27.65  | 0.686    | 4/9 · 11/20 · 10/34   | rival or no overlap            |
| 34016 | Live   | 7030    | 0.939    | 28.13  | 0.656    | 12/29 · 9/17 · 3/9    | rival or no overlap            |
| 34017 | Live   | 7396    | 0.952    | 28.40  | 0.686    | 9/33 · 7/22 · 1/5     | rival or no overlap            |
| 34018 | Live   | 6815    | 0.909    | 26.40  | 0.640    | 11/29 · 14/23 · 1/11  | rival or no overlap            |
| 34019 | Live   | 5547    | 0.955    | 27.69  | 0.695    | 1/8 · 11/22 · 16/35   | contradicting region           |
| 34020 | Live   | 5549    | 0.898    | 26.10  | 0.610    | 12/34 · 10/25 · 1/7   | contradicting region           |

### How to read the two splits

Centre / worst corner in mm and turn in degrees refer to the fixed survey, with a dash for a refused placement or no true correspondence. “Keep” leaves the exact live join on screen. “Refuse” preserves live's refusal. “Propose” is a new rigid placement that beat the paired uncertainty. “Joint fit” also shows the discarded candidates. Identity is independent of the gain check. The pass column lists the area number followed by bound / true relative error in mm for the candidate, even if kept off screen. It says nothing about the absolute accuracy of the place. All other areas are **not accurate enough to share detail**. Shared bias is **unknown** for every area.

Each diagnostic area gives its numerical bound / true relative error in mm / disagreeing tracks in percent, with c for a coherent group and ✓ for a relative pass. An absent estimate gives no permission to share detail. Cell counts show agreeing / compared. Cases are sorted by seed. Seconds exclude generation and scoring. Peak decimal MB is the whole fresh case process including imports, image generation, live and joint. Measurements include contention from up to three other cases. The live run uses the actual shortlist, visual fits, comparison and optimiser without a time cutoff. Scan and keyframe reads are supplied in memory. Every visit uses the same stored photos for both methods.

### Block correction before repeating development

The initial 10×12 development run refused at 30 iterations (16.32/15.82 s, 338 MB). At the last accepted step the objective still decreased by 1.3051×10⁻⁵ relative, above the fixed 10⁻⁵ convergence threshold. The initial corridor fit had fewer than 40 active reference cameras after withholding and matching. The solver packed both visits into one block, so it did not exercise a connection between blocks. Live / joint fit errors at −30 m and +30 m were 31.04/21.86 mm and 33.01/21.82 mm respectively (42.71/16.55 s, 358 MB). Identity failed the separated-region test and the fit stayed off screen.

- Keep 10⁻⁵ and the same robust objective. Allow up to 100 steps in the large solve. Iteratively reweighting a robust loss takes extra steps when points in the tails move slowly. Shorten a step if the objective increases and refuse stalled or unfinished solves. The caller's deadline still wins.
- Start a new block at every reference visit boundary, even for short visits. Otherwise two disconnected visits could share an owner simply because their surviving camera counts fit in memory. Require a path of shared cameras between the resulting blocks and keep the 40 reference / 80 total caps. Repeat the whole development split. Nothing in either rule affects the 36-photo planted or wrong-room sets.

### Round 3 development

TUM desk used the nearest depth and tracking timestamps with maximum gaps of 18.82 and 3.61 ms. A moving handheld camera, calibration error and the injected drift limit how much to read into these numbers. TUM corners are the ±1 m box about the true mean camera centre.

| Seed and case   | Photos | Live                | Identity and held | Joint display          | Joint fit         | Pass (bound/truth) | Live/joint s | MB  |
| --------------- | ------ | ------------------- | ----------------- | ---------------------- | ----------------- | ------------------ | ------------ | --- |
| 18031 bend60    | 2×18   | join 29.9/40.0/0.13 | yes 188/197       | keep 29.9/40.0/0.13    | 26.0/37.0/0.14    | 0                  | 6.20/5.46    | 249 |
| 18032 bend80    | 2×18   | join 33.9/37.3/0.17 | yes 234/247       | keep 33.9/37.3/0.17    | 34.5/37.6/0.15    | 0                  | 6.15/5.24    | 249 |
| 18033 scale     | 2×18   | refuse —            | no 7/231          | refuse —               | 170.7/1372.7/0.06 | 0                  | 6.69/4.62    | 248 |
| 18034 alike     | 2×18   | join —              | no 51/71          | keep —                 | —                 | 0                  | 5.21/4.26    | 249 |
| 18035 furniture | 2×18   | refuse —            | no 134/187        | refuse —               | 909.4/912.6/0.24  | 0                  | 6.80/5.89    | 275 |
| 18036 narrow    | 2×18   | join 23.8/23.8/0.00 | no 9/32           | keep 23.8/23.8/0.00    | 22.3/24.9/0.08    | 0                  | 4.09/4.73    | 257 |
| 18037 walk      | 2×40   | join 24.0/30.7/0.12 | yes 466/486       | keep 24.0/30.7/0.12    | 24.7/33.0/0.14    | 0                  | 10.62/9.91   | 297 |
| 18038 spot      | 2×18   | join 23.2/57.8/0.42 | no 343/349        | keep 23.2/57.8/0.42    | 23.2/59.0/0.39    | 0                  | 5.90/5.08    | 255 |
| 18039 wrong     | 2×18   | refuse —            | no 0/0            | refuse —               | —                 | 0                  | 5.30/3.91    | 254 |
| 18040 rgb       | 2×18   | refuse —            | yes 259/273       | propose 16.7/32.5/0.22 | 16.7/32.5/0.22    | 0                  | 1.07/4.60    | 243 |
| 18041 ten       | 10×12  | join 8.8/9.8/0.01   | yes 491/533       | keep 8.8/9.8/0.01      | 12.0/23.2/0.12    | 0                  | 15.57/21.57  | 338 |
| 18042 desk      | 2×18   | refuse —            | no 41/73          | refuse —               | 27.9/32.9/0.22    | 0                  | 7.04/6.52    | 283 |
| 36001 corridor  | 3×40   | join 25.4/31.8/0.02 | no 837/873        | keep 25.4/31.8/0.02    | 17.1/34.4/0.04    | 0                  | 42.49/16.92  | 358 |

| Seed  | Start     | Verdict or reason              | Gain / uncertainty mm | Areas 1 · 2 · 3                                              | Agreeing/tested cells   |
| ----- | --------- | ------------------------------ | --------------------- | ------------------------------------------------------------ | ----------------------- |
| 18031 | automatic | no clear gain over today       | 0.45 / 2.85           | 34.78/25.59/5.3 · 42.21/34.75/8.5 · 41.31/34.36/14.0c        | 7/8 · 23/23 · 25/25     |
| 18032 | automatic | no clear gain over today       | 0.08 / 1.87           | 31.59/17.25/14.8 · 30.88/19.09/12.1c · 26.34/22.62/2.0       | 24/24 · 30/30 · 7/8     |
| 18033 | resection | fewer than 40 held tracks      | 37.70 / 76.27         | —/1031.28/98.8 · —/1330.71/96.6 · —/1097.26/95.2             | 1/15 · 6/28 · 6/27      |
| 18034 | candidate | rival or no overlap            | -3.13 / 3.19          | —/—/14.8 · —/—/50.0 · 81.32/—/16.7                           | 10/25 · 10/34 · 3/8     |
| 18035 | candidate | insufficient separated regions | 133.25 / 108.63       | 59.23/899.75/30.0c · 61.94/899.77/25.4c · 72.70/899.81/30.4c | 5/6 · 7/9 · 8/19        |
| 18036 | candidate | fewer than 40 held tracks      | 1.28 / 3.57           | —/19.22/66.7 · —/24.24/100.0 · —/19.25/57.1                  | 1/1 · 0/0 · 4/6         |
| 18037 | automatic | no clear gain over today       | 0.57 / 0.82           | 22.46/13.22/3.7 · 18.08/13.81/11.6c · 25.58/11.54/20.8c      | 14/15 · 38/38 · 26/26   |
| 18038 | automatic | insufficient separated regions | -0.55 / 1.54          | 31.71/29.51/3.7 · —/20.71/7.3c · —/31.81/12.6c               | 24/24 · 18/18 · 29/29   |
| 18039 | —         | insufficient stable matches    | 0.00 / —              | —                                                            | —                       |
| 18040 | resection | propose                        | 175.45 / 8.05         | —/17.71/3.1 · —/18.25/5.4 · —/20.91/6.3                      | 9/9 · 26/26 · 24/24     |
| 18041 | automatic | no clear gain over today       | -3.83 / —             | —/51.37/6.8 · —/61.09/20.2c · —/56.61/16.2                   | 10/10 · 30/30 · 25/25   |
| 18042 | candidate | insufficient separated regions | 97.89 / —             | —/28.94/43.1 · —/—/100.0 · —/17.58/37.5                      | 5/7 · 0/0 · 6/6         |
| 36001 | automatic | insufficient separated regions | 1.90 / 4.76           | —/78.74/9.5 · 126.55/63.60/3.6 · 150.75/115.52/3.7c          | 113/113 · 88/88 · 85/85 |

**What changed on screen.** Only the RGB-only revisit gained a placement. It has no independent depth bound. No existing live join improved. The bent walks and ordinary walk had no gain beyond uncertainty. Live had the smaller centre and corner errors on bend80, the walk and the ten-scan place. It won on turn for bend60, on corner and turn for narrow overlap and the corridor, and on the corner for the stationary scan. The stationary visit and narrow overlap lacked separated or sufficient evidence despite live's joins.

**Failures.** The round 2 counterexample 18034 now fails both the cell comparison and appearance. Its false live join remains (1,448 inliers, fraction 1.000, 25.02 mm RMS, 0.919 m spread). The dominant moved cabinet attracted the fit by about 0.9 m. All three local estimates understated the actual error. Coherent disagreement and insufficient separated support prevented a claim. Both methods missed this real revisit and TUM desk. Scale and wrong place were correctly refused. No development area passed.

**Blocks.** The corrected ten-scan solve connected nine blocks. With only two held bursts per short visit it could not bound the paired gain or detail. At −30 and +30 m in the corridor the two-block candidate missed by 33.01 and 21.82 mm, versus 31.04 and 21.86 mm live. It improved the centre while worsening the worst corner. The long, nearly collinear evidence did not establish three separated regions. It kept live at both ends. All eleven smaller development cases reproduced their verdicts and measurements exactly apart from time and memory.

Development is closed. The final split uses the rules above once with no changes from its results.

### Round 3 final, one run

TUM maximum depth / tracking gaps in ms were desk2 17.98/5.51, xyz 16.34/4.96, plant 15.95/46.14 and room 17.65/4.58. These timings, the nominal intrinsics and handheld tracking uncertainty limit ground truth, especially for plant. The nominal survey corners again use the ±1 m box.

| Seed and case   | Photos | Live                | Identity and held | Joint display         | Joint fit         | Pass (bound/truth) | Live/joint s | MB  |
| --------------- | ------ | ------------------- | ----------------- | --------------------- | ----------------- | ------------------ | ------------ | --- |
| 27181 bend70    | 2×18   | join 39.4/44.4/0.15 | yes 204/222       | keep 39.4/44.4/0.15   | 40.1/41.1/0.03    | 0                  | 5.87/4.77    | 249 |
| 27182 scale     | 2×18   | refuse —            | no 78/262         | refuse —              | 147.2/1347.5/0.54 | 0                  | 6.43/4.25    | 248 |
| 27183 alike     | 2×18   | join —              | no 63/83          | keep —                | —                 | 0                  | 5.92/4.81    | 249 |
| 27184 furniture | 2×18   | refuse —            | no 158/221        | refuse —              | 906.9/918.5/0.13  | 0                  | 7.11/6.16    | 251 |
| 27185 narrow    | 2×18   | join 15.1/61.2/0.50 | no 0/0            | keep 15.1/61.2/0.50   | —                 | 0                  | 5.13/4.45    | 253 |
| 27186 walk      | 2×40   | join 3.1/23.1/0.20  | yes 425/447       | keep 3.1/23.1/0.20    | 4.8/7.8/0.04      | 0                  | 16.43/10.20  | 299 |
| 27187 spot      | 2×18   | join 18.7/63.8/0.46 | yes 315/325       | keep 18.7/63.8/0.46   | 19.4/61.6/0.42    | 0                  | 5.35/5.30    | 274 |
| 27188 wrong     | 2×18   | refuse —            | no 0/0            | refuse —              | —                 | 0                  | 4.55/4.12    | 252 |
| 27189 rgb       | 2×18   | refuse —            | yes 302/315       | propose 8.5/19.6/0.11 | 8.5/19.6/0.11     | 0                  | 0.95/4.20    | 250 |
| 27190 ten       | 10×40  | join 10.8/19.9/0.11 | yes 1137/1201     | keep 10.8/19.9/0.11   | 9.1/16.7/0.10     | 0                  | 107.56/61.50 | 627 |
| 27191 desk2     | 2×14   | refuse —            | no 0/0            | refuse —              | —                 | 0                  | 4.26/3.22    | 308 |
| 27192 xyz       | 2×14   | refuse —            | no 78/92          | refuse —              | 20.4/25.9/0.35    | 0                  | 5.20/5.14    | 313 |
| 27193 plant     | 2×10   | refuse —            | no 0/0            | refuse —              | —                 | 0                  | 2.71/2.20    | 266 |
| 27194 room      | 2×10   | refuse —            | no 0/0            | refuse —              | —                 | 0                  | 2.38/2.25    | 266 |

| Seed  | Start     | Verdict or reason              | Gain / uncertainty mm | Areas 1 · 2 · 3                                          | Agreeing/tested cells |
| ----- | --------- | ------------------------------ | --------------------- | -------------------------------------------------------- | --------------------- |
| 27181 | automatic | no clear gain over today       | -2.06 / 9.23          | 45.84/41.92/10.5 · 56.28/45.41/21.6 · 51.50/50.04/15.4c  | 11/13 · 25/25 · 30/30 |
| 27182 | resection | rival or no overlap            | 43.74 / 132.35        | —/950.06/72.2 · —/1158.82/65.5 · —/1247.06/78.3          | 2/16 · 11/41 · 13/28  |
| 27183 | candidate | insufficient separated regions | -7.75 / 5.51          | 48.09/—/2.9 · 80.76/—/20.7 · —/—/73.7                    | 3/8 · 13/22 · 10/35   |
| 27184 | candidate | insufficient separated regions | 132.74 / 94.81        | 29.24/910.97/12.9c · 78.46/917.37/41.7c · —/914.24/26.7c | 2/2 · 10/18 · 3/6     |
| 27185 | —         | bundle did not converge        | 0.00 / —              | —                                                        | —                     |
| 27186 | automatic | no clear gain over today       | -0.66 / 4.40          | 37.39/38.80/3.9 · 42.56/51.49/14.3c · 45.16/44.43/15.4c  | 15/15 · 36/36 · 27/27 |
| 27187 | automatic | no clear gain over today       | 0.08 / 0.16           | 39.71/46.13/9.0c · 31.55/29.49/11.6c · —/33.40/5.2       | 20/20 · 17/17 · 18/19 |
| 27188 | —         | insufficient stable matches    | 0.00 / —              | —                                                        | —                     |
| 27189 | resection | propose                        | 171.19 / 8.49         | —/31.34/5.3 · —/29.41/3.7 · —/23.71/2.7                  | 35/35 · 31/31 · 9/9   |
| 27190 | automatic | no clear gain over today       | -4.16 / 4.50          | 39.73/47.28/8.8c · 42.78/45.03/22.1c · 53.33/60.14/14.5c | 13/13 · 36/36 · 26/26 |
| 27191 | —         | bundle did not converge        | 0.00 / —              | —                                                        | —                     |
| 27192 | candidate | insufficient separated regions | 146.96 / —            | —/22.33/16.7 · —/19.82/50.0 · —/—/100.0                  | 6/6 · 2/3 · 0/0       |
| 27193 | —         | insufficient stable matches    | 0.00 / —              | —                                                        | —                     |
| 27194 | —         | no seed                        | 0.00 / —              | —                                                        | —                     |

**What the checks missed.** The 70 mm bend, ordinary walk and stationary scan failed to show a paired gain beyond uncertainty. Live had smaller centre error in all three. Their joint trials improved the survey corner and turn. On the walk the joint fit's worst survey corner was only 7.8 mm, yet local drift left estimated bounds below true relative displacement in areas 1 and 2 (37.39 vs 38.80 mm and 42.56 vs 51.49 mm). The stationary visit also understated area 1 (39.71 vs 46.13 mm). All three failed the detail threshold.

**Failures and refusals.** The wrong live join at 27183 remained on screen (2,481 inliers, fraction 1.000, 26.20 mm RMS, 0.905 m spread). On the cabinet the first two bounds missed roughly 0.9 m of actual displacement. The third was unknown. Coherent groups and the regional check blocked detail and the join. Both methods missed that revisit. Joint failed to converge on narrow overlap, preserving live's placement. Both methods refused all four TUM revisits. Joint did not converge on desk2, lacked separated evidence on xyz, lacked stable training matches on plant and had no starting fit on room. The wrong place and 20% size error were correctly refused. The RGB-only scan gained a rigid placement, with no measured query depth. Its 19.6 mm survey corner does not entitle it to a local claim.

**Ten scans of 40 photos.** Nine blocks connected. Live took 107.56 s and the additional joint solve took 61.50 s. The whole case peaked at 627 MB, including both methods, generation and imports. The solver's 512 MB default is a pre-decode estimate for admission, not an enforced process limit. The combined peak does not establish a 512 MB fit. A deadline or memory refusal discards all proposed changes. The joint candidate improved the independent centre, corner and rotation survey, yet its held loss was 4.16 mm worse with 4.50 mm uncertainty. The displayed placement stayed live. All three area estimates were low (39.73 vs 47.28, 42.78 vs 45.03 and 53.33 vs 60.14 mm). All three showed coherent disagreement and stayed blocked.

### What this permits

No existing live placement improved on screen. Only the two RGB-only visits gained proposals, with no detail claim. Across the two full splits no area passed. Of 28 finite estimates with a corresponding true error, 11 were low, including five on the moved cabinet and six on the final walk, stationary visit and large place. The grouped resampling result is **not calibrated as a 95% guarantee** on these walks. Trial results for different rooms have no well-defined survey error. False live joins remained visible in 22 cases including the two original split cases. The new identity checker accepted none of them. The comparison exercises the fallback rule in memory. Nothing was persisted or deployed. Only the rigid placement would move elements. Per-camera adjustments remain available to a future build on an accepted proposal.

Lighting, repeated textures, viewpoint change and shared objects can still defeat a local appearance test. Half-metre cells can be correlated. Identical rooms in everything visible cannot be distinguished without independent connecting evidence. Missing support, a disconnected block or an unresolved rival causes refusal. Bias common to both scans is unobservable internally and stays unknown. Independent survey control and substantially better clean-area coverage would be needed before promising local accuracy.

### Repeating the measurements

The two locked Python 3.12 environments here are named `api` and `live` under the scratch directory `$TMPDIR`. The public TUM cache is read-only. On this machine `heavy` reported no systemd user bus and ran at low priority without a cgroup cap. The harness has a four-process pool with a fresh child per case, one OpenCV thread and the numerical thread limits below. Results are one record per case, in completion order. Sort by seed before comparing. Non-finite estimates are unknown. The case records include per-area bounds in mm, disagreement percentages, measured offsets, coherent vetoes, reprojection, omitted-region errors and visible surface counts.

```bash
export HEAVY_CPUS=4 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 OMP_NUM_THREADS=1
export PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT="$TMPDIR/api"
export RUFF_CACHE_DIR="$TMPDIR/ruff" MYPY_CACHE_DIR="$TMPDIR/mypy-api"
cd tools/live
for group in planted negatives development final; do
  PYTHONPATH="$TMPDIR/api/lib/python3.12/site-packages" heavy "$TMPDIR/live/bin/python" -m sim.joint "$group" >"$TMPDIR/r3-$group.jsonl" || exit $?
  wc -l "$TMPDIR/r3-$group.jsonl"
done
```

The recorded run used those invocations separately. Before freezing, one earlier planted run exposed the bend misses, and an earlier development run exposed the block issues recorded above. The negative set and final split ran once each. The final counts were 12 planted rooms (49 trials each), 40 negatives, 13 development and 14 final records.

### Local checks

Run from the repository root with the environment above. The API selection includes the joint tests and database-free live registration checks.

```bash
cd apps/api
files="app/services/joint_solve.py app/services/joint_check.py tests/test_joint_solve.py"
"$TMPDIR/api/bin/ruff" check $files
"$TMPDIR/api/bin/ruff" format --check $files
heavy "$TMPDIR/api/bin/mypy" .
heavy "$TMPDIR/api/bin/pytest" -p no:cacheprovider -q tests/test_joint_solve.py tests/test_place_registration.py -k 'joint_solve or acceptance_needs or partial_revisit or a_few_overlapping or agreement or more_photos'
cd ../../tools/live
export MYPY_CACHE_DIR="$TMPDIR/mypy-live"
"$TMPDIR/live/bin/ruff" check sim/joint.py
"$TMPDIR/live/bin/ruff" format --check sim/joint.py
heavy "$TMPDIR/live/bin/mypy" .
heavy "$TMPDIR/live/bin/pytest" -p no:cacheprovider -q tests/test_places.py tests/test_placement_sim.py tests/test_registration.py
```

| Tail   | API                                          | Live                                         |
| ------ | -------------------------------------------- | -------------------------------------------- |
| Ruff   | All checks passed!                           | All checks passed!                           |
| Format | 3 files already formatted                    | 1 file already formatted                     |
| mypy   | Success: no issues found in 664 source files | Success: no issues found in 212 source files |
| pytest | 31 passed, 7 deselected, 1 warning in 3.43s  | 5 passed in 16.35s                           |

The API warning was Starlette's deprecated AnyIO alias. Live mypy also noted two pre-existing untyped test bodies. No database tests ran. The report tables were cross-checked against the per-case records, including all 576 perturbations.

## Round 4 protocol, recorded before measurement

Keep the round 3 decision rules fixed. The old speckle-identical floor cases are **worst case**. Old TUM pairs were windows of one recording and are not independent visits. Round 3's 573/576 includes 50 partial abstentions. Only 5/36 clean areas passed. There were zero false 20 mm passes, but 11/28 finite numbers on the two full splits understated truth. The field is now called an estimate.

- Cross-sequence seeds 41001–41006 enumerate the unordered pairs of desk, desk2, xyz, room in that order. Seeds 41007–41010 pair each with plant as a negative. Use up to 40 evenly spaced cached RGB frames per sequence, including both ends. Keep the unrelated origins and seeded local motion errors. Verify overlap independently by projecting valid depth through the true cameras and counting the fraction within 50 mm of the opposite walk in each direction. Show nearest timestamp gaps and maximum local pose ambiguity from adjacent ground-truth samples at the RGB timestamp. No overlap measurement selects the input or the fit. Capture the live shortlist fit and agreement fit before their automatic gates.
- Realistic negatives 42001–42020 share the two rug and four picture layers. Change the floor and wall patterns and all other speckles. The 30 true visits use six seeds each from 43001, 43101, 43201, 43301 and 43401 for ordinary, sparse, repeated, moved chair and books, and changed lighting. Count the existing region contradiction at the live link even if another identity test failed. Distinguish missing evidence. A single false veto disables holding back live links.
- Query RGB only, with a measured reference and no query range. Four true pairs per category starting at 44001, 44101, 44201, 44301 and 44401. Fifteen wrong pairs each starting at 45001, 45101, 45201 and 45301 for worst case, realistic, layout and unrelated. One wrong join disables RGB persistence. With zero successes in n independent trials the exact one-sided upper 95% probability solves (1−p)^n = 0.05. This probability concerns the simulated mixture.
- Camera test reuses the six ordinary walks, adding 30, 60 and 150 mm end-to-end drift to the reported query path only. Score each new camera centre against the true pose in the founding frame. Backproject a regular 16-pixel grid of true rendered depths and score those same points transformed by each pose. Compare the live rigid result to the joint trial before the acceptance gate. Show the adjusted subset and the whole walk, using the joint rigid candidate for held or unobserved cameras. No missing live result is counted as a win. Save corrections only if camera and surface median and p95 improve on ordinary walks and at every bend size, with consistent paired improvements. Neither a numerical trial nor scoring can authorize a link.

### TUM input correction

The first pass exposed a 582.39 ms RGB-to-depth gap at the beginning of desk. The first 17 RGB files predate usable depth. A single photograph cannot borrow a depth map half a second later. Before repeating the four pairs containing desk, exclude RGB images whose nearest range frame is more than one 30 Hz frame away, then spread the samples evenly across the paired walk. The other six pairs have no such images. No filtering by pose, overlap or measured error. The first pass desk–desk2, desk–xyz and desk–room had live agreement centre errors of 9.7, 35.4 and 23.3 mm respectively. All three were refused by both methods.

### R1 cross-sequence revisits

Use each available Freiburg 1 walk from first to last paired frame. Cached spans for desk, desk2, xyz, room and plant are 19.84, 19.00, 19.01, 18.40 and 18.41 seconds. Some are sparse extracts. Each visit has an independent frame, 24 mm of local drift, up to 0.008 rad of yaw drift and 2 mm per-axis jitter, as before.

After fitting, transform every eighth valid range sample with the survey poses. Overlap is the percentage within 50 mm of the opposite cloud, in both directions. The six positives show substantial common geometry. Plant is the requested negative. Proximity alone cannot establish identity, especially for shared planar surfaces.

Timing and position give the pair's maxima of three quantities, RGB to depth skew in ms, RGB to nearest motion-capture sample in ms, and camera travel in mm between neighbouring survey samples at the RGB time. These indicate timing uncertainty. They do not bound handheld Kinect range, orientation or calibration error. The nominal focal length is 525 px. The plant gaps are particularly large.

Live fits show centre mm / worst corner mm / rotation degrees, with spread in metres in parentheses. Corners span a box extending one metre each way from the query's mean camera centre. Two fits mean shortlist then agreement. A single fit is agreement. No negative returned a candidate. Times exclude generation and scoring. Peak memory includes both methods.

| Sequences   | Photos | Overlap %   | Timing and position | Live   | Live fits (spread m)                          | Joint                                | Live/joint s | Peak MB |
| ----------- | ------ | ----------- | ------------------- | ------ | --------------------------------------------- | ------------------------------------ | ------------ | ------- |
| desk–desk2  | 40/31  | 95.14/85.18 | 17.98/5.51/9.05     | refuse | 19.3/56.0/1.32 (0.36) · 8.7/16.1/0.25 (0.28)  | refuse — bundle did not converge     | 20.94/10.91  | 308     |
| desk–xyz    | 40/31  | 79.53/92.67 | 17.54/4.96/8.34     | refuse | 31.8/64.2/1.29 (0.21) · 37.0/73.4/1.35 (0.23) | refuse — bundle did not converge     | 21.47/9.25   | 310     |
| desk–room   | 40/22  | 87.84/39.15 | 17.65/4.58/8.34     | refuse | 25.0/39.8/0.51 (0.30)                         | refuse — bundle did not converge     | 16.76/8.09   | 299     |
| desk2–xyz   | 31/31  | 65.33/93.28 | 17.98/5.51/9.05     | refuse | 40.6/75.6/1.27 (0.18) · 36.0/68.8/1.26 (0.22) | refuse — bundle did not converge     | 17.73/9.38   | 301     |
| desk2–room  | 31/22  | 83.45/50.66 | 17.98/5.51/9.05     | refuse | 9.5/16.3/0.34 (0.43)                          | refuse — bundle did not converge     | 10.34/6.26   | 341     |
| xyz–room    | 31/22  | 84.07/26.74 | 17.65/4.96/7.01     | refuse | 25.0/68.3/1.48 (0.18) · 25.7/71.1/1.57 (0.22) | refuse — insufficient stable matches | 12.59/6.78   | 292     |
| desk–plant  | 40/22  | 39.9/6.15   | 17.54/46.14/107.73  | refuse | —                                             | refuse — no seed                     | 16.14/8.63   | 299     |
| desk2–plant | 31/22  | 31.22/7.04  | 17.98/46.14/107.73  | refuse | —                                             | refuse — no seed                     | 10.71/6.35   | 296     |
| xyz–plant   | 31/22  | 49.39/5.74  | 16.34/46.14/107.73  | refuse | —                                             | refuse — no seed                     | 12.26/6.59   | 291     |
| room–plant  | 22/22  | 34.37/20.95 | 17.65/46.14/107.73  | refuse | —                                             | refuse — insufficient stable matches | 7.22/4.96    | 331     |

Both methods missed all six cross-sequence revisits. All six live agreement candidates met every automatic requirement except the 0.50 m spread, including two centre errors below 10 mm. Five joint bundles did not converge and xyz–room lacked stable matches. Both methods rejected all four plant negatives. No joint trial produced an area estimate here.

### R2 to R4 identity and contradictions

Worst case repeats the random floor speckles. The realistic set repeats only the printed products, on the same layout with independently textured floor and walls. All 20 realistic pairs produced a false live join and all 20 contradicted the live transform. On the joint trial ten failed regional support, nine the cell or rival test and one needed the contradiction alone. The earlier 20/20 worst-case false live joins and 0/20 layout-only joins remain in the round 3 table. These simulated counts are not population rates.

**One false contradiction on a true revisit.** The 30 planned pairs gave 0/30. The 18 additional true pairs with bent paths gave 1/18. Seed 43005 at 150 mm contradicted both the trial and the live placement. Live's centre / corner / rotation errors were 89.5 mm / 98.6 mm / 0.10°. Counting all 48 measured true pairs with live links makes 1/48, with repeated scenes across bend sizes. The predeclared safety condition failed. Contradictions are recorded only. All 20 realistic and 20 worst-case wrong live joins would therefore **remain visible**. This is a failure of the combined path.

The first row below is the realistic negative set. The following five rows are true visits. The surface veto is evaluated at the actual live placement, independently of other joint tests. Missing context is never treated as contradiction. All 30 true pairs had live placements and none was vetoed. Joint identity missed all six repeated-furniture visits, four on rival or chance and two on regional support. Seeds 43201 and 43205 lacked separated regions. The other four lost to rival or chance. All six retained their live joins.

| Content   | Pairs | Live joins | Joint identity | Proposals | Contradictions at live | No live test |
| --------- | ----- | ---------- | -------------- | --------- | ---------------------- | ------------ |
| realistic | 20    | 20         | 0              | 0         | 20                     | 0            |

| Content  | Pairs | Live joins | Joint identity | Proposals | Contradictions at live | No live test |
| -------- | ----- | ---------- | -------------- | --------- | ---------------------- | ------------ |
| ordinary | 6     | 6          | 6              | 0         | 0                      | 0            |
| sparse   | 6     | 6          | 6              | 0         | 0                      | 0            |
| repeated | 6     | 6          | 0              | 0         | 0                      | 0            |
| moved    | 6     | 6          | 6              | 0         | 0                      | 0            |
| lighting | 6     | 6          | 6              | 0         | 0                      | 0            |

These are the 20 wrong realistic live joins. Every live placement contradicted at least one region. The reasons in the table are for the independent joint trial.

| Seed  | Live inliers | Fraction | RMS mm | Spread m | Joint reason                   |
| ----- | ------------ | -------- | ------ | -------- | ------------------------------ |
| 42001 | 6534         | 0.919    | 25.89  | 0.605    | rival or no overlap            |
| 42002 | 5487         | 0.924    | 26.41  | 0.751    | insufficient separated regions |
| 42003 | 6171         | 0.886    | 28.42  | 0.631    | insufficient separated regions |
| 42004 | 6568         | 0.92     | 28.08  | 0.808    | rival or no overlap            |
| 42005 | 5587         | 0.966    | 26.1   | 0.717    | rival or no overlap            |
| 42006 | 1550         | 0.583    | 17.46  | 0.579    | rival or no overlap            |
| 42007 | 5387         | 0.927    | 26.63  | 0.728    | insufficient separated regions |
| 42008 | 4036         | 0.921    | 27.31  | 0.744    | rival or no overlap            |
| 42009 | 4715         | 0.911    | 25.82  | 0.745    | insufficient separated regions |
| 42010 | 6357         | 0.886    | 25.37  | 0.755    | insufficient separated regions |
| 42011 | 5533         | 0.909    | 27.42  | 0.594    | rival or no overlap            |
| 42012 | 6721         | 0.904    | 27.38  | 0.679    | insufficient separated regions |
| 42013 | 4494         | 0.924    | 25.71  | 0.72     | insufficient separated regions |
| 42014 | 1578         | 0.618    | 17.07  | 0.671    | rival or no overlap            |
| 42015 | 7248         | 0.904    | 29.12  | 0.621    | insufficient separated regions |
| 42016 | 4540         | 0.951    | 27.36  | 0.665    | rival or no overlap            |
| 42017 | 5713         | 0.941    | 27.06  | 0.698    | contradicting region           |
| 42018 | 6741         | 0.947    | 27.42  | 0.666    | rival or no overlap            |
| 42019 | 5088         | 0.89     | 25.82  | 0.633    | insufficient separated regions |
| 42020 | 6186         | 0.915    | 26.87  | 0.692    | insufficient separated regions |

The following RGB-only queries have no live placements. The first five rows are true visits, the last four are wrong places. The shared category is the worst case. Joint missed repeated-furniture seed 44201 for insufficient separated regions and 44203 and 44204 for rival or chance. It proposed the remaining 17 true pairs and zero of the 60 negatives. Among the 17 accepted, median centre / worst corner / rotation errors were 20.6 mm / 28.6 mm / 0.09°. The respective maxima were 28.8 mm / 38.3 mm / 0.27°. None earned a detail pass. The exact one-sided 95% upper limit for 0/60 is **4.87%** under independent, identically distributed trials. The per-category limit for 0/15 is 18.10%. This is weak evidence about rare real-world failures.

| Content   | Pairs | Live joins | Joint identity | Proposals | Contradictions at live | No live test |
| --------- | ----- | ---------- | -------------- | --------- | ---------------------- | ------------ |
| ordinary  | 4     | 0          | 4              | 4         | 0                      | 4            |
| sparse    | 4     | 0          | 4              | 4         | 0                      | 4            |
| repeated  | 4     | 0          | 1              | 1         | 0                      | 4            |
| moved     | 4     | 0          | 4              | 4         | 0                      | 4            |
| lighting  | 4     | 0          | 4              | 4         | 0                      | 4            |
| shared    | 15    | 0          | 0              | 0         | 0                      | 15           |
| realistic | 15    | 0          | 0              | 0         | 0                      | 15           |
| layout    | 15    | 0          | 0              | 0         | 0                      | 15           |
| unrelated | 15    | 0          | 0              | 0         | 0                      | 15           |

### R5 camera and surface error

Each entry gives median / p95 in mm. Each of the six paired scenes has 18 new cameras. The adjusted subset comprises the 12 cameras with training observations. The whole walk includes the six held cameras at the trial's rigid transform. Each column pools the same cameras or visible surface samples for both methods. The second table gives each whole walk. These are trial corrections, including candidates which did not earn a link.

| Bend mm | Coverage   | Cameras | Live position | Joint position | Live surface | Joint surface |
| ------- | ---------- | ------- | ------------- | -------------- | ------------ | ------------- |
| 0       | Whole walk | 108     | 13.50/24.11   | 14.35/22.22    | 16.44/35.11  | 16.39/29.40   |
| 0       | Adjusted   | 72      | 13.26/22.56   | 14.27/20.06    | 16.04/35.40  | 15.84/22.71   |
| 30      | Whole walk | 108     | 17.34/33.83   | 14.89/26.64    | 18.45/43.76  | 16.60/34.07   |
| 30      | Adjusted   | 72      | 17.30/33.57   | 14.56/20.46    | 18.20/43.51  | 15.78/22.37   |
| 60      | Whole walk | 108     | 23.43/47.29   | 15.78/39.26    | 22.61/57.66  | 17.41/42.91   |
| 60      | Adjusted   | 72      | 23.64/49.25   | 14.65/21.05    | 23.10/56.95  | 16.06/22.43   |
| 150     | Whole walk | 108     | 44.88/87.57   | 18.02/81.60    | 41.41/90.42  | 18.41/82.77   |
| 150     | Adjusted   | 72      | 46.14/88.67   | 14.89/22.94    | 42.88/90.42  | 16.05/25.54   |

| Seed  | Bend mm | Adjusted / 18 | Live position | Joint position | Live surface | Joint surface |
| ----- | ------- | ------------- | ------------- | -------------- | ------------ | ------------- |
| 43001 | 0       | 12            | 12.45/19.34   | 15.07/19.57    | 15.56/21.24  | 16.76/21.12   |
| 43002 | 0       | 12            | 11.60/21.42   | 14.39/17.72    | 11.53/22.21  | 11.76/17.18   |
| 43003 | 0       | 12            | 15.14/23.92   | 14.63/21.28    | 20.09/34.78  | 19.59/37.76   |
| 43004 | 0       | 12            | 15.53/23.25   | 13.90/24.06    | 15.10/24.03  | 12.92/24.39   |
| 43005 | 0       | 12            | 11.01/19.58   | 10.29/20.24    | 19.16/36.45  | 15.81/33.73   |
| 43006 | 0       | 12            | 15.42/28.84   | 17.67/27.28    | 19.76/43.59  | 20.75/35.38   |
| 43001 | 30      | 12            | 18.06/29.15   | 15.77/23.77    | 17.54/29.07  | 17.41/28.33   |
| 43002 | 30      | 12            | 14.43/23.70   | 14.73/20.04    | 14.91/23.52  | 11.90/17.25   |
| 43003 | 30      | 12            | 13.27/33.42   | 14.74/31.31    | 20.89/27.71  | 19.45/34.56   |
| 43004 | 30      | 12            | 20.80/33.94   | 15.57/25.47    | 15.92/28.92  | 12.73/26.32   |
| 43005 | 30      | 12            | 16.36/29.46   | 13.08/24.15    | 24.64/49.26  | 16.12/40.56   |
| 43006 | 30      | 12            | 17.70/39.61   | 18.32/41.06    | 24.07/56.42  | 20.95/51.55   |
| 43001 | 60      | 12            | 24.90/42.31   | 15.84/32.00    | 20.39/43.40  | 17.91/41.18   |
| 43002 | 60      | 12            | 19.08/37.85   | 16.24/34.22    | 18.27/36.60  | 12.53/28.56   |
| 43003 | 60      | 12            | 20.18/45.77   | 15.10/41.29    | 20.15/38.30  | 19.60/45.59   |
| 43004 | 60      | 12            | 25.97/53.04   | 16.17/33.03    | 19.35/45.25  | 12.89/33.69   |
| 43005 | 60      | 12            | 24.94/40.54   | 14.25/34.46    | 31.76/68.35  | 16.32/46.67   |
| 43006 | 60      | 12            | 23.53/52.69   | 18.58/54.27    | 30.33/69.88  | 20.97/65.85   |
| 43001 | 150     | 12            | 46.80/84.54   | 17.51/69.24    | 38.93/90.41  | 18.90/84.02   |
| 43002 | 150     | 12            | 40.04/83.67   | 16.90/73.41    | 36.32/85.88  | 13.16/73.01   |
| 43003 | 150     | 12            | 42.69/86.36   | 18.13/81.34    | 34.82/79.66  | 18.62/90.05   |
| 43004 | 150     | 12            | 45.64/83.80   | 17.61/67.09    | 37.68/77.96  | 13.87/72.58   |
| 43005 | 150     | 12            | 47.20/82.04   | 18.27/74.36    | 52.89/96.61  | 17.19/82.66   |
| 43006 | 150     | 12            | 46.83/91.16   | 20.28/92.53    | 53.53/110.38 | 23.94/107.73  |

Freeing cameras helped on bends, particularly among cameras that actually took part in the adjustment. For 150 mm bends the adjusted surface p95 fell from 90.42 to 25.54 mm. Across the whole walk it only fell to 82.77 mm. The ordinary median position degraded on both the adjusted subset and the whole walk. The predeclared condition for storing camera corrections failed. No corrections are persisted and there is no reader hook.

Whole-walk surface p95 improved in 4/6 ordinary walks and 15/18 bent walks. It worsened for 43003 on every walk and for 43004 on the unbent walk. For 43006 the whole-walk camera p95 worsened at every bend. Here are the paired results on just the adjusted cameras.

| Seed  | Bend mm | Adjusted / 18 | Live position | Joint position | Live surface | Joint surface |
| ----- | ------- | ------------- | ------------- | -------------- | ------------ | ------------- |
| 43001 | 0       | 12            | 12.45/19.38   | 14.94/19.74    | 15.91/21.78  | 17.39/21.74   |
| 43002 | 0       | 12            | 12.47/21.53   | 14.67/17.20    | 12.87/22.64  | 11.76/16.23   |
| 43003 | 0       | 12            | 15.14/19.81   | 14.63/20.53    | 19.44/36.57  | 17.90/23.62   |
| 43004 | 0       | 12            | 15.53/22.60   | 13.10/19.04    | 15.05/23.54  | 12.16/16.62   |
| 43005 | 0       | 12            | 11.01/19.15   | 10.97/21.39    | 19.41/38.86  | 15.12/20.39   |
| 43006 | 0       | 12            | 12.59/31.14   | 16.52/20.98    | 16.05/45.63  | 20.95/26.13   |
| 43001 | 30      | 12            | 17.05/29.73   | 15.05/20.00    | 18.28/28.65  | 17.37/21.90   |
| 43002 | 30      | 12            | 15.61/21.68   | 14.85/17.72    | 15.36/22.74  | 11.69/16.19   |
| 43003 | 30      | 12            | 12.47/27.30   | 14.74/21.37    | 20.31/25.96  | 17.74/23.56   |
| 43004 | 30      | 12            | 20.34/34.14   | 13.76/19.67    | 15.96/33.38  | 12.10/16.63   |
| 43005 | 30      | 12            | 17.17/26.39   | 11.54/21.60    | 23.74/52.35  | 15.30/20.89   |
| 43006 | 30      | 12            | 15.61/40.75   | 16.90/21.05    | 21.36/60.61  | 20.45/25.34   |
| 43001 | 60      | 12            | 23.41/42.82   | 15.03/20.40    | 22.43/43.77  | 17.20/21.56   |
| 43002 | 60      | 12            | 21.54/32.86   | 14.84/18.27    | 18.88/36.72  | 11.54/16.21   |
| 43003 | 60      | 12            | 20.25/37.91   | 15.10/22.00    | 19.54/36.98  | 18.19/24.13   |
| 43004 | 60      | 12            | 29.33/53.92   | 14.15/20.20    | 19.37/55.04  | 12.16/16.70   |
| 43005 | 60      | 12            | 24.44/40.63   | 12.62/22.40    | 32.16/70.70  | 15.72/21.29   |
| 43006 | 60      | 12            | 24.71/52.26   | 16.98/21.13    | 32.10/76.15  | 20.44/25.32   |
| 43001 | 150     | 12            | 46.80/86.61   | 14.89/21.30    | 47.82/90.42  | 17.21/21.42   |
| 43002 | 150     | 12            | 45.25/74.28   | 15.08/20.41    | 42.03/86.13  | 11.40/16.89   |
| 43003 | 150     | 12            | 46.14/76.37   | 15.03/22.70    | 38.69/80.21  | 17.98/23.83   |
| 43004 | 150     | 12            | 39.87/84.75   | 15.04/22.28    | 32.97/86.10  | 12.30/22.12   |
| 43005 | 150     | 12            | 44.51/84.20   | 13.31/36.38    | 51.47/100.76 | 15.73/65.24   |
| 43006 | 150     | 12            | 50.52/88.38   | 15.86/27.64    | 57.05/118.11 | 20.72/33.81   |

### R6 area estimates

Across 813 scored trials in rounds 3 and 4 there were 2,292 area records. 1,974 have finite survey error. Of these, **0/1,587 over 20 mm passed**. Only five areas passed at all, all on unspoiled controls. The remaining 318 records lack finite truth, for example on wrong pairs. None passed. The count includes the 588 clean and planted trials, 40 negatives and 27 full comparisons from round 3 and 158 new comparisons. Repeated trials on one walk are correlated. This denominator uses recorded precision and excludes duplicate diagnostics. Counting all archived attempts as well adds 1,764 areas from the first planted run, 33 from the first development comparison and 12 from round 2. Of those, 12 passed and none was over 20 mm. Thus there were zero false passes across 4,101 recorded area decisions, including repeats and cases with no survey match. This is not a measured field guarantee.

| Scored set                    | Areas with finite truth | Over 20 mm | False passes | All passes |
| ----------------------------- | ----------------------- | ---------- | ------------ | ---------- |
| Round 3 clean and planted     | 1715                    | 1376       | 0            | 5          |
| Round 3 development and final | 55                      | 44         | 0            | 0          |
| Round 4 measured revisits     | 90                      | 68         | 0            | 0          |
| Round 4 bends                 | 54                      | 54         | 0            | 0          |
| Round 4 RGB queries           | 60                      | 45         | 0            | 0          |

The two old comparison splits understated 11/28 finite area estimates. This round 6/89 new measured revisit estimates and 12/54 bent estimates were too low. All 18 misses are below. No area passed this round. A shared bias stays unknown. The solver field is `estimate_m`, with `estimate_mm` in the simulator and `estimateMm` on the link. Missing values on links are null. No identity, accuracy or gain threshold changed.

| Seed  | Visit    | Bend mm | Area | Estimate mm | Truth mm |
| ----- | -------- | ------- | ---- | ----------- | -------- |
| 43005 | ordinary | 0       | 1    | 31.28       | 31.6     |
| 43103 | sparse   | 0       | 3    | 31.03       | 31.44    |
| 43205 | repeated | 0       | 3    | 59.56       | 63.13    |
| 43302 | moved    | 0       | 1    | 29.99       | 33.3     |
| 43302 | moved    | 0       | 3    | 36.97       | 44.11    |
| 43304 | moved    | 0       | 1    | 21.52       | 26.02    |
| 43001 | ordinary | 30      | 1    | 22.7        | 27.8     |
| 43001 | ordinary | 60      | 1    | 33.45       | 39.74    |
| 43001 | ordinary | 150     | 1    | 76.1        | 82.47    |
| 43002 | ordinary | 150     | 1    | 67.62       | 70.43    |
| 43003 | ordinary | 30      | 1    | 26.01       | 26.47    |
| 43003 | ordinary | 60      | 1    | 30.22       | 30.51    |
| 43003 | ordinary | 150     | 1    | 73.91       | 75.62    |
| 43005 | ordinary | 60      | 2    | 55.49       | 56.09    |
| 43005 | ordinary | 150     | 2    | 100.06      | 102.55   |
| 43006 | ordinary | 30      | 3    | 37.68       | 38.16    |
| 43006 | ordinary | 60      | 3    | 53.16       | 54.31    |
| 43006 | ordinary | 150     | 1    | 98.72       | 100.54   |

### What the switch does

`JOINT_SOLVE` defaults off. Only the post-build `realign_capture` takes this path. The live comparison and the joint check share one repeatable-read snapshot and the existing 300 seconds. After the live read the transaction is released. A stop discards the entire joint review and keeps live. A locked query skips the joint check. Only observed sensor range counts as measured. Browser, estimated, inferred or empty grids cannot provide metric evidence. Tracking resets disable the local motion term.

After live refuses, the query can receive one ordinary batched vision link to the locked visit with most held support. All participating references are checked again under the place lock. A live link always wins if it exists. No saved per-camera correction or reader hook. Displayed elements still move rigidly.

A refusal or contradiction goes into a `PlaceLink` removed at creation, without a batch, with `removed_reason` set to `joint-refused`, the actual retained relative transform and the reason in stats. Active graph, tracking, existing-link, undo, scene and unmerge readers filter on removal time. The human refusal check matches only `undone`. No migration or new logging.

**Twenty accept and undo cycles.** Each stress cycle explicitly authorises a fresh link with a 5° yaw and a translation off the splat grid. Ordinary automatic relinking after undo is separately forbidden. The old inverse move made the largest bounding-box coordinate drift 11.795001 m because it repeatedly enclosed an already enlarged box. Peak point and part drift was 8.88 × 10⁻¹⁵ m. The scan pose and the tested tile coordinates and rotation bytes showed zero drift.

Joint batches now store the previous unrounded placement and version references in placement history. Undo copies original geometry and previews as new revisions where the batch's own revisions are still current. Later edits follow the regular rebase path. The fused tile is restored only if its withdrawal is still current. Across 20 cycles the peak absolute difference was **zero** for the scan, point, box, part, owned tile coordinates and rotation bytes and fused tile payload. The original unset group and uncertainty returned too.

### Round 4 reproduction

With the two locked environments and thread limits above, run from `tools/live`. The final cross-sequence command below includes the paired-depth correction. Only the four affected pairs were repeated during development.

```bash
for group in revisits rgb realistic cross bends; do
  PYTHONPATH="$TMPDIR/api/lib/python3.12/site-packages" heavy "$TMPDIR/live/bin/python" -m sim.joint "$group" >"$TMPDIR/r4-$group.jsonl" || exit $?
  wc -l "$TMPDIR/r4-$group.jsonl"
done
```

The five outputs had 30, 80, 20, 10 and 18 records. Each camera record stores whether it was adjusted, live position and surface errors and joint position and surface errors, all in mm. Pool the same samples across cameras before computing percentiles. No customer data or external database was used.

## Round 5 ordinary live undo

| Initial box m | Yaw ° | Tilt ° | Δ width and depth mm ×1 | ×2      | ×5       | ×20       | Δ height mm ×20 |
| ------------- | ----- | ------ | ----------------------- | ------- | -------- | --------- | --------------- |
| 1 × 1 × 1     | 0     | 0      | 0                       | 0       | 0        | 0         | 0               |
| 1 × 1 × 1     | 0     | 2      | 0                       | 0       | 0        | 0         | 0               |
| 1 × 1 × 1     | 2     | 0      | 69.756                  | 144.379 | 400.956  | 2852.108  | 0               |
| 1 × 1 × 1     | 5     | 0      | 173.648                 | 377.450 | 1226.843 | 23590.003 | 0               |
| 1 × 1 × 1     | 5     | 2      | 173.648                 | 377.450 | 1226.843 | 23590.003 | 0               |

## Round 5 protocol, fixed before scoring

**Decision.** Build the joint step if J reduces median fused distance by at least 25% relative to L across the 1–5 cm bends and increases it by at most 5% on straight controls. If S captures at least three quarters of the positive J gain, prefer S. Evaluate the two thresholds on simulations, where the surfaces are known. One pair contributes one median per method. Gain is 100 × (1 − median J / median L). S's share is (median L − median S) / (median L − median J). Show percentile 95% intervals for paired gains from 10,000 whole-room draws with replacement, keeping all methods, shapes and sizes together, seed 50000. Three independent rooms per kind give weak intervals. Report p95s as medians of per-pair p95s too.

**Inputs.** Development only uses 50101 ordinary, 50102 repeated and 50103 moved. Final ordinary seeds 51101, 51102, 51103. Sparse 51201, 51202, 51203. Repeated 51301, 51302, 51303. Moved chair and books 51401, 51402, 51403. Use the round 4 renderer at 40 views per walk, with noisy 80 × 60 range, missing returns, changed lighting and two unrelated local frames. Hold the images and depths fixed across a room's nine trials. Straight controls have 2 mm per-axis reporting jitter. For each 10, 20, 30 and 50 mm end offset, run both a straight-line growth and a curve adding a perpendicular half-amplitude sine arch. Both walks drift in independently seeded directions, with a signed 0.05° yaw per cm growing along the path. The old local frame defines the one common coordinate system from the outset. No fit to truth, rescaling, recentering, or individual survey alignment during scoring. Total 108 simulated pairs.

**Public data.** I did not find the 1.64 to 0.70 cm camera experiment in docs, tools, Git patches or messages. The lens and matcher studies in commit `79485266c` test individual fixed-camera queries. Use all six cross-sequence combinations of desk, desk2, xyz and room in that order, seeds 51501–51506, each with the 30 mm curved error above. Select at most 40 evenly spread RGB frames per walk, nearest depth within 1/30 s, interpolate translation and rotation at RGB time across tracking gaps no longer than 30 ms. Keep every fifth paired frame separate for the surface survey. Rectify colour and registered depth together, nearest-neighbour on depth, using the [published Freiburg 1 RGB calibration](https://cvg.cit.tum.de/data/datasets/rgbd-dataset/file_formats) of 517.3, 516.5, 318.6, 255.3 with distortion 0.2624, −0.9531, −0.0054, 0.0026, 1.1633 and the existing depth scale. Public motion capture is good to about 10 mm at these timings. No surveyed surface is available, so distances to disjoint held depth are proxies. No claim from sub-centimetre differences. TUM has no vote on the simulation thresholds.

**Methods.** L uses the live comparison and graph. Where live refuses, use its agreement candidate, then its pooled fit if agreement is unavailable. Report such cases. S optimises each walk independently using only its own matches, depth and motion. Then refit just translation and yaw between walks on the shared matches starting at L. J starts at L and jointly adjusts every pose with the same within-walk observations plus cross-walk factors. Use the existing robust Schur bundle solver and its motion, range, image and old-frame weights. No frames held back from adjustment in this build experiment. This does not run or change the acceptance policy. T places exactly the same measured depths at the generating or motion-capture poses. Keep all pairs, recording missing seeds or failed solves with their fallback.

**Scores.** Use one mean point per occupied 20 mm cube. Score both scans fused and each scan on its own in the same reference frame. Compare to the simulated box surfaces, taking the union of both epochs for moved objects in the fused score. Coverage is the fraction of the noiseless visible survey within 20 mm of a fused centroid. Measure doubled-wall thickness by the median local p95 minus p05 depth spread on the back wall in 25 cm patches seen by both walks. For TUM use only shared flat patches from independent survey depth. Also report the new walk's camera-centre errors. All distances are mm. T includes the effect of sampling and voxel averaging. Times are CPU-host elapsed per pair with four single-threaded processes under `heavy`.

Development checks also use 50104 (plant against itself solely to exercise the public-data reader) and 50105 (sparse). Before the final run I corrected the noiseless coverage rays to use the simulator's exact nearest-pixel indices, including its rounding at a half pixel. For speed the same integer SIFT descriptors are compared with OpenCV's float L2 implementation. The four development cases already run are repeated to check the change. Public reference planes must have at least 40 survey samples, two in-plane standard deviations above 20 mm and 95% of normal residuals below 7.5 mm. Shared patches require at least ten returns per walk. The live and solo candidates both seed a rigid placement. Only the live placement initialises J. Missing cross support falls back to L's placement, with a failed solo or joint optimisation retaining its initial cameras.

Development 50101 straight, 50101 bent, 50102, 50103 and 50105 gave L/S/J/T fused medians in mm of 10.03/10.32/10.17/10.08, 12.39/11.47/11.20/10.08, 17.58/15.49/15.34/11.58, 11.76/11.26/11.27/10.01 and 11.66/11.33/11.33/10.05. No camera or distance statistic changed between descriptor implementations. Plant self-pair 50104 has just four shared planar patches and a 61.55 mm survey distance even at T. Sparse held-depth coverage matters. All 114 final cases remain unopened at this point.

## Round 5 final results

**Do not build the joint step.** J reduced median fused surface error by **3.05%** across 96 bent pairs, below 25%. Straight error grew **0.07%**, within the 5% limit. S retained **98.4%** of the small gain, above 75%, so prefer solving each scan separately and placing it rigidly. The existing finished mesh already does an independent refinement. This result gives no reason to add a second camera solve there.

All 114 planned keys occurred exactly once in the 20 min 19 s final run. Every simulated pair used an automatic live placement. All six public pairs used a live candidate after refusal. All four methods covered every pair, with no missing fits or failed optimisations. No identity or accuracy rule changed.

**How much room was there?** Across bent pairs, L, S, J and T measured 11.8478, 11.4919, 11.4863 and 10.3007 mm before table rounding. A 25% reduction would need 8.89 mm. Even the true cameras improved on L by only 13.1% [8.5, 16.0]. The depth sensor model, depth-grid sampling and voxel averaging limit this experiment. T is an empirical noise floor and can occasionally lose to a perturbed camera. It lost once to L on straight case 51402. This test cannot tell whether higher-resolution multi-view photo depth or trained splats would behave the same way.

**Comparison.** Fused distances are mm. Gains are relative to L with paired 95% whole-room intervals. Rows by room or path shape use only bent pairs. The 12 room seeds are the independent units. No bent pair reached 25%. The paired S minus J difference was **0.006 mm** [−0.075, 0.117]. The 98.4% share is an unstable ratio of small gains. Its interval over 9,994 draws with positive J gain is 69–128%. The other six draws have no positive J gain.

| Bend or room | Pairs | L     | S     | J     | T     | J gain % [95%]   | S gain % [95%]   |
| ------------ | ----- | ----- | ----- | ----- | ----- | ---------------- | ---------------- |
| Straight     | 12    | 10.42 | 10.45 | 10.43 | 10.30 | -0.1 [-1.3, 1.2] | -0.3 [-1.1, 1.1] |
| 1 cm         | 24    | 10.65 | 10.60 | 10.55 | 10.30 | 0.9 [-0.4, 3.2]  | 0.5 [-0.3, 2.9]  |
| 2 cm         | 24    | 11.43 | 11.03 | 10.96 | 10.30 | 4.1 [1.3, 5.6]   | 3.5 [1.1, 5.3]   |
| 3 cm         | 24    | 12.43 | 11.84 | 11.67 | 10.30 | 6.1 [1.5, 8.3]   | 4.7 [1.2, 8.1]   |
| 5 cm         | 24    | 14.78 | 14.19 | 14.10 | 10.30 | 4.6 [1.1, 12.9]  | 4.0 [0.8, 12.0]  |
| All bent     | 96    | 11.85 | 11.49 | 11.49 | 10.30 | 3.1 [1.3, 4.6]   | 3.0 [1.4, 4.5]   |
| Linear       | 48    | 11.72 | 11.43 | 11.40 | 10.30 | 2.7 [0.4, 4.6]   | 2.5 [0.2, 4.3]   |
| Curved       | 48    | 11.97 | 11.54 | 11.54 | 10.30 | 3.6 [1.9, 6.1]   | 3.6 [1.5, 6.0]   |
| Ordinary     | 24    | 11.57 | 11.38 | 11.32 | 10.32 | 2.2 [1.1, 6.4]   | 1.6 [0.1, 6.1]   |
| Sparse       | 24    | 11.57 | 11.05 | 11.02 | 10.24 | 4.7 [2.3, 5.6]   | 4.5 [3.0, 4.9]   |
| Repeated     | 24    | 13.49 | 12.58 | 12.58 | 11.51 | 6.7 [4.2, 7.7]   | 6.7 [3.9, 7.7]   |
| Moved        | 24    | 11.03 | 10.88 | 10.86 | 10.12 | 1.5 [0.9, 4.7]   | 1.4 [1.0, 3.8]   |

<details>
<summary>Breakdown by room and bend, in mm and percent</summary>

| Bend or room      | Pairs | L     | S     | J     | T     | J gain % [95%]   | S gain % [95%]    |
| ----------------- | ----- | ----- | ----- | ----- | ----- | ---------------- | ----------------- |
| Ordinary straight | 3     | 10.38 | 10.44 | 10.40 | 10.32 | -0.3 [-1.5, 0.2] | -0.6 [-1.4, -0.5] |
| Ordinary 1 cm     | 6     | 10.48 | 10.52 | 10.47 | 10.32 | 0.1 [-0.1, 2.1]  | -0.4 [-0.6, 2.2]  |
| Ordinary 2 cm     | 6     | 11.24 | 10.97 | 10.89 | 10.32 | 3.1 [1.1, 6.5]   | 2.4 [0.1, 6.4]    |
| Ordinary 3 cm     | 6     | 12.27 | 11.86 | 11.83 | 10.32 | 3.5 [1.2, 8.3]   | 3.3 [0.7, 8.1]    |
| Ordinary 5 cm     | 6     | 15.40 | 14.19 | 14.10 | 10.32 | 8.5 [1.3, 13.7]  | 7.8 [0.5, 13.2]   |
| Sparse straight   | 3     | 10.40 | 10.46 | 10.45 | 10.24 | -0.5 [-1.3, 1.2] | -0.6 [-0.8, 1.1]  |
| Sparse 1 cm       | 6     | 10.64 | 10.60 | 10.59 | 10.24 | 0.5 [-0.3, 3.2]  | 0.4 [0.1, 2.9]    |
| Sparse 2 cm       | 6     | 11.18 | 10.89 | 10.91 | 10.24 | 2.5 [1.2, 5.4]   | 2.6 [1.8, 4.9]    |
| Sparse 3 cm       | 6     | 11.97 | 11.42 | 11.46 | 10.24 | 4.3 [4.0, 6.7]   | 4.6 [3.8, 5.3]    |
| Sparse 5 cm       | 6     | 14.01 | 13.01 | 13.05 | 10.24 | 6.9 [3.7, 8.4]   | 7.1 [3.7, 8.8]    |
| Repeated straight | 3     | 11.65 | 11.66 | 11.66 | 11.51 | -0.1 [-0.2, 0.3] | -0.1 [-0.1, 0.2]  |
| Repeated 1 cm     | 6     | 11.79 | 11.70 | 11.68 | 11.51 | 1.0 [0.4, 1.4]   | 0.8 [0.3, 1.3]    |
| Repeated 2 cm     | 6     | 12.67 | 12.12 | 12.10 | 11.51 | 4.5 [3.3, 5.5]   | 4.3 [3.2, 5.6]    |
| Repeated 3 cm     | 6     | 14.15 | 13.33 | 13.31 | 11.51 | 5.9 [4.0, 9.2]   | 5.8 [4.0, 9.2]    |
| Repeated 5 cm     | 6     | 18.51 | 18.09 | 18.00 | 11.51 | 2.8 [-3.1, 9.5]  | 2.3 [-2.8, 8.9]   |
| Moved straight    | 3     | 10.26 | 10.30 | 10.31 | 10.12 | -0.5 [-1.4, 1.6] | -0.4 [-1.2, 1.5]  |
| Moved 1 cm        | 6     | 10.31 | 10.32 | 10.32 | 10.12 | -0.2 [-0.6, 2.2] | -0.2 [-0.3, 1.4]  |
| Moved 2 cm        | 6     | 10.68 | 10.62 | 10.65 | 10.12 | 0.3 [-1.0, 4.3]  | 0.6 [-0.1, 3.1]   |
| Moved 3 cm        | 6     | 11.15 | 11.03 | 11.06 | 10.12 | 0.8 [-2.3, 6.4]  | 1.1 [-1.3, 4.8]   |
| Moved 5 cm        | 6     | 12.41 | 12.31 | 12.39 | 10.12 | 0.1 [-3.9, 6.4]  | 0.8 [-2.5, 4.8]   |

</details>

### Camera and surface measurements

Each distance cell gives the median and p95 in mm. The camera column measures new camera centres. Old and new are separate depth fusions before combining the walks. Coverage is a percentage and thickness is in mm.

| Walks    | Method | Camera        | Old           | New           | Fused         | Within 20 mm | Thickness |
| -------- | ------ | ------------- | ------------- | ------------- | ------------- | ------------ | --------- |
| Straight | L      | 3.47 / 6.56   | 9.90 / 36.85  | 9.89 / 36.82  | 10.42 / 38.78 | 97.27        | 77.94     |
|          | S      | 4.28 / 8.41   | 9.86 / 36.65  | 10.01 / 36.89 | 10.45 / 38.71 | 97.19        | 78.52     |
|          | J      | 4.91 / 9.86   | 9.93 / 36.71  | 10.00 / 36.76 | 10.43 / 38.61 | 97.20        | 78.64     |
|          | T      | 0.00 / 0.00   | 9.72 / 36.68  | 9.81 / 36.87  | 10.30 / 38.84 | 97.34        | 77.80     |
| All bent | L      | 14.48 / 23.84 | 11.30 / 41.18 | 11.27 / 40.27 | 11.85 / 43.78 | 95.97        | 80.09     |
|          | S      | 13.13 / 20.45 | 10.98 / 39.18 | 11.00 / 39.60 | 11.49 / 42.33 | 96.52        | 78.67     |
|          | J      | 12.80 / 20.57 | 10.95 / 39.09 | 10.98 / 39.38 | 11.49 / 42.14 | 96.48        | 78.74     |
|          | T      | 0.00 / 0.00   | 9.72 / 36.68  | 9.81 / 36.87  | 10.30 / 38.84 | 97.34        | 77.80     |

<details>
<summary>Separate scans, centres, coverage and thickness for each bent group</summary>

| Group    | Method | Camera        | Old           | New           | Fused         | Within 20 mm | Thickness |
| -------- | ------ | ------------- | ------------- | ------------- | ------------- | ------------ | --------- |
| 1 cm     | L      | 7.04 / 11.74  | 10.14 / 37.77 | 10.30 / 37.22 | 10.65 / 39.72 | 97.19        | 78.70     |
|          | S      | 6.49 / 11.41  | 10.05 / 37.50 | 10.13 / 37.43 | 10.60 / 39.61 | 97.23        | 78.44     |
|          | J      | 6.43 / 13.05  | 10.03 / 37.44 | 10.12 / 37.26 | 10.55 / 39.59 | 97.21        | 78.66     |
|          | T      | 0.00 / 0.00   | 9.72 / 36.68  | 9.81 / 36.87  | 10.30 / 38.84 | 97.34        | 77.80     |
| 2 cm     | L      | 11.31 / 19.70 | 10.87 / 40.15 | 11.12 / 39.06 | 11.43 / 42.25 | 96.40        | 79.19     |
|          | S      | 11.02 / 16.46 | 10.49 / 39.04 | 10.63 / 38.82 | 11.03 / 41.72 | 96.93        | 78.85     |
|          | J      | 10.79 / 17.12 | 10.47 / 39.03 | 10.52 / 38.85 | 10.96 / 41.69 | 96.90        | 78.44     |
|          | T      | 0.00 / 0.00   | 9.72 / 36.68  | 9.81 / 36.87  | 10.30 / 38.84 | 97.34        | 77.80     |
| 3 cm     | L      | 17.47 / 28.25 | 11.62 / 44.57 | 11.77 / 43.27 | 12.43 / 46.53 | 95.22        | 80.62     |
|          | S      | 16.21 / 22.30 | 11.32 / 42.23 | 11.42 / 41.72 | 11.84 / 44.77 | 96.05        | 78.76     |
|          | J      | 15.57 / 22.68 | 11.23 / 42.03 | 11.30 / 41.59 | 11.67 / 44.73 | 95.93        | 78.74     |
|          | T      | 0.00 / 0.00   | 9.72 / 36.68  | 9.81 / 36.87  | 10.30 / 38.84 | 97.34        | 77.80     |
| 5 cm     | L      | 28.78 / 45.53 | 14.26 / 53.97 | 14.11 / 52.61 | 14.78 / 56.26 | 92.43        | 84.98     |
|          | S      | 26.27 / 35.93 | 14.08 / 48.66 | 14.09 / 48.90 | 14.19 / 51.48 | 92.06        | 78.91     |
|          | J      | 26.39 / 34.81 | 13.94 / 48.34 | 14.03 / 48.71 | 14.10 / 51.18 | 92.29        | 79.21     |
|          | T      | 0.00 / 0.00   | 9.72 / 36.68  | 9.81 / 36.87  | 10.30 / 38.84 | 97.34        | 77.80     |
| Linear   | L      | 12.85 / 22.43 | 11.12 / 39.70 | 11.10 / 39.15 | 11.72 / 42.25 | 96.24        | 80.05     |
|          | S      | 12.30 / 19.17 | 10.92 / 38.70 | 10.91 / 38.61 | 11.43 / 41.09 | 96.63        | 78.65     |
|          | J      | 12.23 / 18.85 | 10.93 / 38.70 | 10.93 / 38.65 | 11.40 / 40.90 | 96.60        | 78.62     |
|          | T      | 0.00 / 0.00   | 9.72 / 36.68  | 9.81 / 36.87  | 10.30 / 38.84 | 97.34        | 77.80     |
| Curved   | L      | 15.48 / 25.86 | 11.52 / 42.69 | 11.40 / 41.13 | 11.97 / 45.13 | 95.74        | 80.25     |
|          | S      | 13.56 / 21.75 | 11.12 / 40.81 | 11.11 / 40.97 | 11.54 / 44.11 | 96.36        | 78.70     |
|          | J      | 13.84 / 21.72 | 11.05 / 40.47 | 11.08 / 40.91 | 11.54 / 43.79 | 96.46        | 79.05     |
|          | T      | 0.00 / 0.00   | 9.72 / 36.68  | 9.81 / 36.87  | 10.30 / 38.84 | 97.34        | 77.80     |
| Ordinary | L      | 15.56 / 27.79 | 11.08 / 43.03 | 10.97 / 41.90 | 11.57 / 45.34 | 96.05        | 81.12     |
|          | S      | 13.18 / 19.45 | 10.85 / 40.40 | 10.91 / 40.40 | 11.38 / 43.68 | 96.48        | 79.90     |
|          | J      | 13.33 / 20.49 | 10.76 / 40.06 | 10.85 / 40.30 | 11.32 / 43.38 | 96.44        | 79.82     |
|          | T      | 0.00 / 0.00   | 9.68 / 37.16  | 9.75 / 37.24  | 10.32 / 39.14 | 97.21        | 80.16     |
| Sparse   | L      | 13.69 / 21.87 | 10.99 / 42.42 | 11.18 / 40.11 | 11.57 / 44.44 | 96.40        | 81.05     |
|          | S      | 12.84 / 25.02 | 10.54 / 39.59 | 10.65 / 40.16 | 11.05 / 42.82 | 96.70        | 78.98     |
|          | J      | 12.46 / 24.67 | 10.47 / 39.88 | 10.51 / 39.97 | 11.02 / 42.83 | 96.64        | 79.59     |
|          | T      | 0.00 / 0.00   | 9.65 / 36.66  | 9.76 / 36.89  | 10.24 / 38.81 | 97.52        | 77.37     |
| Repeated | L      | 15.00 / 20.99 | 12.70 / 41.07 | 12.76 / 41.55 | 13.49 / 44.08 | 96.19        | 75.90     |
|          | S      | 14.03 / 17.11 | 12.21 / 40.02 | 12.07 / 39.37 | 12.58 / 42.74 | 96.83        | 73.92     |
|          | J      | 13.73 / 15.73 | 12.17 / 39.80 | 12.09 / 39.26 | 12.58 / 42.69 | 96.83        | 73.77     |
|          | T      | 0.00 / 0.00   | 10.80 / 34.87 | 10.73 / 34.07 | 11.51 / 36.58 | 97.36        | 72.62     |
| Moved    | L      | 13.68 / 24.58 | 10.77 / 38.65 | 10.82 / 39.55 | 11.03 / 40.18 | 95.42        | 80.33     |
|          | S      | 13.86 / 18.78 | 10.48 / 38.29 | 10.54 / 38.33 | 10.88 / 39.41 | 96.05        | 78.43     |
|          | J      | 13.31 / 19.90 | 10.54 / 38.32 | 10.55 / 38.37 | 10.86 / 39.33 | 96.04        | 78.29     |
|          | T      | 0.00 / 0.00   | 9.62 / 36.70  | 9.82 / 36.99  | 10.12 / 38.88 | 96.96        | 78.40     |

</details>

### Public cross-sequence pairs

All six use the 3 cm curved bend. The timing column is the largest training RGB to depth offset in ms. The spatial reference is motion capture with about 10 mm uncertainty plus the listed pairing lag and incomplete held-out surfaces. Treat thickness as a local estimate on shared near-planar cells.

| Visits     | Frames | Max ms | Cells | L start   | Fallback | L / S / J seconds  |
| ---------- | ------ | ------ | ----- | --------- | -------- | ------------------ |
| desk–desk2 | 40/25  | 18.0   | 4     | candidate | —        | 17.2 / 27.4 / 27.8 |
| desk–xyz   | 40/25  | 17.5   | 4     | candidate | —        | 19.2 / 30.3 / 30.8 |
| desk–room  | 40/18  | 17.6   | 0     | candidate | —        | 13.5 / 24.4 / 24.6 |
| desk2–xyz  | 25/25  | 18.0   | 7     | candidate | —        | 11.1 / 20.8 / 21.3 |
| desk2–room | 25/18  | 18.0   | 3     | candidate | —        | 8.0 / 14.2 / 14.3  |
| xyz–room   | 25/18  | 17.6   | 6     | candidate | —        | 8.6 / 16.0 / 16.0  |

| Visits     | Method | Camera         | Old            | New              | Fused           | Within 20 mm | Thickness |
| ---------- | ------ | -------------- | -------------- | ---------------- | --------------- | ------------ | --------- |
| desk–desk2 | L      | 31.85 / 46.40  | 7.75 / 26.00   | 33.23 / 642.58   | 10.69 / 58.98   | 84.42        | 18.70     |
|            | S      | 28.40 / 46.04  | 8.09 / 27.10   | 32.33 / 649.39   | 10.73 / 59.64   | 81.57        | 27.13     |
|            | J      | 23.34 / 42.27  | 7.98 / 26.59   | 29.86 / 665.14   | 10.46 / 59.50   | 81.69        | 20.42     |
|            | T      | 0.00 / 0.00    | 7.28 / 24.64   | 32.47 / 647.80   | 10.32 / 60.97   | 85.81        | 17.09     |
| desk–xyz   | L      | 29.72 / 44.95  | 7.77 / 26.32   | 30.82 / 537.24   | 9.82 / 76.41    | 82.02        | 35.25     |
|            | S      | 14.77 / 25.96  | 8.06 / 27.04   | 28.11 / 549.97   | 9.89 / 71.75    | 77.15        | 23.57     |
|            | J      | 22.33 / 32.90  | 8.16 / 28.70   | 34.82 / 549.95   | 10.19 / 82.06   | 75.31        | 17.31     |
|            | T      | 0.00 / 0.00    | 7.28 / 24.64   | 25.61 / 532.22   | 9.20 / 72.99    | 83.63        | 16.48     |
| desk–room  | L      | 26.42 / 38.11  | 7.63 / 25.85   | 185.81 / 3178.63 | 15.76 / 2940.21 | 80.31        | —         |
|            | S      | 35.10 / 51.45  | 8.12 / 27.16   | 187.59 / 3201.97 | 16.73 / 2968.44 | 74.85        | —         |
|            | J      | 28.02 / 148.54 | 8.01 / 26.62   | 180.48 / 3219.12 | 17.16 / 3001.20 | 74.58        | —         |
|            | T      | 0.00 / 0.00    | 7.28 / 24.64   | 196.48 / 3224.64 | 14.87 / 2996.90 | 82.32        | —         |
| desk2–xyz  | L      | 60.56 / 76.21  | 31.04 / 641.81 | 38.33 / 517.40   | 30.47 / 355.67  | 79.95        | 47.69     |
|            | S      | 23.34 / 32.45  | 30.74 / 656.26 | 31.95 / 538.24   | 28.74 / 355.10  | 79.63        | 20.57     |
|            | J      | 20.91 / 31.84  | 30.57 / 669.30 | 36.01 / 538.70   | 29.33 / 356.39  | 79.34        | 22.97     |
|            | T      | 0.00 / 0.00    | 32.47 / 647.80 | 25.61 / 532.22   | 29.00 / 358.21  | 82.43        | 18.42     |
| desk2–room | L      | 29.17 / 39.08  | 34.45 / 642.85 | 190.39 / 3194.03 | 41.66 / 2990.85 | 69.92        | 74.80     |
|            | S      | 21.30 / 31.97  | 32.35 / 650.82 | 192.17 / 3209.35 | 39.14 / 2992.02 | 71.02        | 61.92     |
|            | J      | 38.16 / 131.00 | 32.73 / 666.76 | 194.95 / 3269.51 | 40.24 / 3059.38 | 70.39        | 65.59     |
|            | T      | 0.00 / 0.00    | 32.47 / 647.80 | 196.48 / 3224.64 | 39.53 / 3023.93 | 71.65        | 80.24     |
| xyz–room   | L      | 48.86 / 54.92  | 26.68 / 527.26 | 207.79 / 3241.89 | 63.18 / 3060.01 | 66.23        | 64.55     |
|            | S      | 23.86 / 48.35  | 27.87 / 549.25 | 190.44 / 3204.52 | 63.24 / 3023.89 | 70.57        | 37.17     |
|            | J      | 46.75 / 152.89 | 28.01 / 548.68 | 191.95 / 3217.45 | 72.75 / 3066.78 | 60.07        | 36.38     |
|            | T      | 0.00 / 0.00    | 25.61 / 532.22 | 196.48 / 3224.64 | 57.15 / 3056.03 | 74.13        | 26.79     |
| Six pairs  | L      | 30.78 / 45.68  | 17.22 / 276.79 | 112.07 / 1910.60 | 23.12 / 1647.94 | 80.13        | 47.69     |
|            | S      | 23.60 / 39.25  | 18.00 / 288.20 | 109.96 / 1925.68 | 22.74 / 1661.77 | 76.00        | 27.13     |
|            | J      | 25.68 / 86.63  | 18.09 / 288.69 | 108.25 / 1941.30 | 23.25 / 1678.80 | 74.94        | 22.97     |
|            | T      | 0.00 / 0.00    | 16.45 / 278.43 | 114.48 / 1936.22 | 21.93 / 1677.56 | 82.38        | 18.42     |

### Time per pair

Median and p95 seconds. Totals include the live start and the common feature and matching work once. Added columns exclude live. T uses supplied poses. Times exclude input generation, depth fusion and survey scoring in every arm.

| Pairs         | L             | S             | J             | S added       | J added       |
| ------------- | ------------- | ------------- | ------------- | ------------- | ------------- |
| 108 simulated | 19.59 / 35.32 | 30.95 / 47.13 | 31.54 / 47.66 | 11.50 / 12.68 | 12.04 / 13.32 |
| 6 public      | 12.30 / 18.68 | 22.61 / 29.57 | 22.97 / 30.01 | 9.94 / 11.08  | 10.39 / 11.47 |

### Where the methods lose

- L had the best fused median of the three practical methods on 7/12 straight and 8/96 bent trials. It lost to J on 86/96 bent trials and to S on 82/96. On 3 cm bends J gained 6.1%, falling back to 4.6% at 5 cm.
- S won 25/96 bent trials and J won 63/96. S cost only 0.59 s less per simulated pair by the median total times because the new matching dominates both. S lost to L on 14/96 bent and 8/12 straight trials. J lost to L on 10/96 bent and 7/12 straight trials. Both were worst against L in the repeated room 51303 at 5 cm linear, where L/S/J measured 18.95/19.49/19.53 mm. Six of J's ten bent losses involved moved objects.
- J increased new camera median error on 32/96 bent pairs and wall thickness on 13/96. S did so on 34/96 and 10/96. On straight walks both increased the aggregate camera errors. T itself has 77.8 mm of wall spread. Thickness includes noisy and mixed returns and measures the central 90% span. It includes more than any separation between two planes.
- The separate old and new surfaces improved by 0.35 and 0.30 mm with J on bends. The combined surface still had larger median error than either alone. More occupied voxels and better coverage can also include more noisy returns. A distance to either epoch counts either chair position as real. It does not detect an unwanted duplicate.
- Public fused medians across methods differ by less than the roughly 10 mm motion-capture limit. No ranking follows. On desk2–xyz both S and J reduced the new camera median by over 35 mm. On all three pairs ending in room, J camera p95 reached **131–153 mm**, versus **38–55 mm** for L. Only 0–7 shared flat patches survived per public pair, and desk–room had none. Gaps in the held survey produced fused p95 errors near 3 m even at T for room. These tails cannot measure physical wall quality. Each public sequence participates in three pairs.

<details>
<summary>Every simulated fused median larger than L</summary>

Sizes are cm. The letters l and c mean linear and curved. Zero is the straight control.

| Seed  | S                     | J                     | T   |
| ----- | --------------------- | --------------------- | --- |
| 51101 | 0, 1l, 1c, 2l, 5l     | —                     | —   |
| 51102 | 0, 1c, 5l             | 0, 1c                 | —   |
| 51103 | 0                     | 0                     | —   |
| 51201 | 0                     | 0, 1l, 1c             | —   |
| 51301 | 0                     | 0                     | —   |
| 51302 | 0                     | 0                     | —   |
| 51303 | 5l                    | 5l                    | —   |
| 51402 | 0, 1l, 1c             | 0, 1l                 | 0   |
| 51403 | 0, 1l, 1c, 2l, 3l, 5l | 0, 1l, 1c, 2l, 3l, 5l | —   |

</details>

**Refusal path.** `apply_plan` now refreshes tracking, sets the realignment time and settles the live graph even when joint declines and live adds no link. The new real-database test in `apps/api/tests/test_place_scenes.py:683–726` failed on the old branch. It replays one place with the same clock and compares scans, active links, placement history, visible elements and tile geometry with the flag off and on. The only additional row is the removed refusal audit. The ordinary undo code was left unchanged.

### What a combined build would involve

**Finished mesh.** Auto selects `photo-mesh`. It keeps up to 350 photos, seeds the reconstruction with each frame's intrinsics and phone transform and already tries a guarded free-camera solve **per scan**. It falls back to the original fixed cameras. The experiment's S uses the depth and motion solver, while production uses image bundle adjustment with a shared lens and camera-centre priors. OpenMVS receives undistorted photos and that camera model for depth and meshing. LiDAR fills gaps. The parallel quick preview still uses the phone trajectory. See `apps/api/app/services/scan_build.py:3–14`, `tools/pipeline/recipes/photo-mesh.yaml:21–55,80–107`, `tools/pipeline/arkit_ingest.py:366–394,488–538`, `tools/pipeline/README.md:1826–1847,1861–1872`, `tools/pipeline/model_scan.py:152–194,223–238`.

**Splats and photo detail.** High and Max train from the frames and the copied camera model in `sparse/0`. Fast lifts depth samples and stores keyframe poses from the original archive transforms. It uses a separate clock match to publish. See `tools/pipeline/stages.py:2086–2115`, `tools/pipeline/training.py:217–249`, `tools/pipeline/fullres_photo.py:608–629,658–663`, `apps/api/app/worker/photo.py:1–18`.

**Photo textures.** Both the fine and coarse mesh atlases project from the cameras in the dense scene. Focus builds select cameras from the saved model. See `tools/pipeline/model_scan.py:241–256`, `tools/pipeline/mesh_lods.py:327–349`, `tools/pipeline/focus_region.py:77–90`.

**Two visits.** The current job commits before place alignment and publishes one rigid pose per scan. To use independent solutions together, load both verified pose artifacts, estimate one rigid link in the old frame, transform the new cameras and points once and build one versioned model. Keep the two calibrations and unique frame, point and depth identifiers. Recompute point tracks, depth fusion and both atlases or retrain splats. A keyframe solve alone covers at most 40 views per visit. Mapping it onto archived frames would also require checking clocks and estimating corrections between them. Key the shared output by both revisions and the link so that undo, removal or a new build can withdraw it. Wrong links, inconsistent scale, moving objects, clock errors and applying a placement twice could all damage a good scan. See `apps/api/app/worker/runner.py:1133–1154`, `apps/api/app/worker/mesh_publish.py:114–133`, `apps/api/app/services/place_graph.py:998–999`, `tools/pipeline/artifact_store.py:1–28`.

### Incremental time and cost

No cloud run. For illustration, add 40 old photos to a fresh 40-photo Auto build before meshing. Assume both archives are available, the same preview and fixed start costs, no extra transfer, retry or queue time, and linear per-photo work. Real builds can use substantially more images.

- With existing solved cameras, the 40 extra views add 40 × (0.05–0.15 for undistortion + 1.2–2.3 for depth + 0.55 × 2.6–8.2 for reconstruction + 0.8–2.4 for texture) = **139–374 s** on the mesh worker. At $1.149264–1.432224/h that is **$0.044–0.149**. The texture share is 32–96 s. Adding 40 fresh pose estimates too costs 56–116 s on CPU at $0.2526/h, giving **3.3–8.2 min and $0.048–0.157** together. As a separate CPU allowance, the measured 11.50 s for S or 12.04 s for J above live would add $0.00081 or $0.00084 at the same CPU rate and host speed. S could reuse prior work. These local solver times apply only to the tested 40 + 40 images.
- Running a separate full 80-photo mesh after today's build with both pose artifacts cached would instead repeat the 190–600 s fixed cost. That gives **7.8–22.5 min and $0.15–0.54** for the additional mesh alone. These ranges use the stage estimates, based on two historical jobs, in `tools/pipeline/mesh_estimate.py:3–26,41–60,186–210`. The documented $1.021392/h L4 with 2 cores and 16 GiB needs another 16 × $0.007992/h for mesh memory and up to 6 × $0.04716/h for CPU burst. See `docs/DEPLOYMENT.md:784–785,970–972`, `infra/modal/app.py:684–695`, `tools/pipeline/providers.py:124–127,143–148`.
- Training cost is less certain. As an order of magnitude only, the two older iPhone runs in `docs/DEPLOYMENT.md:970–972,981–993` imply 40 × (2,197.2 − 1,126.6) / (179 − 56) = **348 s** and 40 × ($0.5844 − $0.2996) / 123 = **$0.093** for 40 added frames under a linear assumption. Both scene and training schedule differed. A separate retrain would incur the whole run. No current two-scan training benchmark is available.

### Round 5 reproduction

Run from `tools/live` with locked Python 3.12 environments and the public Freiburg 1 archives described above. The API environment supplies the additional packages used by live comparison. Only the development split was repeated. The final command was issued once. The host lacked a systemd user bus, so `heavy` ran at its lowest priority without its normal resource cap. The pool still had four workers with single-threaded numerical libraries.

```bash
export HEAVY_CPUS=4 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
export PYTHONPATH="$TMPDIR/verified-api-env/lib/python3.12/site-packages"
heavy "$TMPDIR/live/bin/python" -m sim.joint_build dev >"$TMPDIR/r5-dev.jsonl"
heavy "$TMPDIR/live/bin/python" -m sim.joint_build final >"$TMPDIR/r5-final.jsonl"
```

Sort the JSON lines by seed, mm and curve. For each method the ten `values` are the camera, old, new and combined median/p95 pairs, coverage and thickness. The four `seconds` are live, common matching, S work and J work. For each simulation group, reshape the four combined medians by room, trial and method and draw whole rooms. This reproduces the gain intervals for every row from the same saved scores.

```python
a = np.array([[r["values"][m][6] for m in "LSJT"] for r in group])
n = len({r["seed"] for r in group})
draw = np.random.default_rng(50000).integers(n, size=(10000, n))
medians = np.median(a.reshape(n, -1, 4)[draw], axis=(1, 2))
gains = 100 * (1 - medians[:, [2, 1]] / medians[:, :1])
intervals = np.percentile(gains, [2.5, 97.5], axis=0)
```
