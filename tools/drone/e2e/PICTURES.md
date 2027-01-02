# Indoor pilot pictures and tracker controls

**Simulated DroneTracker · position easier than real**

## Current comparison against d310ba9a5

On the stationary factory, **76.8%** of descriptors matched between
neighbours, up from **40.2%**. The nearly still public stretches kept
**77.9%**. Factory matches grew from 21,336 / 53,075 to 34,468 / 44,881
over 99 picture pairs. The new filter finds fewer descriptors and keeps
more of them. All three pooled statistics moved closer to the published
real targets. This is an in-sample fit.

| 10 Hz H.264 audit | Pictures | Sharpness | Flat % | Kept % |
|---|---:|---:|---:|---:|
| Six public recordings, section F | 2,931 | 271 | 50.5 | 58.0 |
| Same paths before | 1,161 | 277.30 | 52.17 | 57.50 |
| Same paths after | 1,161 | 272.82 | 50.71 | 58.26 |
| Home after | 900 | 269.23 | 51.14 | 60.84 |
| Stationary factory after | 100 | 250.03 | 68.84 | 76.80 |
| Outdoor ranch, unchanged | 161 | 1,833.26 | 21.87 | 35.32 |

Pooled retention was 426,111 / 741,098 before and 431,451 / 740,587
after. Pooled contrast is still low (41.0 vs 69.6) and the noise proxy
is high (0.74 vs 0.49). The fixed camera is useful for checking temporal
stability. It still gives no evidence of successful localization.

### HEVC tracker ea9853aa5 on the same paths

Both builds used the same three seed-2 traces with perfect helper readings,
guard build `81e0b7f2a`, explorer `f66b93ba7` and simulator `f302b3e0a`.
All 1,161 picture indices, timestamps and submission flags matched. The
home gained three individual locks and lost one. The additional turns
use the launch and receipt schedule described below.

| Path | Submitted | Locks before | Locks after |
|---|---:|---:|---:|
| Home | 893 | 849 | 851 |
| Stationary factory | 100 | 0 | 0 |
| Ranch | 157 | 78 | 78 |
| **Three paths** | **1,150** | **927** | **929** |
| 3° per picture | 98 | 98 | 98 |
| 6° per picture | 98 | 98 | 98 |
| 8.5° per picture | 98 | 71 | 88 |

In increasing turn order the H.264 descriptor retention changed from
56.3 / 46.9 / 39.9% to 54.5 / 45.5 / 38.0%. The fastest HEVC tracker
control got easier even as H.264 retention fell. The real recordings
can still be much harder. Neither series measures a real aircraft.

For a separate 30 s closed-loop check with realistic readings, own walls,
zero sustained wind and the same revisions, usable camera locks on picture
ticks were 298 → 297 / 300 on homes 1 and 291 → 293 / 300 on homes 4.
All four runs exited 0 with no contact and were still flying at cutoff.
Home 1's final guard reason changed from `explorer` to `stale` (0 → 6
stale ticks). Home 4 had 16 → 12 stale ticks. These paths can diverge.
The combined 589 → 590 / 600 does not establish a tracking improvement.

