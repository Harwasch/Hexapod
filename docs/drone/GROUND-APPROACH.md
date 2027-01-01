# Simulated approach picture check

## Original refusal audit

See [the clean-frame table](GROUND-CAUSES.md) for the replay of the
original 720 clean pictures and 360 own-shadow controls. The old image
study used a smaller test area than the guard. It cannot serve as a
held-out test for changes made after looking at that table.

## Flight contract

Run one `LandingCheck` per spin and sortie. Call `learn` only with the
paired, registered depth and exposure on the initial climb. Call
`observe` near landing on each delivered picture. Pass its optional
`view` to this tick of both the guard and its replay. Otherwise pass nil.
A direct `assess` or `compare` result is a single-frame diagnostic.
The pinned guard d9b72dbfb must be created with `padPicture: .required`.
Its default permits a map-only comparison. The staged pilot checks
`mapOnly == false` on every tick.

1. Project the uncertainty-expanded ground square through the measured
   exposure pose. Preserve the original clipping and 2 mm sampling vetoes.
   Ground outside the picture is unknown. For an oblique look the target
   is the pad ahead. The body column remains invisible.
2. Use the plane projection to sample four strips beyond the square.
   Discard samples inside the projected limits of either support height.
   Require at least 64 usable anchors with at least 12 on each of three
   sides. Reject ambiguous global alignment. Estimate differential scale
   and shear from local corrections of at most half a pixel per axis per
   strip. Check the pose window on the resulting warp at every pixel.
3. Measure the median brightness error in each exterior strip. Interpolate
   a correction at each location across the pad only if strip medians
   agree within four codes and the average shift has magnitude 3–10.
   A six-code change confined to the pad must remain visible. A broad
   shadow or glare can still veto the result.
