# Availability audit on real recordings

This is a replay of public recordings. The flight inputs are proxies. See [the protocol](README.md) and [licences and attribution](DATA.md). The original six have 2,931 feed exposures. Desk2 and floor are supplemental. The fit/check division stayed frozen. All contrasts below are measurements, with no product or simulator parameter changes.

## A and B · Rectification and synchronisation

Residuals are pixels on 480×270. The late column uses the pose of the following 10 Hz picture. The mismatch column projects through the original distortion onto an already rectified target. Down and up are opposed rolling readouts of 30 ms over the original sensor height. The last two columns give median nearest depth minus colour and median nearest pose minus colour, in milliseconds.

| Sequence  | Tracks | Median / p95 | Wrong crop |  Late | Mismatch |   Down / up | Depth ms | Pose ms |
| --------- | -----: | -----------: | ---------: | ----: | -------: | ----------: | -------: | ------: |
| fr1 xyz   |  14290 |  1.07 / 3.04 |      44.99 | 15.57 |     2.35 | 1.12 / 1.37 |    −0.68 |    2.38 |
| fr1 rpy   |   5025 |  1.73 / 4.98 |      44.87 | 29.25 |     2.73 | 1.82 / 2.28 |     6.63 |   −0.73 |
| fr1 desk  |   5006 |  1.72 / 3.90 |      45.26 | 19.62 |     2.43 | 1.84 / 1.97 |    −7.29 |   −0.40 |
| fr1 room  |  12745 |  1.14 / 3.93 |      44.96 | 21.12 |     2.51 | 1.12 / 1.55 |     0.02 |   −1.28 |
| fr3 blank |   7558 |  0.99 / 4.23 |      44.87 |  4.46 |     0.99 | 0.96 / 1.42 |     0.02 |    0.81 |
| fr2 hall  |     52 |  1.12 / 2.34 |      45.28 | 15.61 |     2.92 | 1.17 / 1.03 |    −0.69 |   −0.53 |
| fr1 desk2 |   5782 |  1.31 / 4.21 |      44.90 | 21.86 |     2.46 | 1.45 / 1.89 |    −8.61 |   −1.43 |
| fr1 floor |  16827 |  0.89 / 4.55 |      44.88 | 11.96 |     2.59 | 0.83 / 1.01 |     0.01 |   −2.05 |

The feed uses f′ = 0.75f and c′ = 0.75(c + 0.5 − crop) − 0.5, with crop (0,60). Calibration and distortion depend on Freiburg camera. Fr3 uses zero distortion. The negative controls would expose a missing crop or a gross timing shift. They cannot prove subpixel correctness, especially for the hall’s 52 tracks. Blank-plane flow can follow noise.

The p95 absolute nearest depth offset is 1.26–17.77 ms. Reject over 15 ms. A +20 ms depth association changed the median reprojection by at most 0.018 px on jointly valid tracks. Top/bottom thirds differ, for example 2.58/1.19 px on desk and 1.46/0.92 on XYZ. Neither readout direction consistently helps. Keep the published timestamps. Exposure, motion smear and depth registration remain confounded.

**The hall is a partial reference.** Mocap has a 129.865 s hole. Only 397/1,707 feed pictures have a scorable pose and 384 have a full packet. Nearest ground-truth timestamp p95 there is 60.64 **seconds** versus under 5 ms elsewhere. Never bridge that hole. A missing packet leaves the fixed mount only. Among the other five originals, 1,219/1,224 have scorable poses and 1,211 have full packets. Counts over all images include these outages. No claim about a camera's true motion or coverage in the gap follows from that denominator.

## D · XYZ controls

The old c4d8b7659 protocol reproduced 743 poses, **726 confident of 766**, 73 maps, 1,922 positive reference comparisons and **10.1683% versus 7.7899%** RMS. Filtering those exact estimates for reference quality alone leaves 1,271 and **5.1377% versus 7.7235%**. The change removes a difficult third of the comparisons. It cannot establish that all excluded errors were sensor faults.

