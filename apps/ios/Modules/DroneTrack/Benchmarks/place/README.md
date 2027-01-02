# Place search experiments

See [results, versions and remaining failures](RESULTS.md) for the measured comparison.

The original tracker is e24edbfc2. From this branch run `apps/ios/Modules/DroneTrack/Benchmarks/place/run-cost`
at the repository root with the local real recording environment. This extracts
only the two feed helpers from 74e7bade8. No downloads. Keep all results in
`~/.cache/drone-scan/out/place`.

## Cost gate

Core Ultra 9 285H, CPU 2, one thread, release Clang C++17. Time with the thread
CPU clock. The first 79 decoded XYZ feed pictures stand in for scan views, the
next warms up each benchmark, and the following 64 are the same queries at each
size. Use a nominal 2 m depth for every point, including edges. The overlapping
views stress repeated fits. This measures cost at the selected **sizes** and
does not measure simulator accuracy or real-world fit frequency.

The standard home flight has 26 views. The extended home and factory sweeps
can have up to 47 (41 plus six lowered views). The ranch adds up to 32 walking
views. The ninth pad replay has 72. See DroneKit's Simulated/Spin.swift,
Sortie/World.swift and DroneTrackTests/Pad.swift. Memory is retained key and
vector capacity, excluding the existing scan images, allocator overhead and
temporary query storage. Search includes building the query indices, direct and
mirrored matches across every view. Fit includes every call to the tracker's
deterministic robust 2D–3D pose solver.

Uncapped, up to 384 points per view. Thread CPU in ms, p95 per stage and for
the complete pass. Stage percentiles need not add up.

| Views | Points |   Bytes | Extract | Search |   Fit | Total |
| ----: | -----: | ------: | ------: | -----: | ----: | ----: |
|     8 |   3043 |  535760 |    6.16 |   4.05 |  1.79 | 10.90 |
|    26 |   9833 | 1731232 |    6.30 |  11.95 |  5.13 | 21.03 |
|    47 |  17525 | 3085528 |    6.49 |  20.71 | 10.15 | 34.10 |
|    72 |  26509 | 4667312 |    6.31 |  30.63 | 13.39 | 47.10 |
|    79 |  28972 | 5100968 |    6.27 |  31.52 | 14.05 | 49.71 |

iPhone **ESTIMATE** uses 3× desktop CPU time for both tracking and search,
a stress assumption to allow for slower sustained execution and contention.
No device calibration. Reserve 13.36 ms desktop CPU for tracking, the worst
in the module README's seeded replays. This leaves 19.97 ms of desktop CPU
for a same-picture search at 10 Hz. The uncapped ranch would take about
189 ms combined. Restrict the entire scan to 4096 points divided equally
across views, keeping the strongest responses at all three scales.