4. Apply the [original residual and line tests](GROUND.md#simulated-codec-study)
   to the registered pixels. The former per-block texture gate now permits
   a low-detail block only with decoded colour, block RMS at most 9,
   peak error at most 28, change in adjacent edge magnitude at most 24
   and red-minus-green and blue-minus-green changes at most 18 codes.
   Each axis also needs comparable total gradient strength. Reject overall
   luma standard deviation below eight in the surrounding samples.
   An additional test compares 16 by 16 patches against a one to four
   pixel reference displacement in each cardinal direction. Reject if
   the original subsampled RMS is at least three codes and the displaced
   squared error is less than a third of the original. The two-pixel
   repeat test exposed this failure with a pattern whose horizontal
   neighbours two pixels apart usually differed by only one or two
   codes. Never use a displaced patch to accept a picture.
   The thresholds are simulated assumptions. A uniform pad needs landmarks
   outside it. Equal-colour paper, a transparent surface, weak edges and
   subpixel wires can be indistinguishable after HEVC. A pass only limits
   visible change.
5. Keep up to six climb and six inbound references. Group poses within
   18 cm of height and about 5° of rotation. Require the same measured
   time and camera for depth and colour. An inbound picture is eligible
   only after two observations and comparison to the original spin or
   climb, plus direct depth over the measured area. It cannot teach another
   inbound reference or certify a larger area. A reference is chosen by
   geometry before computing residuals. The pilot cannot assume the
   gimbal will see the pad during the climb or that the tracker will
   produce independent depth while stationary.

### Age of proof

The present full comparison supplies one sighting of every cell of an
8 by 8 grid. Each closed cell also needs a second sighting covering its
entire extent at a compatible height within one second of the decision.
Different earlier pictures may contribute different cells. A changed,
blocked, ambiguous or failed comparison vetoes the full window. Repeated
pixel buffers cannot count twice. No partial, stale or missing current
picture can supply a view to this guard.

`view.time` remains the current picture stamp. `twiceSeen` is the number
of corroborated cells and `proofSince` the oldest required corroborating
exposure. For example, at a decision 0.08 s after the latest of two
pictures separated by 0.10 s, the evidence spans 0.18 s. Record both
ages. A prior view's age continues increasing through a blind descent.
Only the guard owns the separate carried confirmation policy.

## One cloud command

From this branch in the batch environment, with a new output directory, run

```sh
python3 tools/drone/e2e/ground_cloud.py "$OUT/ground-study-$(git rev-parse --short HEAD)" --jobs 4
```

This builds F's comparison pilot, requests the required guard mode, runs
a 60 s home 1 flight and saves the logged camera residuals. Only the offline
study reads those residuals. It replays contiguous windows of measured
translation and rotation errors, reported uncertainty, age and missing
locks on synthetic approaches. The tracker ran on home 1. These are
transferred errors and cannot reproduce changes in lock rate on different
surfaces or pitches. The test provides an independently measured flat
support and an open shaft to isolate appearance. It does not establish
map availability in real flights.

The 12,240 new sequences have disjoint seeds from the local sample and
original study. Each looks for a proof within 30 frames at 10 Hz. Six
floors each have approach configurations at −45°, −50° and −55°
from 1.2, 1.5, 1.75 and 2 m, plus a steep look from 2 m. The long
approach cases alternate between 2 and 1.75 m in blocks of four. Scenes alternate between
a downward reference and an independently captured similar reference.
The latter tests the benefit of an available prior view. It does not
mean the ordinary flight learned one. The simulated plain floor has a
uniform centre out to 63 cm and textured surroundings. The 46 by 44 cm
patterned rug shifts by 6.7 cm, including over plain floors.

- The core 6,000 changes are split equally among hand, animal, 5 cm toy,
  5 mm cable and moved rug. Report 2 mm wire, translucent glass,
  low-contrast paper and same-colour paper separately, 720 trials each.
- There are 1,680 clean runs and 1,680 adverse lighting and blur controls.
  Score by floor and reference against 90% for wood, carpet and tiles
  and 70% for plain. A changed run counts as a false clear if any frame
  produces a proof. A paired clean replay uses identical background,
  trajectory and sensor seeds. Report those passing empty replays
  separately to expose refusals due to missing visibility or lock.
- `sequences.csv` records first proof time, age of the oldest contributing
  frame, dominant refusal, peak CPU and wall time per call, and corresponding
  empty trial time. The reduced-error comparison uses one quarter of the
  pose perturbation on identical clean pictures, with the same lost locks.
  It never supplies evidence to the scored trial.

The study exits unsuccessfully on incomplete seeds, a false clear in any
change class or a missed floor target. It also scores a separate 80 cm
square to diagnose appearance when the required aircraft envelope does
not fit. No result on the smaller square supplies flight evidence.

## Local checks

The requested 60 s home 1 pilot at `829b2b1cb` used guard `d9b72dbfb`,
explorer `2db0eaff8` and simulator `70fe4e803`. All 1,202 ticks recorded
`mapOnly=false` and no carried confirmation. The simulator launched at
1.50 s, made 24 unavailable ground checks, and truncated at 60.30 s with
92% battery. It did not land. No reserve-hold improvement has been shown.

Of 566 observations on the flight trace, 556 had camera fixes. Median
translation error was 1.74 cm and the 95th percentile was 2.18 cm.
The reported median radial bound before aging was 7.67 cm. Adding
age-dependent drift and 1.2 cm reference error gave a 12.79 cm median
and 17.61 cm 95th percentile. Only 214 of 556 fit the 12 cm window.
The median reported velocity sigma was 0.157 m/s. Halving only the
delivery age in that arithmetic would fit 307 of 556. Even zero delay
would fit only 389. These are necessary registration conditions and
supply no clearance by themselves.

The initial sequence fixture used two pictures at the aircraft pitch stop.
All 36 clean sequences in its 108-scene local sample had uncertain depth
as the most frequent failure. The revised fixture takes eight vertical
phone pictures from a 10 cm circle at 2.05 m with fixed yaw, independent
range noise and missing samples. It uses a similar view as an additional
reference only in that arm. The detector and guard thresholds were held
fixed. No second flight was run.

In the revised 53-scene sample at `1216987b0`, 0/24 clean approaches
passed at 1.5 m. All floors missed their targets. Twelve sequences were
mostly clipped at −45° and twelve mostly unmatched at −50° or −55°.
The smaller square also had 0/24 proofs. There were 0/11 core false
clears and 0/6 each for the 2 mm cable, glass and same-colour paper.
No claim of detection follows from those zeros. Adjacent seeds selected
overlapping late windows where all 720 clean frames exceeded the
registration limit. Reducing pose error fourfold alone still gave 0/24.
Subsequent seeds use a stride of 43 to spread each group across the trace.

At the observed median required half-width of about 0.75 m, a level
1.5 m approach at −45° needs the pad centre more than 1.23 m ahead
before any pixel or height margins. At −50° this falls to 1.09 m.
At the steep pitch stop the same square needs about 1.86 m even before
additional uncertainty. Neither light nor slower translation can recover
clipped pixels. The stationary sample already had zero requested speed.
A suitable trial would hold a measured −50° to −55° angle with a
comparable ranged reference, good diffuse light and reduced uncertainty
in both position and velocity. The cloud study separates height, speed
and lighting effects. No particular combination has established the targets.

### Check across the trace

A further 24 disjoint scenes used the same pilot and error file, seeds
450000 + 43 times the scene index, 1.5 m, zero translation and similar
references. Each floor had a clean case at −50° and −55°, a hand at −50°
and a 5 mm cable at −55°. All 12 clean trials failed. Nine had at least
two frames within the position window. All 12 were predominantly
unmatched. Neither reducing the pose perturbation fourfold nor restricting
the comparison to 80 cm yielded a proof. The 12 changed trials yielded
no views. Across both corrected samples the peak observed CPU per call
was 1.197 ms. One wall-time measurement reached 7.078 ms. Most calls
exited early, so these measurements cannot establish worst-case latency
for successful matches.

| Local corrected samples | Clean proofs | Target |
| --- | ---: | ---: |
| Wood | 0/6 | 90% |
| Carpet | 0/6 | 90% |
| Tiles | 0/6 | 90% |
| Plain | 0/6 | 70% |
| Grass | 0/6 | — |
| Soil | 0/6 | — |

There were zero accepted changes in 23 core trials, six 2 mm cables,
six glass and six same-colour paper cases across these samples. With
no clean proofs there is no empirical object-size guarantee. On plain
floor the rendered same-colour paper and its background are both
120 in each colour channel, with zero relief. They are indistinguishable
in every corresponding pixel. Any otherwise successful comparison
would also accept that paper under the same noise and exposure. The
glass simulation adds only four codes in the interior and 23 on the
outer 3.1 mm rim. Real specular reflections remain unmeasured.

### A limit imposed by projecting a rectangle

For an aligned camera with depression `a`, height `h`, forward pad range
`d`, half-width `w` and vertical uncertainty `e`, the near corner sets
the maximum horizontal image coordinate. At the far row, that same
coordinate can reach this far sideways on the nominal plane, in metres.

```text
nearDepth = (d - w) cos(a) + (h - e) sin(a)
farDepth = (d + w) h cos(a) / (h - e) + h sin(a)
reach = w farDepth / nearDepth
```

With `d = 0.94 h`, `w = 0.747` and example `e = 0.15`, the −50° image
rectangle reaches 1.38 m at 1.5 m height, beyond even the 1.28 m map
half-width. The square itself may still be in view. At 2 m the centre
projection of a 2 mm line is 0.140 pixels, below the 0.15 sampling gate.
In 1 cm increments, the two conditions can both hold at 1.81–1.86 m
for −45°, 1.69–1.87 m for −50° and 1.56–1.88 m for −55°. These are
necessary conditions for the example geometry. Actual measured support
can be smaller, and yaw and the exterior search can require more space.
The cloud run includes 1.75 m to check this prediction. Never lift a
veto or extrapolate unsupported ground to meet the availability targets.