| One change per row                        | Frames | Confident c4d8b7659 | Confident e24edbfc2 |
| ----------------------------------------- | -----: | ------------------: | ------------------: |
| 480×360 six-key original                  |    766 |                 726 |                 712 |
| Crop to 480×270                           |    766 |                 713 |                 711 |
| 10 Hz                                     |    256 |                 180 |                 166 |
| H.264                                     |    256 |                 172 |                 146 |
| Hold first 60 instead of 30 pictures back |    246 |                 164 |                 141 |
| Move the same six keys 30 pictures later  |    246 |                 158 |                 121 |

The columns change the tracker revision with its bundled distance code. The composed gate below uses the revised timing, rectified input and two-second RGB-D scan. Restricting every row to the same 246 timestamps separates cadence from sampling a different part of the path.

| Cumulative change            | Speed | Bare | Helpers |
| ---------------------------- | ----: | ---: | ------: |
| Native 640×480               |   218 |  220 |     207 |
| Explicit area resize 480×360 |   219 |  222 |     197 |
| Crop                         |   213 |  216 |     202 |
| 10 Hz input                  |   163 |  150 |     199 |
| H.264                        |   166 |  156 |     188 |

Over all 736 original exposures the corresponding native counts are 646, 658 and 631. The 50/66 lost at decimation in the first two columns explain most of the old gap. Compression added 3/6 back there and cost 11 with full helpers. These effects depend on intervention order.

## F · Targets for the simulator team

Same feed settings, frame medians except that retention pools descriptors. Noise is a high-frequency proxy in luma units. Sharpness is Laplacian variance. Flat is local low contrast, independent of geometric planarity.

| Clip                    | Frames | ORB | Matches | Retained % | Mean | Contrast | Noise | Sharpness | Flat % |
| ----------------------- | -----: | --: | ------: | ---------: | ---: | -------: | ----: | --------: | -----: |
| Sim home                |    900 | 665 |     452 |       67.4 |  112 |     22.9 |  1.48 |       585 |   21.2 |
| Sim factory, stationary |    100 | 228 |     209 |       91.4 |  105 |     32.6 |  1.98 |       601 |   61.9 |
| Sim ranch               |    161 | 646 |     185 |       35.1 |  113 |     34.0 |  1.73 |      1848 |   22.1 |
| XYZ                     |    246 | 773 |     466 |       58.0 |  127 |     87.8 |  0.74 |       342 |   43.6 |
| Rotation                |    221 | 748 |     400 |       53.9 |  125 |     86.4 |  0.49 |       226 |   46.5 |
| Desk                    |    184 | 780 |     361 |       48.1 |  135 |     82.9 |  0.74 |       331 |   40.9 |
| Room                    |    434 | 750 |     329 |       46.3 |  122 |     80.8 |  0.49 |       255 |   44.9 |
| Blank                   |    139 |   8 |       4 |       51.4 |  174 |     17.2 |  0.49 |        76 |   97.4 |
| Hall                    |   1707 | 696 |     429 |       63.3 |   96 |     56.3 |  0.49 |       284 |   55.5 |
| Six real                |   2931 | 722 |     401 |       58.0 |  111 |     69.6 |  0.49 |       271 |   50.5 |
| Three simulated         |   1161 | 651 |     419 |       63.5 |  112 |     23.4 |  1.48 |       617 |   21.8 |

At <2°, 2–5°, ≥5° per pair, simulated retention is 64.7/31.6/absent % on 1,115/43/0 pairs. Real is 61.4/50.7/44.6% on 701/600/290. At <3, 3–8, ≥8 cm per pair, simulated is 65.4/35.7/absent % on 1,090/68/0. Real is 58.4/48.6/35.3% on 919/663/9. Motion strata exclude invalid poses and long gaps. High simulated aggregate retention partly reflects the motion mix. At moderate movement simulated survival is already worse.

Target larger smooth regions interspersed with stronger luminance transitions, lower high-frequency detail and the observed distribution of fast motion. Simply adding white noise would move the measured noise proxy farther from real. The simulated factory is a stationary negative control. These indoor targets cannot specify outdoor ranch appearance.

## Desk scan · All six conflicts

The original desk prefix scan on b0046a143 had 554 free cells, six conflicting with independently observed surfaces, before any flight depth. The main flight published no depth. The later 281d25f6a had **zero free** and zero conflicts. A no-output version cannot pass.

