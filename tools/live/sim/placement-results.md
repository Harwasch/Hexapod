# Fixed camera placement results

The split, scoring, thresholds and worker selection were frozen in c674a6d0e
before scoring (rebuilt as 284d3c501). These accuracy results predate the
rebase, feature cache and retry changes. No second accuracy pass was run. See [inputs and protocol](placement.md). The reference
run used the actual cf8703209 automatic and adjustment modules. One pass
per method, with three isolated lanes under heavy on the four-core quota.
Each process had a single assigned core, one OpenCV and BLAS thread, and
a 1280 MiB address space ceiling. Together the three ceilings fit inside
the 4 GiB shared-cpu-4x scene-services machine budget. This measures local
CPU work under limits. Production CPU contention, transfer delays, initial
index build over multiple ticks and other scene services are unmeasured.

## Correction on the experimental branch

**VOID — the 0/24 XFeat result had a scale bug.** The harness extracted
fixed-scale descriptors directly at 960×540 on narrow phone images and
640×360 on wide queries. This made the same object much larger on the
phone grid. Identity and small-translation controls worked. On three
development views, changing only the high-resolution phone extraction
grid to 480 pixels on the long edge and transferring keypoint centres
back to native coordinates recovered all three poses at the original
0.82 cosine threshold. The six-way experiment also used the defective
path. Both rows below are retained only as historical observations.
Any combination with corrected XFeat requires a new, independently
frozen holdout and a single pass. Neither previous split can validate it.
There has been no such pass.

## Development findings

The release got 22/9/0 on 31 cases. Five were rejected for uncertain
geometry. Two wide sparse views had otherwise promising 35/95 and 17/73
inliers. Desk 146 lacked 3D spread, desk 358 had no coarse seed, and
desk 477 had 32/91 inliers. Four reverse views had fewer than 16 matches.
The old automatic simulation varied the optics and noise but gave all
five similarly oriented photos of a stable, richly patterned room. It
missed the combination of clutter, narrow overlap, overlays and damage
to the depth map.

Early isolated chance, retrieval and depth probes accepted poses over
2 cm on development. This motivated stronger cross-view checks for every
Tapo candidate. With stricter convergence, lens and view checks the
selected combination got 24/7/0 and the six-way combination got 23/8/0
on development. Before freezing we also required three local standard
deviations within 2 cm. Development positions can be biased even when
local uncertainty is small.

## Held-out results

Counts are correct / not sure / wrong. Costs are elapsed seconds for all 24,
median and nearest-rank p95 per query in seconds, and process peak RSS in MiB.

| Method                         |  Counts | Total | Median |  p95 |  Peak | Verdict    |
| ------------------------------ | ------: | ----: | -----: | ---: | ----: | ---------- |
| Release                        |  8/15/1 |  53.2 |   2.41 | 3.10 | 324.7 | Fail       |
| Mask and stricter confirmation |  8/15/1 |  54.4 |   2.49 | 3.29 | 327.8 | Fail       |
| c · chance                     |  9/14/1 |  55.6 |   2.52 | 3.32 | 331.8 | Fail       |
| a · retrieval                  | 10/12/2 |  61.8 |   2.88 | 3.57 | 336.3 | Fail       |
| d · pooled seed                |  8/15/1 |  55.7 |   2.49 | 3.43 | 324.4 | Fail       |
| b · XFeat                      |  0/24/0 |  33.9 |   1.45 | 1.67 | 412.5 | VOID       |
| e · native depth               |  7/17/0 |  48.5 |   2.18 | 3.05 | 323.5 | Zero wrong |
| f · wall views                 |  8/15/1 |  74.0 |   3.35 | 4.47 | 330.7 | Fail       |
| All six                        |  6/17/1 |  99.0 |   4.47 | 5.32 | 510.6 | VOID       |
| Selected worker                | 11/13/0 |  54.0 |   2.52 | 3.23 | 325.4 | Zero wrong |

