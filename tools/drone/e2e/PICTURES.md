# Indoor pilot pictures and tracker controls

## What the measurements cover

The reference is section F of `tools/drone/real/FINDINGS.md` at
`74e7bade8`. It pools 2,931 pictures from six real sequences and 1,161
simulated pictures from home (900), stationary factory (100) and ranch
(161). No Neo 2 calibration is available. This is a fit to those image
statistics. It is not an independent validation set.

I rerendered the saved seed-2 poses for both treatments with the same
`f302b3e0a` scenes, lens, optical integration, timing, link receipts and
telemetry. The baseline uses `legacy_picture=1`. The original factory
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
| **Selected simulation** | **1161** | **277** | **52.2** | **57.5** | **40.9** | **0.74** |
| Home before | 900 | 585 | 21.2 | 67.4 | 22.9 | 1.48 |
| Home after | 900 | 240 | 52.7 | 63.0 | 41.0 | 0.74 |
| Factory before | 100 | 642 | 61.3 | 90.9 | 34.3 | 1.73 |
| Factory after | 100 | 283 | 68.1 | 40.2 | 71.0 | 0.25 |
| Ranch, both | 161 | 1833 | 21.9 | 35.3 | 34.0 | 1.73 |

## Fit and limits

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

The stationary factory is a negative control. Its much lower match
retention after processing is a warning that temporal stability still
needs an actual stationary indoor recording. Contrast remains lower
than the real pool. This fit cannot validate outdoor appearance, the
relative frequencies of motion or the real aircraft's tracker.

## Tracker check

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

## Ordinary 30-second flights

For a separate closed-loop check I ran the real-parts arm on homes 1
and 4, guard `81e0b7f2a`, tracker `ea9853aa5`, explorer `f66b93ba7`,
realistic readings, own wall textures and zero sustained wind. On ticks
with a picture index, a usable lock together with a camera estimate
occurred on 297 → 298 of 300 ticks on home 1 and 293 → 291 of 300 on
home 4. The combined change was **590 → 589 out of 600**. None had
contact in this window. Paths and packet draws can diverge after a
picture changes. These short runs do not show a material change in
routine tracking or demonstrate safe landings.

## Reproduction

Pilot source `36e3b7504` and selected settings `467470b72` use the same
equations. The final two settings were supplied through the inventory
at runtime. The base effective signal changes from 4096 to 225 electrons
and the local soft threshold is 18 luma units. Compare with the explicit
legacy-picture switch using the [audit commands](README.md#indoor-picture-calibration).
Use the home, factory and ranch traces in order. The selected runner
records the inventory hash and overrides. The source traces remain local.