| 16 cm key | Core hits | Deepest inside cm | Closest sampled ray miss cm | Clear past projection cm | What the spin saw at the later surface |
| --------- | --------: | ----------------: | --------------------------: | -----------------------: | -------------------------------------- |
| −9,5,−10  |         4 |              5.17 |                        4.94 |                    66–80 | 6 holes, 6 nearer returns              |
| −8,5,−10  |         3 |              5.04 |                        5.84 |                    26–93 | 6 nearer                               |
| 0,6,−11   |         5 |              3.75 |                        6.23 |                    49–78 | 15 nearer                              |
| 7,7,−12   |         4 |              5.69 |                        4.60 |                    47–54 | 5 holes, 7 farther                     |
| 9,2,−11   |         2 |              3.38 |                        5.66 |                    39–40 | 4 farther                              |
| 9,3,−11   |         3 |              4.10 |                        4.30 |                    52–55 | 2 nearer, 4 farther                    |

The scan votes on a centre crossing within 4 cm and excludes endpoint blocks. A nearby ray can pass through that central region while missing a surface elsewhere in the cube. The first three cells show occlusion or missing scan data at the projected reference points. The second three include background measurements at those locations, consistent with missed foreground or registration error. “Nearer” and “farther” use a 5 cm band in scan optical z, with counts over endpoints × voting views. None agreed inside the band. Carving.csv retains each witness time, original pixel and depth. The miss is lateral distance to the nearest trusted hit for the first triggering ray of each contributing view, minimised over views. Clearance past the projected point is **not** a measured collision depth. Single-view depth cannot prove how far a solid extends behind its visible surface.

## Two-sided distance handoff

The old speed-only XYZ row reproduces 98.42% within one sigma and 100% within two, on 2,529 sites. Helpers change both the sample and the result to 98.55/99.73% on 3,302. The three dangerous errors beyond two sigma with helpers are all in the 15–25 cm bin below 1.5 m. The single farthest observation was too short. All figures below are percentages with the gate denominator (published z). Signed positive is too far.

| XYZ bin      | Speed n | Median absolute / stated | Signed | Helpers n | Median absolute / stated | Signed |
| ------------ | ------: | -----------------------: | -----: | --------: | -----------------------: | -----: |
| All          |    2529 |              1.48 / 7.59 |  −0.12 |      3302 |              1.48 / 7.56 |  +0.01 |
| Gap <15 cm   |     916 |              1.66 / 7.69 |  −0.73 |      1231 |              1.53 / 7.64 |  −0.94 |
| 15–25        |     988 |              1.41 / 7.58 |  +0.21 |      1604 |              1.43 / 7.56 |  +0.54 |
| 25–40        |     588 |              1.31 / 7.48 |  −0.07 |       443 |              1.62 / 7.50 |  +1.04 |
| ≥40          |      37 |              1.84 / 7.42 |  +0.26 |        24 |              1.58 / 7.41 |  +0.36 |
| Range <1.5 m |    2287 |              1.43 / 7.58 |  −0.14 |      2969 |              1.42 / 7.56 |  −0.06 |
| 1.5–2        |     234 |              2.21 / 7.60 |  +0.56 |       328 |              2.37 / 7.57 |  +1.14 |
| 2–2.5        |       8 |              5.91 / 7.52 |  −5.91 |         4 |              5.26 / 7.50 |  −4.76 |
| ≥2.5         |       0 |                        — |      — |         1 |             54.69 / 7.92 | −54.69 |

For the prefix with helpers only XYZ contributes training distances and only floor supplies checks. In the [quadrature curve](README.md), fitted fixed term as a share of 6.2%, pixel multiplier, calibrated gap coefficient in metres, then holdout coverage are as follows.

| Level | Fixed share | Pixels |    Gap m |  Check |
| ----- | ----------: | -----: | -------: | -----: |
| 68    |       23.1% |  0.844 |        0 | 54.01% |
| 95    |       62.3% |  1.641 | 0.000566 | 88.65% |
| 99    |       64.3% |  4.711 |        0 | 99.02% |

