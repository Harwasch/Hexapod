# Original simulated landing picture

This is the historical single-picture study at `7dfe3a449`. See the
[current flight contract and sequence study](GROUND-APPROACH.md)
and [original refusal breakdown](GROUND-CAUSES.md) before using the results.

## What reaches the guard

Create one `LandingCheck` per spin and sortie. During a vertical takeoff,
`learn` accepts only an independently ranged, locked view near launch with
the same picture, pose and depth time. A level climb provides no such view.
No approach frame becomes the baseline. `assess` uses one newly decoded
frame, a camera fix at that frame, telemetry age, the aircraft profile and
the explorer map. Send only `assessment.view` to that tick's guard and replay.
An omitted frame supplies nil. See [CONTRACT](BENCH.md#contract).

On approach the target is the launch square in spin X/Z. For a short, nearly
vertical look the target is the current body column. Both require a locked
camera estimate with the exact picture stamp. The matcher consumes neither
a pitch command nor a simulator pose. It adds the historic registration
bound to the aged three-sigma pose radius and refuses above 12 cm or a
24-pixel search radius in the reference. It projects the uncertainty prism
and checks the whole enclosing native rectangle, including the last partial
block. One plane homography, one subpixel translation and 144 distributed
anchors are used for the whole image. An ambiguous second registration,
unobserved depth or local lack of texture vetoes the comparison.

The pinned bench combines the tracker and its additive registered
`LandingView` initializer with the specified guard revision. The byte-exact
initializer is unchanged. `FlightGuard.step` still requires that the current
view covers the aircraft, plus its own checks of the shaft, motion and lock.
A full image of a pad ahead of the aircraft therefore cannot authorize a
later blind descent. There is no change to real flight authorization.

In the pinned simulator, the extended phone spin takes its steep frames at
2.05 m with a 0.10 m horizontal offset. Its −0.86 rad views point away
from the pad. A matching-angle reference on the inbound path is unusual.
The study supplies those angles explicitly to separate the cost of changing
viewpoint from the cost of the video chain. The pinned pilot does not schedule
a downward look at takeoff. If no such registered frame arrives, only the
spin is available. Check the distribution of `groundCheck` in the flight
logs before drawing conclusions about waiting time or reserve landings.

### Shape

The phone model in `Simulated/Spin.swift` multiplies optical range by
`1 + 0.012 * noise`, with noise between −1 and 1. Only this source supplies
the explicit hard bound. For each downward ray the interval extends by
`abs(ray.y) * 0.012 / (1 - 0.012)` plus its full position bound. Every 16 cm
cell needs direct support at two distinct exposure times. Only endpoints
whose horizontal uncertainty stays in the cell count. Intersect ranges under
the level-cell assumption, rejecting conflicts and a raw span over 10 cm.
Test adjacent cell slopes and full relief with the worst interval error.
Missing support stays missing. The simulation assumes a locally level surface
inside each cell. It cannot detect relief that lies between rays. A caller
without a hard range bound uses three-sigma depth and the capture bound on
each reference ray. A blocked shaft vetoes both paths. An unknown shaft
requires a complete independent free-space sweep to the support error band.

## Field of view

`Observations.swift` decodes pitch in tenths of a degree and ages it out after
0.5 s. This does not establish calibrated extrinsics. The real profile has
uncalibrated intrinsics and a −30° lower stop. Even its placeholder lens misses
the plumb point at all four heights. There is no hardware proof.

The simulated camera is centred with normalized focal lengths 0.55 and
0.977778. Each entry below gives the nearest visible forward distance in
metres. A negative value reaches behind the plumb point. These are ideal
level views before pixel borders, yaw and error expansion.

| Camera height | −45° | −50° | −55° | −84.8° |
| ---: | ---: | ---: | ---: | ---: |
| 2.0 m | 0.647 | 0.458 | 0.279 | −0.803 |
| 1.0 m | 0.323 | 0.229 | 0.139 | −0.402 |
| 0.5 m | 0.162 | 0.115 | 0.070 | −0.201 |
| 0.3 m | 0.097 | 0.069 | 0.042 | −0.120 |

At −50° and 1.2 m, a 1.30 m square aligned with the aircraft fits when
its centre is 0.925–2.189 m ahead before margins. The centre directly below
is never visible on a −45° to −55° approach. Use the actual clipped polygon
in `assessment.coverage`. Only a full comparison has a clear time. The
polygon's timestamp records geometric visibility alone.

### Blind descent

The supplied ideal minimum heights imply these **unobserved** intervals at
the pinned simulator's nominal 0.42 m/s down to body-centre height 0.06 m.

| Position case | Last possible height | Time to contact |
| --- | ---: | ---: |
| Ideal | 1.03 m | 2.31 s |
| Good | 1.15 m | 2.60 s |
| Typical | 1.25 m | 2.83 s |
| Poor | 1.52 m | 3.48 s |

These examples assume constant speed. `LandingVisibility.minimumHeight` uses
the current rotation, lens border, offset and expanded square. For example,
at 0.10 s age, 0.01 m position sigma, 0.05 m/s speed sigma and 0.45 m/s
wind, the pinned guard radius is already 0.647 m before map errors. At
−84.8° this needs at least 1.61 m even before extra margins. Yaw can
increase it. The gap from the last comparable frame through projected
touchdown is `now - view.time + (height - 0.06) / descentSpeed` at constant
positive speed. No earlier view means unknown. A stall or slower descent
lengthens the gap. Never use this estimate to refresh evidence or to force
a landing.

## Simulated codec study

The test uses 480 × 270 RGB floor projections, F’s `VirtualCamera` and
`COptics`, then the same `codec.py` HEVC IDR encode and decode as batch
flights. Each reference is independently encoded.
The study measures native decoded luma and resampling between camera grids.
It has no measured phone video or separate hardware scaler. Range is sampled on a
96 × 54 grid and quantized to millimetres. The study isolates the appearance
veto by supplying a known support square with 3 cm error and half-width
0.30 m plus the tracked position bound. This is smaller than the full windy
aircraft envelope. Whole flights use the live map, tracked camera and guard
radius instead. The figures below cannot predict how often a flight will
land. A plane renderer, simplified object silhouettes and a translucent glass
disc with a brighter rim do not model real reflections or animal motion.

The first tuning pass measured 5.67 grey levels median RMS on clean
same-position downward pairs that registered. The corresponding median
for oblique pictures registered to a downward view was 11.45. Over the
latter group the 95th percentile peak error reached 94 codes. At 2 m a
2 mm cable on grass gave 6.57 RMS and a peak of 27, inside that noise.
The initial conservative version rejected all clean approaches and all but
two of 432 clean tuning controls. Simply increasing the global tolerance
would admit changes. The revised version uses these simulated rejection
tests, with all differences in 8-bit luma codes.

- Require at least 32 pixels in each direction, luma 24–231 and texture
  across every 10 × 10 block of both images. Refuse below 0.15 projected
  pixels per 2 mm at the centre. This sampling screen alone gives no
  detection guarantee.
- Reject RMS over 8 globally or 12 in any 10 × 10 block. Reject a mean
  signed shift above 3.2 in magnitude in any sliding 11 × 11 area.
- On the tuning images at 1 m, clean oblique wood reached peaks of 43
  and 5 × 5 shifts over 8. A glass change could pass both. Only within
  1.5 m including vertical uncertainty and at focal lengths of at least
  240 pixels, allow peak 44 and 5 × 5 shift 9, subject to the larger-area
  veto and a search for coherent narrow lines. Elsewhere retain peak 36
  and shift 5. Refuse a line of six samples spanning ten pixels when at
  least five have the same sign and magnitude at least 8 and the signed
  sum has magnitude at least 90.
- Do not fit away a local shadow, glare or illumination change. Plain
  floors have no independent registration. They are uncheckable.

The final cohorts each include six floors, heights 2, 1.2, 1, 0.5 and
0.3 m and twelve camera configurations. Nine use a downward reference,
including a scale change of 1.2%, a 3 mm translation and position errors
up to the 12 cm search limit including drift. Three use a separate
matching-angle reference at −45°, −50° or −55°. Those three require a
comparable prior view and do not imply the default spin contains one.
Each scene has eight changes, two clean repeats and seven lighting or
blur controls. Threshold selection used the pilot and tuning scenes.
The revised unseen seeds start at 9000, disjoint from both the first
evaluation and the tuning scenes.

To reproduce in F’s batch environment from this branch, set `OUT` to a
fresh directory. Use the project compile wrapper on the shared machine.
The cloud flight command in `fly.md` does not require the study flag.

```sh
SORTIE_GROUND_STUDY=1 python3 tools/drone/e2e/batch.py "$OUT" homes:1 --seconds 2 --jobs 1 --guard 6b2b33805 --tracker HEAD --explorer 2db0eaff8 --simulator 70fe4e803
for split in tune unseen; do
  taskset -c 0 "$OUT/pilot" ground "$split" "$(command -v python3)" "$PWD/tools/drone/e2e/codec.py" > "$OUT/$split.csv"
done
python3 tools/drone/e2e/ground_report.py "$OUT"
```

The two-second smoke flight intentionally truncates and batch scoring may
exit nonzero. Verify the pilot and outcome before proceeding. Report the full
counts including unobservable cases. Separately compare hazards only where
both clean controls passed on the same reference. A refusal on a clipped or
unmatchable scene provides no evidence of object detection.

## Results

Tracker `7dfe3a449` ran on Linux in release mode. The unseen set had
**0 false clears in 2,880 changes** and **3,175 refusals in 3,240 empty
frames (98.0%)**. Removing adverse controls leaves **655 refusals in 720
clean frames (91.0%)**. This availability is too low to assume the guard
will avoid waiting until reserve. In particular, the flight spin and
approach differ in angle and range.

| Clean configuration | Tuning passes | Unseen passes |
| --- | ---: | ---: |
| Downward comparison with downward reference | 15/180 | 14/180 |
| Approach with downward reference | 1/360 | 3/360 |
| Approach with similar reference | 46/180 | 48/180 |
| Zero injected offset | 62/300 | 63/300 |
| Nonzero offset through 11.4 cm | 0/420 | 2/420 |
| At 11.4 cm plus 0.6 cm reference bound | 0/60 | 0/60 |

The offset rows overlap the angle rows. Both nonzero passes were at 3 cm.
The offsets vary with the camera configuration, so these counts do not
isolate the effect of position error. Neither plain floor nor tiles produced
a usable comparison. Every dim, blurred, glare, lamp, sun and shadow control
was refused, including the simulated drone shadow. These count as false
refusals for availability despite the intended conservative response.

**Smallest tested change** was a 2 mm dark, 40 cm long curved cable.
It was refused in 29/29 unseen scenes where both clean repeats passed and
the comparison produced residuals on the cable image. The same 29 scenes
refused all seven other changes. Of the 29, 24 used comparable approach
references, five used two downward views, and none used a downward reference
on approach. There were 28 at 1 or 1.2 m and one at 2 m, across wood,
carpet, grass and soil. This gives no reliable minimum size across floors,
poses and lighting. Shared backgrounds and variants also mean the 2,880
changes are not independent field trials.

**Timing** covers one `LandingCheck.inspect` call with a supplied measured
square, including registration and construction of any view. It excludes
map queries, shape construction, decoding and rendering. Among the 65
positive unseen frames the median was 1.093 ms of thread CPU and 1.091 ms
elapsed. Across both splits the highest thread CPU was 2.455 ms. Two of
12,240 calls exceeded **5 ms elapsed**, at 9.171 and 15.901 ms, consuming
0.691 and 0.048 ms of CPU respectively. A strict 5 ms elapsed bound for
the entire check remains unproved.

In the following tables the first two rates score the actual optional
`LandingView`. The final two score just the native matcher, before the
DroneKit initializer. The rows labelled `down` and `approach` group by
reference direction. Pitch −85° is the rounded −1.48 rad stop. The clean
residuals are in 8-bit luma codes. `worst` is maximum block RMS, `bias` and
`broad` are maximum absolute mean shifts over 5 × 5 and 11 × 11 windows.

## Tune

| Group | False clear | False refusal | Matcher misses | Matcher refusals |
| --- | ---: | ---: | ---: | ---: |
| All | 0/2880 | 3178/3240 | 0/2880 | 3178/3240 |
| animal | 0/360 | — | 0/360 | — |
| blur | — | 360/360 | — | 360/360 |
| clean | — | 658/720 | — | 658/720 |
| dim | — | 360/360 | — | 360/360 |
| glare | — | 360/360 | — | 360/360 |
| glass | 0/360 | — | 0/360 | — |
| hand | 0/360 | — | 0/360 | — |
| lamp | — | 360/360 | — | 360/360 |
| paper | 0/360 | — | 0/360 | — |
| rotors | — | 360/360 | — | 360/360 |
| rug | 0/360 | — | 0/360 | — |
| shade | — | 360/360 | — | 360/360 |
| sun | — | 360/360 | — | 360/360 |
| toy50 | 0/360 | — | 0/360 | — |
| wire2 | 0/360 | — | 0/360 | — |
| wire5 | 0/360 | — | 0/360 | — |
| carpet | 0/480 | 525/540 | 0/480 | 525/540 |
| grass | 0/480 | 525/540 | 0/480 | 525/540 |
| plain | 0/480 | 540/540 | 0/480 | 540/540 |
| soil | 0/480 | 525/540 | 0/480 | 525/540 |
| tiles | 0/480 | 540/540 | 0/480 | 540/540 |
| wood | 0/480 | 523/540 | 0/480 | 523/540 |
| 0.3 m | 0/576 | 648/648 | 0/576 | 648/648 |
| 0.5 m | 0/576 | 648/648 | 0/576 | 648/648 |
| 1.0 m | 0/576 | 618/648 | 0/576 | 618/648 |
| 1.2 m | 0/576 | 618/648 | 0/576 | 618/648 |
| 2.0 m | 0/576 | 646/648 | 0/576 | 646/648 |
| -45° | 0/720 | 793/810 | 0/720 | 793/810 |
| -50° | 0/720 | 795/810 | 0/720 | 795/810 |
| -55° | 0/720 | 795/810 | 0/720 | 795/810 |
| -85° | 0/720 | 795/810 | 0/720 | 795/810 |
| approach | 0/720 | 764/810 | 0/720 | 764/810 |
| down | 0/2160 | 2414/2430 | 0/2160 | 2414/2430 |

Registered clean frames, including those subsequently refused

| Measure | Median | 95th percentile | Maximum |
| --- | ---: | ---: | ---: |
| rms | 7.43 | 14.57 | 18.17 |
| worst | 11.52 | 26.32 | 36.90 |
| peak | 40.00 | 89.00 | 95.00 |
| bias | 9.28 | 23.12 | 39.52 |
| broad | 4.11 | 11.77 | 19.10 |

Both clean controls passed for 29 reference scenes.

| Paired change | False clear |
| --- | ---: |
| hand | 0/29 |
| animal | 0/29 |
| toy50 | 0/29 |
| wire5 | 0/29 |
| wire2 | 0/29 |
| glass | 0/29 |
| paper | 0/29 |
| rug | 0/29 |

Thread CPU in µs, median 18, p95 659, p99 996, max 2455. 0 reached 5 ms.

Single-core comparison in µs, median 15, p95 667, p99 1013, max 3428. 0 reached 5 ms.

## Unseen

| Group | False clear | False refusal | Matcher misses | Matcher refusals |
| --- | ---: | ---: | ---: | ---: |
| All | 0/2880 | 3175/3240 | 0/2880 | 3175/3240 |
| animal | 0/360 | — | 0/360 | — |
| blur | — | 360/360 | — | 360/360 |
| clean | — | 655/720 | — | 655/720 |
| dim | — | 360/360 | — | 360/360 |
| glare | — | 360/360 | — | 360/360 |
| glass | 0/360 | — | 0/360 | — |
| hand | 0/360 | — | 0/360 | — |
| lamp | — | 360/360 | — | 360/360 |
| paper | 0/360 | — | 0/360 | — |
| rotors | — | 360/360 | — | 360/360 |
| rug | 0/360 | — | 0/360 | — |
| shade | — | 360/360 | — | 360/360 |
| sun | — | 360/360 | — | 360/360 |
| toy50 | 0/360 | — | 0/360 | — |
| wire2 | 0/360 | — | 0/360 | — |
| wire5 | 0/360 | — | 0/360 | — |
| carpet | 0/480 | 524/540 | 0/480 | 524/540 |
| grass | 0/480 | 526/540 | 0/480 | 526/540 |
| plain | 0/480 | 540/540 | 0/480 | 540/540 |
| soil | 0/480 | 524/540 | 0/480 | 524/540 |
| tiles | 0/480 | 540/540 | 0/480 | 540/540 |
| wood | 0/480 | 521/540 | 0/480 | 521/540 |
| 0.3 m | 0/576 | 648/648 | 0/576 | 648/648 |
| 0.5 m | 0/576 | 648/648 | 0/576 | 648/648 |
| 1.0 m | 0/576 | 619/648 | 0/576 | 619/648 |
| 1.2 m | 0/576 | 615/648 | 0/576 | 615/648 |
| 2.0 m | 0/576 | 645/648 | 0/576 | 645/648 |
| -45° | 0/720 | 793/810 | 0/720 | 793/810 |
| -50° | 0/720 | 793/810 | 0/720 | 793/810 |
| -55° | 0/720 | 793/810 | 0/720 | 793/810 |
| -85° | 0/720 | 796/810 | 0/720 | 796/810 |
| approach | 0/720 | 762/810 | 0/720 | 762/810 |
| down | 0/2160 | 2413/2430 | 0/2160 | 2413/2430 |

Registered clean frames, including those subsequently refused

| Measure | Median | 95th percentile | Maximum |
| --- | ---: | ---: | ---: |
| rms | 7.59 | 14.54 | 19.92 |
| worst | 11.28 | 29.26 | 36.08 |
| peak | 39.00 | 91.00 | 96.00 |
| bias | 9.20 | 22.72 | 40.36 |
| broad | 3.98 | 10.60 | 19.60 |

Both clean controls passed for 29 reference scenes.

| Paired change | False clear |
| --- | ---: |
| hand | 0/29 |
| animal | 0/29 |
| toy50 | 0/29 |
| wire5 | 0/29 |
| wire2 | 0/29 |
| glass | 0/29 |
| paper | 0/29 |
| rug | 0/29 |

Thread CPU in µs, median 18, p95 744, p99 1030, max 2200. 0 reached 5 ms.

Single-core comparison in µs, median 15, p95 744, p99 1029, max 15901. 2 reached 5 ms.