| Kind             | Release | All six (void) | Selected worker |
| ---------------- | ------: | -------------: | --------------: |
| Wide stream2 day |   3/1/0 |          1/3/0 |           3/1/0 |
| Wide stream1 day |   3/1/0 |          3/0/1 |           4/0/0 |
| Wide IR          |   2/1/1 |          2/2/0 |           4/0/0 |
| Reverse sofa     |   0/2/0 |          0/2/0 |           0/2/0 |
| Real room        |   0/3/0 |          0/3/0 |           0/3/0 |
| Real plant       |   0/3/0 |          0/3/0 |           0/3/0 |
| Wrong room       |   0/2/0 |          0/2/0 |           0/2/0 |
| Wrong place      |   0/2/0 |          0/2/0 |           0/2/0 |
| Total            |  8/15/1 |         6/17/1 |         11/13/0 |

### Wrong registrations

| Method                         | Case        |    cm | degrees |
| ------------------------------ | ----------- | ----: | ------: |
| Release                        | 2604-0-ir   | 2.635 |   0.423 |
| Mask and stricter confirmation | 2604-0-ir   | 2.527 |   0.402 |
| c · chance                     | 2604-0-ir   | 2.527 |   0.402 |
| a · retrieval                  | 2604-2-day  | 2.552 |   0.155 |
| a · retrieval                  | 2604-2-main | 2.467 |   0.125 |
| d · pooled seed                | 2604-0-ir   | 2.527 |   0.402 |
| f · wall views                 | 2604-0-ir   | 2.527 |   0.402 |
| All six                        | 2604-2-main | 2.220 |   0.178 |

## Interpretation

The selected worker recovered the sparse main view and both sparse IR views
within tolerance. Its largest error was 1.99522 cm on 2604-2-main. That
margin is very small. The corresponding stream2 day case failed patch
confirmation. Both reverse views were rejected. The historical six-way run
returned an incorrect pose. Both XFeat rows are void as explained above.
Neither XFeat nor the high-wall proposals run in the worker.

All four mismatched pairs were rejected by every method. They provide only
a small check on false acceptance. All six real-image positives were also
rejected by the selected worker. The three room queries stopped at sparse
geometry and the three plant queries at patch geometry. No claim of a
successful placement on a real Tapo camera follows from these results.

## Follow-up CPU replay after the rebase

The accuracy table above is unchanged. The CPU experiment uses only the
three **development** desk cameras against a shared 19-photo scan. The
release here is 61807d5aa with the one-minute report limit. All three
cameras stayed uncertain. Each scheduled placement tick was executed.
Only the four-second sleeps were skipped. See [the protocol](placement.md).

| One simulated hour with three cameras | Release | Cached worker with backoff |
| ------------------------------------- | ------: | -------------------------: |
| Placement ticks                       |     552 |                        896 |
| Attempts                              |    1647 |                         21 |
| Active CPU seconds per attempt        |   0.864 |                      0.863 |
| Total placement CPU seconds           | 1422.68 |                      18.27 |
| Peak process RSS, MiB                 |  268.40 |                     249.24 |
| Retained scan buffers, MiB            |   10.31 |                      18.01 |
| Phone preview reads                   |      12 |                         19 |

CPU time is process time including worker threads. Divide the sum for
ticks with attempts by the number of attempted solves for the per-attempt
value. The hourly total also includes ticks without attempts (0.146 CPU
seconds on the new worker). The 98.7% saving comes primarily from waiting
between attempts. The full scan index costs seven more initial preview
reads. Metadata polling stays on the four-second loop after each tick.
Shorter ticks mean more metadata polls. The replay uses in-memory replies,
so these costs exclude the API, networking and video ingestion.

Each process ran under heavy on one assigned CPU with a 1280 MiB
address-space limit, single-threaded OpenCV and BLAS, and two allocator
arenas. Three concurrent release processes fit within the four-core,
4 GiB scene-services budget. A first attempt with longer release intervals
hit an OpenCV allocation failure under that per-process limit. The table
sums twelve measured 300 s intervals, one cold and eleven prewarmed.
Each stops after the tick crossing its deadline. The release peak is
the largest interval RSS. A continuous release hour could peak higher.
The cached worker ran one uninterrupted 3600 s replay to preserve its
backoff history. These measurements describe stationary failures only.
Frequent changes can cause more solves. Scan cache sizes count retained
array and byte buffers, excluding Python object overhead.

Additional development checks found identical points, descriptors and
patches in 358 preparations across 179 photos and both depth masks.
Four worker calibration writes matched the previous integrated solver
byte for byte. No held-out accuracy cases were run again.