Do **not** adopt those coefficients. Neither 68 nor 95 transfers to the floor. The interleaved fit trained on 2,461 XYZ sites reaches 68.44/96.63/99.68% on 2,823 held-out sites, but 2,811 are on floor and just 12 in the hall. Of those 12 only 11 are within two stated sigmas. This is inadequate evidence to reduce the floor or extrapolate to long ranges. The no-LiDAR prefix on floor is undercovered at one sigma (50.99%, 353 readings) with 10 excessive far readings beyond two sigma. Retain the separate fit and check sets.

## C and E · What the tracker leaves behind

Bench revisions are recorded in the branch history. Unless specified otherwise use e24edbfc2 and b0046a143. The later distance revision 281d25f6a gave identical loss tables. The main rows use the delayed helper proxy described in the [protocol](README.md). The six original sequences include the hall even during its outage.

| Recording    |  Helpers | Bare | Covered locks | At simulated speeds | Correct offline | Extra over helpers | Extra position median / p95 cm |
| ------------ | -------: | ---: | ------------: | ------------------: | --------------: | -----------------: | -----------------------------: |
| XYZ          |  188/246 |  156 |       179/232 |             187/242 |             243 |                 55 |                    1.65 / 5.75 |
| Rotation     |    3/221 |    6 |         3/114 |               0/178 |             200 |                197 |                    2.76 / 5.57 |
| Desk         |    1/184 |    4 |          1/33 |               0/119 |              49 |                 48 |                    3.75 / 8.87 |
| Room         |    6/434 |    6 |          6/66 |               5/408 |              81 |                 75 |                   4.15 / 10.56 |
| Blank        |    0/139 |    0 |          0/53 |               0/138 |               0 |                  0 |                              — |
| Hall         |   1/1707 |    3 |           0/0 |               0/385 |             145 |                144 |                   8.26 / 17.24 |
| Original six | 199/2931 |  175 |       189/498 |            192/1470 |             718 |                519 |                   3.74 / 14.36 |
| Desk2        |    0/193 |    0 |           0/9 |               0/107 |              19 |                 19 |                   5.73 / 11.96 |
| Floor        |   35/402 |    0 |         35/98 |              34/364 |             121 |                 86 |                    1.58 / 5.09 |
| Eight        | 234/3526 |  175 |       224/605 |            226/1941 |             858 |                624 |                   3.46 / 13.64 |

On the six, 198/1,594 locked where both pose and packet were available. The speed-only run reproduces 184/2,931, including 175/498 covered. Bare obtained 165/498 covered. Across eight, main position p95 is 2.86 cm, worst error/limit 0.727 at exposure and 0.676 at arrival, zero overruns in 234/233 scorable locks respectively. Orientation p95 is 1.42°, worst 4.70°. There is no position evidence for a frame where the tracker declines to return a lock.

The simulated route maxima were 0.600 m/s and 97.69°/s of full camera rotation. Desk and room exceed the first, and rotation, desk and room exceed the second. Thus three of six had a measured excursion beyond either maximum. Desk2 and floor make five of eight. The long hall gap prevents a definitive whole-recording comparison. These maxima describe only the observed routes. Even within the selected stretches, 187 of 192 locks were on XYZ.

### Exclusive accounting

A–E here refer to the lower-case causes requested in the brief. U means unknowable from screened geometry. The CSV also contains the technical reason for every U. A is insufficient **witnessed** overlap. It cannot prove the scan never saw the scene. Indeed the offline control recovered 67 in that bucket.

| Sequence / setup | Frames | Locks |   a |   b |   c |   d |   e |    U |
| ---------------- | -----: | ----: | --: | --: | --: | --: | --: | ---: |
| XYZ              |    246 |   188 |   3 |   0 |   0 |  53 |   0 |    2 |
| Rotation         |    221 |     3 |  40 |  67 |   0 |   0 |  44 |   67 |
| Desk             |    184 |     1 |  69 |   0 |   0 |   1 |  31 |   82 |
| Room             |    434 |     6 | 313 |  10 |   0 |   0 |  50 |   55 |
| Blank            |    139 |     0 |  80 |   0 |  53 |   0 |   0 |    6 |
| Hall             |   1707 |     1 |  25 |   0 |   0 |   0 |   0 | 1681 |
| Six helpers      |   2931 |   199 | 530 |  77 |  53 |  54 | 125 | 1893 |
| Six speed        |   2931 |   184 | 532 |  74 |  53 |  78 | 118 | 1892 |
| Six bare         |   2931 |   175 | 532 |  73 |  53 |  89 | 118 | 1891 |
| Six metric RGB   |   2931 |     1 | 533 |  81 | 185 |   1 | 231 | 1899 |
| Eight helpers    |   3526 |   234 | 925 |  95 |  53 |  61 | 172 | 1986 |

