# Place search experiments

Start from tracker e24edbfc2. Run `apps/ios/Modules/DroneTrack/Benchmarks/place/run-cost`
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

| Views | Points | Bytes | Extract | Search | Fit | Total |
| ----: | -----: | ----: | ------: | -----: | --: | ----: |
| 8 | 3043 | 535760 | 6.16 | 4.05 | 1.79 | 10.90 |
| 26 | 9833 | 1731232 | 6.30 | 11.95 | 5.13 | 21.03 |
| 47 | 17525 | 3085528 | 6.49 | 20.71 | 10.15 | 34.10 |
| 72 | 26509 | 4667312 | 6.31 | 30.63 | 13.39 | 47.10 |
| 79 | 28972 | 5100968 | 6.27 | 31.52 | 14.05 | 49.71 |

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
