# Whole-room tour comparison

**Simulation only. No flights.** The [design](ROOM-PLAN.md) separates desired pictures from admitted
motion. Every percentage below scores proposed camera poses, including poses beyond a blocked leg.
No route here has passed the live map, return, tracking, battery or guard checks.

Across eight homes the replan averaged **29 views, 33.7 m, 88 s and 95.6%** of reachable 3D area.
The true-world reference averaged 62.5 views and 99.0%. Close horizontal detail shows the cost of
choosing for surface area alone (39.0% versus 84.5%). The extra pad frames barely changed mean
3D coverage (95.8% to 95.6%). They add no baseline.

The factory and ranch **cannot be treated as single flights**. Both have dozens of conflicts with
unseen geometry. The ranch estimate assumes level ground at the launch height and misses much of the
sloping property. Even the coarse true-world solver covers only 59.1% there. The 250 ms replan
target was exceeded in all four factory runs on Linux. Phone timing remains unmeasured.

## After map growth and true-world comparison

Each pair is **proposal / true-world tour**. Time includes returning to hover above the pad. The final
column counts proposed segments intersecting geometry in a separate level hull plus 8 cm check.
All reference counts were zero. A zero here says nothing about braking, pose error or proof of air.

| Seed      |       Views |         Route m |           Seconds |          3D % |       Plan ms | Conflicts |
| --------- | ----------: | --------------: | ----------------: | ------------: | ------------: | --------: |
| Home 1    |     29 / 58 |     36.5 / 62.6 |      88.1 / 195.2 | 96.44 / 98.98 |   56.4 / 64.6 |         0 |
| Home 2    |     30 / 62 |     36.1 / 71.5 |      93.8 / 210.2 | 96.20 / 99.22 |   59.5 / 61.0 |         0 |
| Home 3    |     32 / 60 |     30.0 / 61.7 |      89.7 / 202.4 | 96.32 / 99.20 |   68.2 / 65.8 |         0 |
| Home 4    |     30 / 61 |     39.4 / 69.1 |      98.3 / 203.9 | 96.20 / 99.05 |   58.9 / 59.6 |         0 |
| Home 5    |     26 / 66 |     30.4 / 77.5 |      80.7 / 223.9 | 94.78 / 99.03 |   52.8 / 60.5 |         0 |
| Home 6    |     32 / 65 |     36.1 / 74.2 |      93.4 / 219.1 | 96.24 / 98.96 |   61.8 / 61.9 |         0 |
| Home 7    |     27 / 59 |     29.4 / 64.7 |      84.0 / 205.6 | 95.18 / 98.82 |   64.2 / 65.0 |         0 |
| Home 8    |     26 / 69 |     31.3 / 76.5 |      77.4 / 242.5 | 93.69 / 98.69 |   60.8 / 68.3 |         0 |
| Factory 1 | 2237 / 2906 | 4194.5 / 4987.3 | 12453.4 / 14543.8 | 74.95 / 79.75 | 268.9 / 226.1 |        72 |
| Factory 2 | 2235 / 2882 | 4133.3 / 4817.8 | 12361.2 / 14295.8 | 75.05 / 79.64 | 268.7 / 249.2 |        67 |
| Factory 3 | 2227 / 2892 | 4305.5 / 4875.1 | 12577.6 / 14400.7 | 74.86 / 79.90 | 275.4 / 212.3 |        70 |
| Factory 4 | 2235 / 2911 | 4285.0 / 4961.1 | 12555.4 / 14636.0 | 74.87 / 79.98 | 315.0 / 237.3 |        68 |
| Ranch 1   | 1051 / 1284 | 2394.8 / 3817.0 |   6095.4 / 9074.0 | 34.22 / 59.17 | 140.5 / 166.7 |        66 |
| Ranch 2   | 1048 / 1288 | 2451.8 / 3808.7 |   6209.6 / 9051.5 | 34.15 / 58.94 | 139.9 / 158.4 |        68 |
| Ranch 3   | 1039 / 1312 | 2474.7 / 3731.3 |   6234.0 / 8936.0 | 34.62 / 59.21 | 136.6 / 157.6 |        70 |
| Ranch 4   | 1038 / 1294 | 2450.9 / 3783.5 |   6171.3 / 9016.1 | 34.27 / 58.98 | 135.4 / 158.8 |        73 |

## First plan from the phone spin

| Seed      | Views | Route m | Seconds |  3D % | Plan ms | Conflicts |
| --------- | ----: | ------: | ------: | ----: | ------: | --------: |
| Home 1    |    25 |    36.4 |    86.5 | 95.93 |    74.7 |         0 |
| Home 2    |    34 |    42.4 |   101.8 | 96.31 |    59.8 |         0 |
| Home 3    |    31 |    38.5 |   101.3 | 96.36 |    57.9 |         0 |
| Home 4    |    32 |    40.4 |    95.6 | 96.05 |    59.9 |         0 |
| Home 5    |    28 |    31.4 |    78.6 | 95.21 |    63.2 |         0 |
| Home 6    |    33 |    39.1 |   102.7 | 96.32 |    59.4 |         0 |
| Home 7    |    28 |    30.2 |    83.6 | 95.75 |    58.4 |         0 |
| Home 8    |    28 |    34.2 |    85.8 | 94.65 |    63.2 |         0 |
| Factory 1 |  2237 |  4199.3 | 12450.4 | 74.95 |   271.8 |        65 |
| Factory 2 |  2237 |  4112.0 | 12343.8 | 75.01 |   304.8 |        69 |
| Factory 3 |  2228 |  4211.6 | 12394.5 | 74.84 |   281.6 |        68 |
| Factory 4 |  2236 |  4245.4 | 12562.4 | 74.89 |   301.5 |        64 |
| Ranch 1   |  1049 |  2467.6 |  6255.8 | 34.23 |   133.9 |        66 |
| Ranch 2   |  1048 |  2463.0 |  6225.9 | 34.15 |   143.1 |        68 |
| Ranch 3   |  1038 |  2523.2 |  6322.0 | 34.54 |   135.1 |        70 |
| Ranch 4   |  1037 |  2494.2 |  6246.4 | 34.25 |   132.5 |        71 |