The 1,893 U losses split into 1,315 without pose and 578 with too little trustworthy depth. Among them the actual rejections were 1,724 unsupported fits, 122 pending confirmation, 37 uncertainty/quality, 6 refused starts, 2 ephemeral, 1 spread/quality and 1 motion step. Nothing licenses inventing overlap for them.

| Six main misses   | Count | Offline correct | Median overlap % | Speed m/s | Turn °/frame | Sharpness | Corners / pairs |
| ----------------- | ----: | --------------: | ---------------: | --------: | -----------: | --------: | --------------: |
| a Limited overlap |   530 |              67 |                0 |       .32 |         3.00 |       221 |        292 / 27 |
| b Fast or soft    |    77 |              77 |             37.9 |       .11 |         8.50 |       217 |        330 / 38 |
| c Too few         |    53 |               0 |             59.7 |       .20 |          .69 |        74 |               — |
| d Refused         |    54 |              54 |             33.7 |       .36 |         1.98 |       305 |      345 / 55.5 |
| e No recovery     |   125 |             113 |             36.2 |       .33 |         3.05 |       289 |        332 / 39 |
| U                 |  1893 |             208 |                — |       .23 |         2.15 |       289 |        247 / 10 |

Medians omit missing kinematics. The entire blank scan failed before tracking, including all 53 covered c frames. The 54 d cases split into 17 confirmation, 10 unsupported geometric fits despite tentative matches, 8 spread/quality, 8 support/quality, 5 quality alone, 4 ephemeral and 2 uncertainty/quality. The 125 e cases include 87 unsupported fits, 34 confirmation, 3 uncertainty/quality and 1 support/quality. These are observed rejection states. Recovery failure can overlap a shortage of robust matches.

### Exact offline recoveries

On the original six, 834 registrations, 825 with pose truth, 718 correct by the predeclared 20 cm and 5° comparison. All 199 of our locks were in those 718. Of the 519 extra placements, 244 are among the 309 confirmed covered misses. The following are zero-based feed indices with inclusive ends. See `~/.cache/drone-scan/out/real/e24edbfc2-b0046a143/*-joint.csv` for timestamps, metres, degrees, tracker decisions and overlap.

| Feed     | Additional correct indices                                                                                           |
| -------- | -------------------------------------------------------------------------------------------------------------------- |
| XYZ      | 8–9, 25–26, 31, 38–39, 43, 45, 48–52, 79–83, 85–94, 104–105, 112, 116, 123–130, 136, 164, 180, 197, 199–200, 212–219 |
| Rotation | 2, 4–31, 35–45, 48–49, 51–59, 65–85, 94–132, 135–220                                                                 |
| Desk     | 1–18, 119–120, 123–125, 130–154                                                                                      |
| Room     | 6–17, 39, 41, 279–295, 307–325, 328–344, 346–351, 353–354                                                            |
| Hall     | 1–68, 76, 93, 99–112, 1501, 1516, 1584, 1586–1609, 1612–1638, 1640–1641, 1643, 1655, 1659, 1701                      |
| Blank    | None                                                                                                                 |
| Desk2    | 120–121, 123–131, 143–147, 149, 157–158                                                                              |
| Floor    | 31, 35, 37–48, 50, 52, 58–59, 61–62, 64–66, 73, 332–355, 357–394                                                     |