The detector uses structure tensor peaks and oriented gradient histograms.
It is original C++ with no runtime library or weights added. The US SIFT
patent [US6711293B1](https://patents.google.com/patent/US6711293B1/en)
is listed as “Expired - Lifetime” with anticipated expiration March 6, 2020.

## Offline feature comparison

`setup-side` stages the pinned XFeat checkpoint and a binary NumPy wheel.
Keep both in the local jail output directory. `learned.py` sends only
downsampled scan images and covered flight frames to the network-disabled
`drone-scan/bin/jail`. `xfeat.py` implements sparse inference there with
NumPy, on one core. The checkpoint is checked before decoding. No downloaded
Python model code is run. No weights, packages or model code enter the app.

At VeRLab revision `e92685f57f8318b18725c5c8c0bd28c7fe188d9a` the
[repository licence](https://github.com/verlab/accelerated_features/blob/e92685f57f8318b18725c5c8c0bd28c7fe188d9a/LICENSE)
is Apache 2.0. Section 2 grants “a perpetual, worldwide, non-exclusive, no-charge,
royalty-free, irrevocable copyright license”. Section 3 includes “use, offer
to sell, sell, import, and otherwise transfer the Work”. The
[weights](https://github.com/verlab/accelerated_features/tree/e92685f57f8318b18725c5c8c0bd28c7fe188d9a/weights)
are part of that same repository. I found no separate licence or explicit
statement about the checkpoint in that directory. The only grant I found
for the weights is the repository grant quoted here.
[Issue 123](https://github.com/verlab/accelerated_features/issues/123)
asks about this. Treat the checkpoint as an offline comparison only.
Recheck explicit rights before considering distribution.

Both standalone comparisons use up to 384 descriptors per view, the same
depth screening, one owner per query point, squared distance ratio, robust
2D–3D fit and reflected and competing pose veto. XFeat compares all 64-float
descriptors and extracts the flipped image separately. The small C++ version
uses four hash tables over 128 byte bins and reflects the bins analytically.

## Background budget

Capped at 4,096 descriptors spread over all scan views. Same cost method
and CPU as above in a separate run. P95 thread CPU time in ms.

| Views | Points |  Bytes | Extract | Search |  Fit | Total |
| ----: | -----: | -----: | ------: | -----: | ---: | ----: |
|     8 |   3043 | 535760 |    5.82 |   3.47 | 1.41 |  9.94 |
|    26 |   4082 | 719056 |    5.58 |   4.53 | 3.52 | 13.06 |
|    47 |   4089 | 720792 |    4.97 |   5.17 | 4.62 | 13.72 |
|    72 |   4032 | 711360 |    4.90 |   4.57 | 5.46 | 13.80 |
|    79 |   4029 | 711000 |    4.81 |   4.33 | 5.13 | 13.16 |

The two 8-view measurements run identical algorithms. Use the slower one
for both candidates. In addition to about 40 ms of tracking, reserve 20 ms
of each 100 for decoding and map work. This is an assumed allowance. The
phone figures below are **ESTIMATES**, 3× the desktop search CPU, with a
40% duty cycle for the service time. Time to consume a result also depends
on the next usable picture. No timing here measures dispatch overhead,
the optical transfer or a phone running the entire pipeline.

| Views | Full CPU ms | Capped CPU ms | Full service ms | Capped service ms |
| ----: | ----------: | ------------: | --------------: | ----------------: |
|     8 |        32.7 |          32.7 |              82 |                82 |
|    26 |        63.1 |          39.2 |             158 |                98 |
|    47 |       102.3 |          41.2 |             256 |               103 |
|    72 |       141.3 |          41.4 |             353 |               103 |
|    79 |       149.1 |          39.5 |             373 |                99 |

## Reproduction

Run from the repository root. Use the shared compile queue, one job at a
time, and limit builds to four workers. The direct commands `run-cost` and
`check` enter the queue themselves. `tests`, `replay`, `compose`, `flight`
and `pads` are inner commands that must run inside the queue.

- Use `check dev NAME` on XYZ, rotation and desk. After freezing a version,
  use `check check NAME` once for the other five recordings. Finally run
  `TRACKER_REF=... check gate NAME` on the merged tracker. Tables come from
  `python3 tables.py DIR...` over completed passes, with no image access.
- `compose` overlays the same distance code as the historical benchmark,
  extracting the staging operations from 74e7bade8 with depth b0046a143.
  The stereo window inserts extra tracks, so a plain e24edbfc2 build is
  a different baseline. The scorer checks every original lock decision.
- `DT_PLACE_REPLAY` evaluates the same worker deterministically at the first
  usable picture after the modelled completion time. In a normal build the
  worker runs asynchronously. Only one query can be in flight. There is
  no backlog. At a loss of support idle pacing can end early. Searches
  already running must finish. A stale answer, a gap over 240 ms, a broken
  optical chain or total age over 600 ms prevents transfer.
- Compare camera pose at exposure within 20 cm, five degrees, the reported
  arrival position bound at age zero and any stated picture-time turn bound.
  Report arrival position overruns against the later truth separately.
  A lock without truth is unknown. For proposals alone, use the optical
  error model in `Propose.cpp` with no motion or turn statement. It is a
  scoring proxy only. Longest silence includes each missing picture through
  the next timestamp, with 100 ms at the end. Covered gaps break at every
  picture outside the fixed 20% overlap mask.

### Simulator inputs

Export `O=$HOME/.cache/drone-scan/out/place` and
`B=apps/ios/Modules/DroneTrack/Benchmarks/place` at the repository root.
Use `HEAVY_CPUS=4` and wrap each build or test command in
`~/.cache/drone-scan/bin/compile timeout 1700`. No other simulations
are needed.

- `"$B/flight" NAME` stages the base and current tracker from Git, adds
  reference columns to the long-flight test output, and runs only routes
  0–7. With NAME equal to `gate` it reuses the existing baseline and runs
  only the merged candidates. Compare completed CSVs with
  `python3 "$B/flight.py" "$O"/NAME-{before,full,cap}`, replacing NAME
  with the actual run label. The original long-flight assertions can
  fail even when every usable lock is inside the limit.
- For `"$B/pads"`, stage DroneKit and DroneTrack from e24edbfc2 under
  `$O/base/apps/ios/Modules` with git archive. Build the baseline with
  `MODULES="$O/base/apps/ios/Modules" "$B/replay" "$O/base-replay"`, copy
  `$O/base-replay/.build/release/Replay` to `$O/before`, and build the
  candidate via `"$B/replay" "$O/replay"`. Both consumers receive the
  same simulated camera and packet stream.
