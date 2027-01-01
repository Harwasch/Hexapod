# Offline room and overview projections

Simulation only. [Raw rows](ROOM-SCANS.csv) include each pass, metres, seconds, plan time in ms, intersections, all three scores, and slope. Reproduce with `apps/ios/Modules/DroneExplore/Offline/scans.sh` in one Linux compile slot. This is the whole-room solver before live admission. [Camera assumptions and guide cards](ROOM-DETAIL.md).

## Different home layouts

The eight layouts are `homes:1–8`, using layout seed modulo eight. The earlier [reference experiment](ROOM-RESULTS.md) varied seed within layout 1. The simulated person supplies the same confirmed starting-room rectangle in all arms. A separate scorer clips reachable Surface patches and Footprint cells to that room. 3D is paired surface area within 5 m. Close is paired top-facing horizontal area at 2.5 mm/pixel. Each group below gives cumulative views / metres / seconds and 3D / close percentages. Time uses the original optimistic overlap model. All exposures are stationary for the judge. An intersecting route can still get a high score.

Use the measured phone walk for passes 1 and 2. Pass 1 prioritises the entire room. Spend remaining time on close views up to 540 s or exhaustion of positive predicted gain. “Replay” is a separate **first** pass after adding 12 noisy depth images above the pad. Cuts count true obstacles intersected by optimistic first-pass segments before and after replay. The final columns use the true-world Tour reference, which alone knows the world during selection.

| Home | Pass 1        | %           | Through pass 2 | %           | Replay %    | Cuts  | Reference      | %           |
| ---- | ------------- | ----------- | -------------- | ----------- | ----------- | ----- | -------------- | ----------- |
| 1    | 19 / 31 / 71  | 93.2 / 13.6 | 33 / 56 / 135  | 94.6 / 86.4 | 95.5 / 36.7 | 1 → 0 | 58 / 63 / 195  | 99.0 / 83.6 |
| 2    | 25 / 36 / 94  | 94.7 / 35.3 | 41 / 66 / 165  | 95.4 / 91.7 | 96.6 / 44.9 | 1 → 0 | 68 / 75 / 228  | 99.0 / 86.6 |
| 3    | 18 / 26 / 69  | 92.9 / 31.7 | 28 / 44 / 115  | 93.9 / 85.5 | 94.0 / 52.5 | 5 → 0 | 62 / 59 / 189  | 99.2 / 88.7 |
| 4    | 24 / 33 / 82  | 94.4 / 33.4 | 42 / 59 / 159  | 96.3 / 93.5 | 96.6 / 39.3 | 2 → 0 | 53 / 59 / 194  | 99.0 / 69.0 |
| 5    | 25 / 35 / 83  | 94.7 / 43.0 | 36 / 49 / 120  | 94.9 / 89.3 | 94.9 / 38.5 | 2 → 0 | 58 / 59 / 182  | 98.6 / 92.6 |
| 6    | 15 / 18 / 52  | 92.7 / 10.4 | 33 / 50 / 124  | 94.8 / 88.5 | 96.4 / 37.2 | 0 → 0 | 61 / 66 / 204  | 98.8 / 82.9 |
| 7    | 36 / 50 / 129 | 89.2 / 30.2 | 53 / 84 / 207  | 89.8 / 91.0 | 88.7 / 25.8 | 0 → 0 | 93 / 100 / 276 | 97.2 / 82.5 |
| 8    | 17 / 23 / 62  | 92.4 / 25.6 | 28 / 41 / 107  | 93.7 / 90.0 | 95.1 / 50.7 | 2 → 0 | 49 / 50 / 172  | 98.5 / 73.3 |

Only measured home 6 selected a third pass, ending at 34 views / 55.3 m / 142.8 s and 94.8% / 88.8%. Across the eight measured scans the mean went from 93.0% / 27.9% to 94.2% / 89.5% after detail. The measured full proposals still cut 22 segments in total. These are targets for repair before execution.

## How much the scan matters

The adapter at 59dd39546 runs the simulated `--phone-scan measured` placement walk, sensor noise and SpinPictures registration. It differs from the kind spin in trajectory as well as errors. Use only the branch's free cells inside the launch prism. All other phone samples are hints. **None of the 16 measured scans passed the full 1.32 m launch sweep** with the audit margin. The projection assumes a hover for comparison. It grants no takeoff. Flight trials use the separate F harness scan.