**I recommend repairing our tracker.** Test a scale- and rotation-tolerant candidate search with robust 2D–3D resection before the existing independent checks. The offline reference finds useful candidates, but 107 of 825 scorable registrations fail even this loose correctness test. Its poses cannot be accepted blindly. [COLMAP core](https://colmap.github.io/license.html) is BSD-3-Clause with dependencies separately licensed. Classical SIFT and this pose estimator require no trained weights. No verified iPhone throughput for this pipeline. Nothing from that implementation ships here.

## Survey and non-LiDAR controls

In the original six the time-prefix experiment witnesses ≥20% overlap on 498/2,931 (17.0%). The distributed scan has 589/2,393 (24.6%), including 140 locks. This compares a small launch patch and a route revisit. It cannot estimate the prevalence of either case for owners. The second split still falls well short of complete verified coverage. On the _same_ 2,393 pictures and compressed bitstream the small scan obtained 170 locks and the distributed one 202. It gained 74 and lost 42. Per-sequence paired counts in the order XYZ, rotation, desk, room, blank, hall are 163→133, 1→9, 3→14, 2→4, 0→0, 1→42. On eight, 180→317, with 105 gains and one loss on floor alone.

The original pictures-only experiment guessed a 20 cm span without phone poses. Its zero was a bench fault as a proxy for a non-LiDAR phone. With metric drift and paired triangulation, six-sequence availability is still only 1/2,931 and distributed 14/2,393. On eight these become 18/3,526 and 42/2,877. On XYZ all eight metric scan images yielded usable keys, 731 lifted points versus 1,571 over four accepted RGB-D views. The first compressed image locked within 2.57 cm. The next had 399 corners, 55 direct matches, 106 supporting points and failed spread/quality. The following two failed uncertainty/quality and then support disappeared. Across the 245 subsequent misses, 135 were held for confirmation, 107 had no supported fit, two failed uncertainty/quality and one failed spread/quality. This isolates a failure of the scan and tracker combination. It does not measure ARKit itself.

## Gate disposition and repair ceilings

Both revisions fail. The eight-sequence main input produced 234/3,526 locks and 3,813 comparisons. The original distance ref had 12 false frees among 21,892 cells, all from the two desk scans. It freed 10.88% of observed volume. The later ref had 0/1 and opened just 0.0034%. In the distributed comparison those figures are 20/77,177 and 0/2. Outdoor JB3D Tower is a separate pose-only stress case. It produced 0/254 feed and 0/761 native locks. The metric prefix was refused. No independent geometry, Neo 2 imagery, actual packet loss, propellers, vibration or matched shutter and optics were tested.

| Repair experiment                                                             | Maximum additional share in the measured comparison                                                                                                         |
| ----------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Improve independent resection and return after loss                           | 519/2,931 (17.7 points) if every extra correct offline candidate could be safely recognised. Restricting to confirmed overlap gives 244/2,931 (8.3 points). |
| Recover reliable metric landmarks and their spatial spread on non-LiDAR scans | Matching the RGB-D locks could add 198/2,931 (6.8 points) to the RGB-only case. No evidence that all are attainable.                                        |
| Extend scan coverage while keeping the short-scan successes                   | Keeping all 74 paired gains would add 3.1 points on 2,393. The measured net is only 32 (1.3 points).                                                        |

Different baselines make these ceilings non-additive. No safety threshold was relaxed. Even perfect recovery of these measured frames would not qualify the system for flight.

## Scan clearance audit on eight public recordings

Replayed `e24edbfc2` with `b0046a143` on the fixed compressed feed. **All four groups fail the free-space check.** No flight-only conflict occurred with either telemetry setting. The denominators here are cells free at the end of the scan. The larger totals above include cells opened in flight. Each scan is counted once. The two splits reuse observations and should stay separate.

| Scan            | Wrong/free | Two later hits | Near/far | Hull | Over at exposure | Over at arrival | Speed alone, exposure | Speed alone, arrival |
| --------------- | ---------- | -------------- | -------- | ---- | ---------------- | --------------- | --------------------- | -------------------- |
| Prefix depth    | 12/21,807  | 12             | 12/0     | 0    | 0/234            | 0/233           | 0/184                 | 0/183                |
| Prefix pictures | 29/1,595   | 29             | 21/8     | 0    | 0/18             | 0/18            | 0/4                   | 0/4                  |
| Blocks depth    | 20/77,070  | 12             | 20/0     | 1    | 0/317            | 0/314           | 0/168                 | 0/165                |
| Blocks pictures | 43/4,259   | 39             | 33/10    | 0    | 0/42             | 0/42            | 0/11                  | 0/11                 |

A conflict requires a core hit from two held-out exposures. In blocks, eight depth and three pictures-only conflicts have only earlier hits. One further pictures-only cell has just one later hit. The single depth conflict that a padded hull can touch is in the rotation recording and does have repeated later evidence. It fits both the level and recovery envelopes. This is a local placement test. A connected flight path has not been established.

| Public TUM recording | Prefix depth | Blocks depth | Prefix pictures | Blocks pictures |
| -------------------- | ------------ | ------------ | --------------- | --------------- |
| fr1 XYZ              | 0/161        | 0/870        | 1/72            | 2/93            |
| fr1 rotation         | 0/2,796      | 3/3,965      | 0/0             | 0/0             |
| fr1 desk             | 6/554        | 1/693        | 3/49            | 0/72            |
| fr1 room             | 0/343        | 5/4,792      | 4/20            | 6/130           |
| fr1 desk2            | 6/300        | 11/807       | 0/0             | 0/60            |
| fr1 floor            | 0/130        | 0/463        | 3/146           | 2/196           |
| fr3 blank            | 0/787        | 0/1,857      | 18/1,038        | 33/1,615        |
| fr2 hall             | 0/16,736     | 0/63,623     | 0/270           | 0/2,093         |

Zero free cells give no evidence of safe operation. The hall dominates the depth denominator and has a long motion-capture gap. Kinect supplies no LiDAR confidence channel. TUM provides one reference path, so it cannot test whether a second reference would explain a phone violation.

### Evidence behind the conflicts

Exclusive counts use the priority and thresholds in [the diagnostic definitions](PRIVATE.md#diagnosing-a-failed-guard-check). No scene met the moved-object test. Drift needs paired references and is unassessed. Low brightness is a correlation. Mixed returns and missing depth cannot establish surface material.

| Scan            | Thin | Edge mixing | Pair too long | Corner | Dark | Ambiguous return | Unexplained | Single voting view |
| --------------- | ---- | ----------- | ------------- | ------ | ---- | ---------------- | ----------- | ------------------ |
| Prefix depth    | 0    | 0           | 0             | 3      | 6    | 1                | 2           | 4                  |
| Prefix pictures | 1    | 0           | 23            | 1      | 1    | 0                | 3           | 18                 |
| Blocks depth    | 1    | 2           | 0             | 6      | 7    | 1                | 3           | 7                  |
| Blocks pictures | 2    | 0           | 33            | 1      | 2    | 0                | 5           | 27                 |

The last column overlaps the causes. Every representative opening ray ends beyond the far face. None of the disputed cells reopened after a solid vote. The representative ray now minimises miss over **every ray of the opening view**. The older desk analysis above retained the first triggering ray per contributing view. The two miss statistics differ.

The following are medians over disputed cells. Rays and views count clearing support. Later counts independent later exposure timestamps. Delay uses only cells with a later hit. Range and angle refer to the opening ray. Edge is distance to a depth discontinuity in the scan plane. Past measures how far the return lies beyond the cell exit.

| Depth scan      | Rays | Views | Later | Delay s | Range cm | Off axis ° | Edge px | Miss cm | Past cm |
| --------------- | ---- | ----- | ----- | ------- | -------- | ---------- | ------- | ------- | ------- |
| Prefix desk     | 30.5 | 2.5   | 2     | 11.00   | 225.2    | 27.7       | 11.73   | 0.76    | 65.34   |
| Prefix desk2    | 4.5  | 1     | 9.5   | 6.05    | 300.8    | 24.7       | 13.03   | 0.38    | 34.66   |
| Blocks rotation | 43   | 6     | 3     | 10.07   | 317.6    | 15.6       | 1.00    | 1.54    | 89.38   |
| Blocks desk     | 2    | 2     | 2     | 11.37   | 386.5    | 25.3       | 10.00   | 5.24    | 101.16  |
| Blocks room     | 8    | 2     | 0     | —       | 365.0    | 28.5       | 14.00   | 3.10    | 40.60   |
| Blocks desk2    | 4    | 2     | 3     | 6.03    | 293.4    | 25.4       | 15.30   | 1.08    | 30.84   |

At the median disputed point, no depth conflict had an agreeing scan view within 5 cm. Several rays can share one return. Even multiple views can share an edge error. The three rotation conflicts all had multiple voting views and opened from three distinct views. The one touchable by the hull fits `ambiguous_return`. At least two voting views looked more than 5 cm beyond the disputed point and another lacked a reading. This does not identify glass.

In pictures-only, representative pair separations in the four bands below 15, 15–25, 25–40 and at least 40 cm number 21/7/1/0 for prefix and 27/6/5/5 for blocks. The blank recording contributes 16 of the 23 prefix and 30 of the 33 blocks depth overestimates. Its blocks medians are one ray from one view, 14.97 cm baseline, 498.6 cm slant range, 306.8 cm beyond the cell and 27 later observations. Scan Kinect is an offline comparator for triangulation. These checks supply no extra depth to the pictures-only scan.

A second blocks replay of rotation and blank reproduced all previous measurements. On blank the 33 pictures-only conflicts trace to ten representative pairs, median two cells per pair and maximum 15. All ten farther conflicts are here. Eight fit `pair_depth`, one fits `corner`, and one remains unexplained. No padded hull fits around those farther cells in these sparse maps.

### Position against motion capture

Each entry gives scored locks and the maximum error as a percentage of that lock's stated limit, with full helpers at exposure. Age uses the last preceding key. Distance uses the nearest supplied scan centre. There were no locks aged 30 s or more or at least 100 cm from the scan. The frequent losses sharply limit this comparison.

| Band        | Prefix depth | Prefix pictures | Blocks depth | Blocks pictures |
| ----------- | ------------ | --------------- | ------------ | --------------- |
| Under 1 s   | 28 / 72.7%   | 10 / 41.0%      | 51 / 19.1%   | 8 / 56.6%       |
| 1–3 s       | 37 / 17.4%   | 8 / 60.8%       | 223 / 46.4%  | 32 / 63.1%      |
| 3–10 s      | 48 / 39.6%   | —               | 43 / 19.1%   | 2 / 14.2%       |
| 10–30 s     | 121 / 27.3%  | —               | —            | —               |
| Under 25 cm | 185 / 72.7%  | 5 / 19.0%       | 279 / 46.4%  | 42 / 63.1%      |
| 25–50 cm    | 33 / 18.9%   | 5 / 42.2%       | 38 / 22.8%   | —               |
| 50–100 cm   | 16 / 17.4%   | 8 / 60.8%       | —            | —               |

### First safety experiment and price

Withhold scan-free voxels adjacent to a known solid in any of 26 directions. On the fixed depth maps this removes 12/12 and 20/20 conflicts including the hull exposure, costing 5,912/21,807 (27.1%) and 17,807/77,070 (23.1%) free cells. The number touchable by a level padded hull falls from 16,328 to 12,530 and from 55,548 to 44,843. Passage loss in narrow spaces could be larger. This is a static map calculation. The guard and scan remain unchanged.

The buffer misses eight and ten farther pictures-only conflicts. For the largest measured pattern, triangulated depth too far, require confirmation from another baseline before clearing. Even the weaker requirement of two voting views would withhold 18/29 and 27/43 conflicts at a cost of 1,076/1,595 (67.5%) and 2,756/4,259 (64.7%) free cells. Requiring independent support could cost more. These counterfactuals establish neither a guarantee on unseen scenes nor an explanation of private recordings.

To repeat with the local public data, run the two queue jobs sequentially. Each prints one JSON line per public sequence and scan method, including the speed control.

```sh
d="$HOME/.cache/drone-scan"
export HEAVY_CPUS=4 HEAVY_MEM=7G OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
"$d/bin/compile" timeout -k 5 1150 "$d/real-env/bin/python" -IB tools/drone/real/audit_tum.py prefix
"$d/bin/compile" timeout -k 5 1150 "$d/real-env/bin/python" -IB tools/drone/real/audit_tum.py blocks
```

## Counterfactual rules for scan clearance

The [frozen experiment and results](AIR.md) compare all seven policies by recording half, split and sensor, including upper limits, hull cost, synthetic passage connectivity and correlated failure cases. Both selected thresholds had zero observed public conflicts. Common errors defeated both on invented scenes. No guard rule was changed.