For reproduction use [the control commands](README.md#indoor-picture-calibration)
with each revision's own inventory. The previous camera is the default at
`d310ba9a5`. The legacy switch selects the earlier unfiltered camera.

## How stable were the real stretches?

I used only the six original per-picture metrics CSVs from section F.
Run `python3 tools/drone/e2e/still_audit.py PATH_TO_AUDIT_CSVS`.
Each interval used two valid poses under 150 ms apart. The displacement
and angle are the recorded rates multiplied by that interval. Gaps,
missing poses and clip boundaries break a run. The counts below require
at least two consecutive qualifying intervals (three pictures). Matches
are pooled by descriptor, as in section F.

| Maximum per interval | Stretches | Intervals | Matches / tested | Kept |
|---|---:|---:|---:|---:|
| 1 mm and 0.1° | 0 | 0 | — | — |
| 5 mm and 0.25° | 1 | 2 | 1,187 / 1,546 | 76.8% |
| 10 mm and 0.5° | 5 | 18 | 10,804 / 13,871 | 77.9% |

The wider band contains XYZ (14 intervals, 78.4%), desk (2, 73.4%)
and room (2, 79.1%). Requiring three consecutive intervals leaves only
XYZ, with 7,289 / 9,253 (78.8%) over 12 intervals. There was no exactly
stationary pair with valid motion. These moving handheld recordings give
a rough comparison for the fixed camera. The observations share frames
and the same scenes. They cannot establish a stationary Neo 2 target.

## Stabilising the indoor sensor

The before column above uses the selected setting at `d310ba9a5`. The
older `legacy_picture=1` camera kept 90.9% on the same factory path.

A noisy signal enters the nonlinear local filter. To test the effect
of unstable input, I held the simulated exposure sequence and spatial
coefficients fixed (200 effective electrons, 18 luma threshold, 0.175
detail weight). With no history the stationary factory kept 37.9%.
With previous-exposure weights 0.55, 0.75 and 0.90 it kept 66.7%,
77.8% and 84.1%. This identifies a source of instability. It does
not isolate the threshold from the downstream codec.

The new pilot smooths RGB and luma **before** local contrast on noisy
480×270 indoor frames. The previous filtered exposure carries up to
82% weight, falling linearly to zero at 0.25 pixel of maximum image
motion. Changes above 40 luma levels bypass history at that pixel.
A gap of 1.5 frame periods resets the filter. Motion comes from the
existing optical projection and stays inside the sensor. The exposure
meter still sees the unsmoothed signal. Those cutoffs are assumptions.

I fitted the temporal weight, effective indoor signal (180 electrons)
and centre weight (18%) jointly. At 200 electrons one trial restored
77.9% on the factory but raised pooled retention to 59.3%. I required
the absolute difference from each of the three published pooled targets
to stay within the previous fit's difference. I used 77.9% as the
near-still reference. No tracker results entered this selection.
Settings live in the [inventory](../../../docs/drone/ASSUMPTIONS.md).

## Historical comparison at d310ba9a5

The reference is section F of `tools/drone/real/FINDINGS.md` at
`74e7bade8`. It pools 2,931 pictures from six real sequences and 1,161
simulated pictures from home (900), stationary factory (100) and ranch
(161). No Neo 2 calibration is available. This is a fit to those image
statistics. It is not an independent validation set.

For this earlier test I rerendered the saved seed-2 poses for both treatments with the same
`f302b3e0a` scenes, lens, optical integration, timing, link receipts and
telemetry. The historical baseline uses `legacy_picture=1`. The original factory
recording predates the current exposure path. Its archived median luma was
105 versus 112 in replay. The paired baseline therefore differs slightly
from the historical pooled line. The published line stays visible.

The optical audit follows the real team's 480×270, 10 Hz, 1 Mbps H.264
protocol, separately per clip. Sharpness is median Laplacian variance.
Flat is the median percentage of 8×8 luma blocks with standard deviation
below 5 on the first 264 rows. Kept pools the ORB 0.75 nearest-neighbour
ratio test over consecutive pictures. Noise is the high-frequency proxy
in luma units. Contrast is the frame standard deviation. These are
different measurements from the HEVC tracker control.

| Clip | Frames | Sharpness | Flat % | Kept % | Contrast | Noise |
|---|---:|---:|---:|---:|---:|---:|
| Six real recordings | 2931 | 271 | 50.5 | 58.0 | 69.6 | 0.49 |
| Original simulated reference | 1161 | 617 | 21.8 | 63.5 | 23.4 | 1.48 |
| Same-path baseline | 1161 | 645 | 21.8 | 63.6 | 23.4 | 1.48 |
| **Spatial filter at d310ba9a5** | **1161** | **277** | **52.2** | **57.5** | **40.9** | **0.74** |
| Home before | 900 | 585 | 21.2 | 67.4 | 22.9 | 1.48 |
| Home after | 900 | 240 | 52.7 | 63.0 | 41.0 | 0.74 |
| Factory before | 100 | 642 | 61.3 | 90.9 | 34.3 | 1.73 |
| Factory after | 100 | 283 | 68.1 | 40.2 | 71.0 | 0.25 |
| Ranch, both | 161 | 1833 | 21.9 | 35.3 | 34.0 | 1.73 |

### Original fit and limits

A spatial filter alone brought pooled sharpness to 262 and flat area to
50.8%, but raised retention to 68.4%. Preserving more sensor variation
before filtering brought it to 53.8% at the lower signal setting. I chose
the intermediate signal level jointly with the local threshold. The fit
uses the existing signal-dependent camera response. No independent white
noise layer is added. In the 480×270 indoor feed, weak detail relative to
a 37×37 local mean is suppressed, stronger transitions are retained and
contrast is expanded around luma 112. The 3×3 mean carries 85% of the
fine scale. The effective electron count is a fit parameter. It does
not measure the actual camera. The [inventory](../../../docs/drone/ASSUMPTIONS.md)
records the settings. The outdoor ranch and phone spin keep their
original paths.

The stationary factory exposed the instability addressed above. Contrast remains lower
than the real pool. This fit cannot validate outdoor appearance, the
relative frequencies of motion or the real aircraft's tracker.

### Original tracker check

The same tracker `ea9853aa5` received HEVC pictures at recorded delivery
times with the original telemetry. The denominator here is submitted
pictures, excluding missing packets. The historical paths have perfect
helper readings. No reference poses were supplied as tracker fixes.

| Path · tracker ea9853aa5 | Old locks | Selected locks |
|---|---:|---:|
| Home | 893 / 893 | 849 / 893 |
| Stationary factory | 0 / 100 | 0 / 100 |
| Ranch | 78 / 157 | 78 / 157 |
| All submitted | 971 / 1150 | 927 / 1150 |

The three original paths have no ≥5° frame pairs. For an additional
stress test, `turn_audit.py` keeps the recorded take-off up to picture
40 and then rotates about that point. Each test starts locked, with
99 turns and 98 submissions. Telemetry reports the scripted heading.
Rates are degrees **per picture** at 10 Hz. These are camera-only tests
and the fastest exceed the pilot's ordinary commanded speed.


| ° per picture · tracker ea9853aa5 | Kept before | Kept after | Locks before | Locks after |
|---:|---:|---:|---:|---:|
| 3 | 60.4% | 56.3% | 98 / 98 | 98 / 98 |
| 6 | 52.3% | 46.9% | 98 / 98 | 98 / 98 |
| 8.5 | 47.3% | 39.9% | 97 / 98 | 71 / 98 |

At 8.5° per picture the harder camera loses an additional 26 locks.
The rotation starts with a good registration and has no translation,
unmodelled delays or handheld motion. The real team's fast desk sequences
can lose almost every lock. These controls do not reproduce that severity
and cannot stand in for real recordings. The ordinary pilot's speed limits
are unchanged. The fast sweep is a separate stress case.

### Original 30-second flights

For a separate closed-loop check I ran the real-parts arm on homes 1
and 4, guard `81e0b7f2a`, tracker `ea9853aa5`, explorer `f66b93ba7`,
realistic readings, own wall textures and zero sustained wind. On ticks
with a picture index, a usable lock together with a camera estimate
occurred on 297 → 298 of 300 ticks on home 1 and 293 → 291 of 300 on
home 4. The combined change was **590 → 589 out of 600**. None had
contact in this window. Paths and packet draws can diverge after a
picture changes. These short runs do not show a material change in
routine tracking or demonstrate safe landings.

### Reproducing the original fit

Pilot source `36e3b7504` and selected settings `467470b72` use the same
equations. The final two settings were supplied through the inventory
at runtime. The base effective signal changes from 4096 to 225 electrons
and the local soft threshold is 18 luma units. Compare with the explicit
legacy-picture switch using the [audit commands](README.md#indoor-picture-calibration).
Use the home, factory and ranch traces in order. That runner
records the inventory hash and overrides. The source traces remain local.

## Independent check with the picture setting frozen at 3219be34f

The only eligible additional public recording I found locally was JB3D
Flight to Tower. It is an outdoor aerial clip. It was excluded from section F
and from sensor tuning. The previously tuned three-path pool is indoor-heavy.
The outdoor renderer on the ranch bypasses the indoor filter. These comparisons
test the reach of the pooled fit across scenes. They cannot validate indoor
generalization or isolate sensor differences from scene texture and motion.

| 480×270 at 10 Hz | Frames | ORB | Matches | Retained % | Mean | Contrast | Noise | Sharpness | Flat % |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Six real, tuning target | 2,931 | 722 | 401 | 58.0 | 111 | 69.6 | 0.49 | 271 | 50.5 |
| Three simulated, fixed setting | 1,161 | 652 | 368 | 58.26 | 110.98 | 41.04 | 0.74 | 272.82 | 50.71 |
| Simulated ranch alone | 161 | 648 | 191 | 35.32 | 112.99 | 33.98 | 1.73 | 1,833.26 | 21.87 |
| JB3D Tower, independent | 254 | 767 | 555.5 | 72.34 | 112.85 | 46.09 | 1.98 | 793.27 | 9.44 |

The fixed pool misses Tower by 520.45 in Laplacian variance, 41.27 percentage
points in flat area and 14.09 points in retention. Tower kept 138,573 of
191,546 descriptors. Medians over frames for the other columns. No retuning.

Run `python3 tools/drone/e2e/tower_audit.py` on the existing local copy.
Use the public aerial protocol from `74e7bade8`, frames 172–932,
area-resized luma and the supplied radial calibration. Select the nearest
exposures at 10 Hz, then apply the same 1 Mbps H.264 feed and
`picture_audit.py` measurements as above. Data credit goes to Max Hermann,
Dennis Böhmer, Stefan Hinz and Martin Weinmann,
[JB3D](https://zenodo.org/records/22787920), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