Each hole is applied independently to the kind scan. Erase returns near the positive X wall, omit a 90° heading sector, erase hits on the largest qualifying furniture box by diagonal, or shift reported cameras 5 cm in X and rotate 1°. The fixture only uses geometry to erase pixels. The wall remains in the confirmed outline. The replay uses the simulated phoneDepth noise, missing rays, pose drift and bounds at three elevations and four bearings as a controlled proxy for later observations. It does not model the real airborne tracker. The oracle is pinned at 99dbb2681.

| Eight-home mean     | First 3D / close % | Replay 3D / close % | First cuts total → replay | Through detail 3D / close % | First / replay ms |
| ------------------- | ------------------ | ------------------- | ------------------------- | --------------------------- | ----------------- |
| Kind                | 95.1 / 43.2        | 95.2 / 46.9         | 4 → 2                     | 95.4 / 92.1                 | 67.8 / 69.1       |
| Measured            | 93.0 / 27.9        | 94.7 / 40.7         | 13 → 0                    | 94.2 / 89.5                 | 73.9 / 69.5       |
| Missing wall        | 95.2 / 45.7        | 95.1 / 45.9         | 4 → 2                     | 95.5 / 92.1                 | 69.8 / 70.0       |
| Missing quarter     | 95.1 / 43.9        | 95.1 / 47.7         | 6 → 2                     | 95.4 / 92.3                 | 67.2 / 68.7       |
| Missing furniture   | 94.5 / 38.1        | 95.3 / 46.1         | 10 → 2                    | 95.0 / 91.7                 | 66.8 / 70.6       |
| Registration offset | 95.0 / 50.0        | 95.3 / 48.8         | 5 → 2                     | 95.3 / 91.2                 | 67.1 / 64.9       |

The measured first pass lost 2.1 points of 3D and 15.3 points of close. The next looks removed all 13 intersecting first-pass segments, though coverage sometimes fell, particularly on home 7. Changing the candidate order can improve the score by chance. Treat the intersection count separately. The slowest replay took 164.2 ms. These are single release timings on Linux. The phone target remains 250 ms and has no device measurement.

## One battery in larger places

Measured hints, no flights. Grade is the fitted rise per metre along X. The simulated ranch grade is 0.032. Metres include return. Seconds include a return quote and allowance. Coarse is horizontal area at 1 cm/pixel before and after replay. 3D / close are initial percentages. A zero 3D result is expected when the ground lies beyond 5 m. Obstacles and the ranch exclusion limit the prefix. The one-battery numbers describe proposed overview photographs. In particular the factory has many blocked segments and cannot promise this yield without detours. No detail area was selected.

| Site      | Grade   | m     | s     | Coarse %    | 3D / close % | Cuts    |
| --------- | ------- | ----- | ----- | ----------- | ------------ | ------- |
| factory 1 | -0.0005 | 182.4 | 537.2 | 14.4 → 13.8 | 0.29 / 0.23  | 17 → 18 |
| factory 2 | -0.0010 | 182.4 | 537.2 | 14.4 → 13.8 | 0.29 / 0.23  | 17 → 18 |
| factory 3 | 0.0001  | 182.4 | 537.2 | 14.6 → 14.1 | 0.29 / 0.23  | 17 → 18 |
| factory 4 | 0.0006  | 186.0 | 527.2 | 14.5 → 14.4 | 0.19 / 0.17  | 8 → 1   |
| ranch 1   | 0.0300  | 144.4 | 416.3 | 17.7 → 17.1 | 0.00 / 0.00  | 1 → 1   |
| ranch 2   | 0.0298  | 146.0 | 413.4 | 18.1 → 16.9 | 0.00 / 0.00  | 1 → 1   |
| ranch 3   | 0.0310  | 144.4 | 416.3 | 17.4 → 16.9 | 0.00 / 0.00  | 1 → 1   |
| ranch 4   | 0.0326  | 144.4 | 416.3 | 17.2 → 16.3 | 0.00 / 0.00  | 1 → 0   |