## Horizontal detail within the confirmed room

Footprint scores the highest upward face at each sample. Coarse requires 10 mm/pixel or better and
close requires 2.5 mm/pixel or better. Each pair is **coarse % / close %**.

| Seed   |          Spin |  After growth |     True tour |
| ------ | ------------: | ------------: | ------------: |
| Home 1 | 96.97 / 29.70 | 97.58 / 47.58 | 99.09 / 83.64 |
| Home 2 | 98.05 / 34.74 | 97.40 / 47.40 | 99.03 / 82.79 |
| Home 3 | 97.88 / 27.27 | 98.48 / 43.94 | 99.09 / 84.85 |
| Home 4 | 96.67 / 35.76 | 97.58 / 23.94 | 99.09 / 83.03 |
| Home 5 | 97.02 / 35.71 | 96.73 / 34.52 | 99.11 / 84.82 |
| Home 6 | 97.46 / 42.86 | 97.14 / 40.32 | 98.41 / 88.25 |
| Home 7 | 96.36 / 40.00 | 95.76 / 36.97 | 98.48 / 85.76 |
| Home 8 | 97.16 / 35.23 | 97.16 / 36.93 | 99.15 / 82.95 |

## What was measured

- Homes use layout 1, seeds 1–8. The simulated person confirms the starting rectangle up to the
  doorway. Factory and ranch use seeds 1–4, launches (2, −5) and (20, 32.5) m, full lots and the
  drawn ranch wire exclusion. The planner handles a single rectangular confirmation.
- The first snapshot integrates the noisy extended 5 m phone spin and mesh. The second adds 12
  simulated 64 × 36 depth images from the same hover at four headings and three tilts, with exact
  registration, axial depths up to 5 m and declared 2.5% range error and 4 cm position bound.
  Survey receives the frames normally. No simulator boxes, slope or visibility tests enter the
  proposal. There is no tracker replay or simulated progress along the proposed path.
- The solver fits local surface tangents, adds a rectangular shell (ground alone on the ranch)
  and samples three heights on a 0.8 m or 3 m grid. It ranks area gains for first and second
  rays 1 to 3, orders the selected views by nearest neighbour and bounded 2-opt, then inserts
  bends around known obstructions. Its sampled clearance is speculative. This proof omits
  live leg admission, scheduling proof views, dynamic zones, checkpoints and battery splits.
- Both arms use the unmodified Surface scorer at nominal views in route order. The denominator
  is reachable area within the starting room or across the full lot, including targets that
  may be hard to see under mission constraints. Wires are excluded from Surface.
- Homes use Tour and its permission flood at `99dbb2681` with this checkout's simulator profile
  and the starting-room mission. The earlier 69-view projection used the whole home. Tour's
  dense horizontal pass is home-only. On large lots the reference uses the same coarse optimiser
  with true intersections, occlusion and every 25th reachable patch per tile for selection.
  Scoring still uses all patches. Neither reference is an upper bound.
- Seconds overlap 0.5 m/s translation with yaw up to 0.1 rad/s and tilt up to 0.35 rad/s.
  Residual yaw uses the stationary VisualGuidance limit for 10 Hz. No acceleration, holds,
  extra proof pictures, takeoff or landing time. Plan ms is one Linux release wall-clock
  measurement per snapshot, excluding sensor integration, independent Surface construction
  and rescoring. The reference clock includes its own candidate generation and routing.

## Reproduce

From the repository root with Swift 6.2 on Linux and both pinned commits available locally, run

```bash
export HEAVY_CPUS=4 TMPDIR="$HOME/.cache/drone-scan/tmp"
export SWIFTPM_MODULECACHE_OVERRIDE="$HOME/.cache/drone-scan/out/room-plan/cache/swift"
export CLANG_MODULE_CACHE_PATH="$SWIFTPM_MODULECACHE_OVERRIDE"
"$HOME/.cache/drone-scan/bin/compile" timeout -k 4 880 taskset -c 0-3 \
  apps/ios/Modules/DroneExplore/Offline/compare.sh
```

The [test script](../../apps/ios/Modules/DroneExplore/Offline/compare.sh) stages a temporary Swift
package. The base explorer uses a missing optional DepthView field, so the script applies the
three-line declaration from `1d917cd54` there when needed. It extracts only the reference planning
code. Each output row lists spin, replan and reference in that order. Each group gives views,
metres, seconds, plan ms, conflicts, 3D %, then coarse and close % for homes.
