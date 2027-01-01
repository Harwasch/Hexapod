# Simulated approach picture check

## Decision for the first version

**Ask the operator “Clear to land?” on all six floors.** The stop rule
was below 30% and the best observed clean pass rate was 0%. Keep the
automatic picture output absent when evidence is insufficient. The pinned
guard still requires a picture. An operator confirmation would need its
own guard input and UI. This experiment supplies neither a bypass nor an
automatic landing authorization.

The unseen local sample at `ba3758406` gave **0/50 clean proofs and 0/50
core false clears** on the five target floors. Plain floor added 0/10
and 0/10. At every height each target floor scored 0/2 clean and 0/2
changed. Each of hand, animal, 5 cm toy, 5 mm cable and moved rug scored
0/10 accepted changes on the five floors, plus 0/2 on plain. There were
**zero passing empty counterparts**. This establishes no detection rate,
minimum object size or safety margin. The local sample did not retest
2 mm wire or glass. The full 12,240-trial study remains cloud-only.

### Where the square fits

Each row contains 300 clean exposures on wood, carpet, soil, grass and
tiles. The first five counts after height are independent geometry
diagnostics on the reported camera with the maximum allowed match error.
The map column measures the spin square. It does not require every ray
to lie in the climb picture. The unique column counts successful exterior
registrations on the actual check, including some with a clipped square.

| Camera height | Fresh fixes | Full square | Sampling | Map | All three | Unique | Clean approaches |
| ------------: | ----------: | ----------: | -------: | --: | --------: | -----: | ---------------: |
|        1.40 m |         297 |           0 |      297 | 297 |         0 |     66 |             0/10 |
|        1.60 m |         293 |         125 |      293 | 293 |       125 |     61 |             0/10 |
|        1.75 m |         297 |         245 |      297 | 297 |       245 |     71 |             0/10 |
|        1.90 m |         297 |         256 |      297 | 297 |       256 |     67 |             0/10 |
|        2.10 m |         294 |         258 |      145 | 294 |       132 |     65 |             0/10 |

**1.90 m had the best geometric overlap**, 256/300 (85.3%). At that
height −50° had 146/150 and −55° had 110/150. Of the 67 unique
registrations, 58 failed the warp or reference visibility check and
nine failed residuals. At 1.40 m the square always clipped. At 2.10 m
the centre sampling gate excluded all 149 fresh −50° pictures. The
measured required half-width across the five heights was 0.829–1.115 m
before refusing oversized envelopes. The climb picture's short side
reaches only about 0.88 m at 2.20 m, before angle and error margins.

### Why no approach passed

The 60 empty runs and 60 paired changes each ran for 3 s at 10 Hz with
neutral sticks. Each pair shared the seed, climb picture, depth map,
noise sequence, viewpoint and transferred tracker errors. The moved-rug
counterpart kept its rug stationary. Sample seeds start at 1,300,000.
All 60 pairs used the stopped climb. The same home 1 trace as the
previous round supplied the approach errors. Only 3/566 observations
met the 5 cm reference capture bound. The simulation deliberately
sampled those three perturbations for the hover. This measures performance
conditional on getting that fix. It cannot predict how often the pilot
will acquire a reference. No new whole flight was run locally.

Each row below accounts for every clean exposure on a floor. Exterior
failures include ambiguous minima, weak texture and lighting. A unique
fit proceeds to the last four veto columns. All exposures failed before
a single usable view, so changing the two-picture rule cannot help.

| Floor  | Unavailable | Exterior failed | Unique | Clipped | Warp or depth | Sampling or size | Appearance |
| ------ | ----------: | --------------: | -----: | ------: | ------------: | ---------------: | ---------: |
| Wood   |          38 |             254 |      8 |       2 |             4 |                0 |          2 |
| Carpet |          29 |             161 |    110 |      27 |            62 |               14 |          7 |
| Soil   |          37 |              59 |    204 |      73 |           100 |               15 |         16 |
| Grass  |          44 |             249 |      7 |       3 |             2 |                2 |          0 |
| Tiles  |          44 |             255 |      1 |       0 |             1 |                0 |          0 |
| Plain  |          62 |             238 |      0 |       0 |             0 |                0 |          0 |

Of 1,500 target-floor pictures, 946 lacked a clearly separated minimum,
31 lacked exterior texture, one failed exterior lighting and 192 were
unavailable. The full-window search registered 330. Of those, 105 clipped,
168 failed a projected ray or reference boundary, one lacked depth,
31 failed sampling or size and the remaining 25 failed appearance
(22 residual, three local detail). All 238 attempted registrations on
uniform floor failed texture. Repeated tiles and indistinguishable rugs
also require a person. No score threshold was relaxed after this sample.

The isolated tests recovered a 13.5 cm correction and rejected a
one-tile shift, twin patterned runners, a moved rug, a visually different
whole-pad replacement, an incompatible height or heading, and inconsistent
corrections across exposures. A visually identical replacement including
the surroundings could still fool the camera.

Over 3,600 calls the thread CPU mean was 1.33 ms (1.31 ms clean).
The worst call used **34.14 ms CPU**, and peak elapsed time was 57.13 ms.
At least one call exceeded 5 ms in 43/120 sequences. The per-picture
budget failed. Raw rows and gate counts are in the local
`out/ground/round/ba3758406/sample.csv` and `sample.md`.

## Original refusal audit

See [the clean-frame table](GROUND-CAUSES.md) for the replay of the
original 720 clean pictures and 360 own-shadow controls. The old image
study used a smaller test area than the guard. It cannot serve as a
held-out test for changes made after looking at that table.

## Flight contract

One `LandingCheck` belongs to one spin and one sortie. Supply the picture,
calibrated camera pose **at exposure**, error and paired telemetry. Call
`observe` for every delivered picture while checking the pad. Pass only
its optional `view` to this tick of the guard and its replay. Use nil when
absent. The direct `assess` and `compare` paths are single-picture
diagnostics. The pinned guard `d9b72dbfb` takes `padPicture: .required`.
Check `mapOnly == false` on every tick.

### Takeoff request for the explorer and guard

While still over the launch point, settle at **2.20 m camera height** above
the measured pad, gimbal at its **−1.48 rad (−84.8°)** stop. Allow about
one second to slew from level. Hold neutral for **0.5 s after settling**
(five chances at 10 Hz). Complete within eight seconds of launch. The
short hold is a proposed acquisition procedure. It has no measured
success rate. The pilot consumes eligible frames but leaves motion and
gimbal commands to the guard and explorer.

- Call `learnClimb` on paired frames even when stereo has no new depth.
  It freezes the first qualifying stopped picture. Require a locked
  camera with capture bound ≤5 cm, speed ≤0.10 m/s, horizontal offset
  plus bound ≤15 cm, downward optical axis, camera height 2.00–2.25 m,
  and independent spin support. No learning after the first approach
  observation. The stopped picture supplies appearance only. Depth
  still comes from the spin, with two direct bounded exposures per cell.
- Prefer this picture before any moving climb, inbound or spin picture.
  Existing `learn` takes synchronous registered depth on the initial
  takeoff. An inbound picture can only enter the bank after independent
  depth and corroborated comparisons against an original reference.
  Select before measuring residuals. Never shop for a different
  reference after seeing a change.
- At the stop, the shortest reach is about 0.402 times camera height,
  about 0.88 m at 2.20 m. Near the floor, use `coverage.polygon` and
  elapsed time since the last real proof. At −50° or −55° the target is
  ahead. The ground under the aircraft remains invisible. A match ahead
  cannot authorize descent over the current position.

### Registration and vetoes

1. Keep the guard's physical body, wind and braking envelope, including
   navigation uncertainty. Demand independent support over that square
   and a clear shaft. The picture correction never tightens the navigation
   fix or changes the pose sent to the guard.
2. Search both horizontal axes to the **aged position bound plus
   reference bound plus 2.5 cm**, rounded out to whole reference-pixel
   steps on the plane. The old 12 cm cutoff is gone. Reject a box above
   40 cm radius or 96 steps per side of centre in its entirety. Use only
   exterior anchors that remain in the reference for the whole box.
   Require at least ten samples per quadrant and eight luma codes of
   standard deviation in both disjoint pairs of opposite quadrants.
3. Outside two steps of the winner every grid competitor must cost more
   than 1.5 times the winning mean squared residual plus nine, and more
   than 1.10 times each independent pair's cost plus four. Fit translation,
   common scale (within 2.5%) and heading (within 0.026 rad) with no
   independent pad motion. Reject if the two fits disagree by more than
   1.5 steps at any corner. Use two steps plus their worst disagreement,
   capped by refusal at 4 cm, as the match uncertainty. These are
   simulation assumptions. Discrete uniqueness does not prove continuous
   uniqueness or distinguish a perfect replica of the entire scene.
4. Reproject the full support prism with the fitted camera and reference
   plus match uncertainty. Cover each native scanline between its
   extreme intersections with the prism. This avoids requiring support
   for unrelated ground in the corners of a bounding rectangle. Refuse
   clipping, holes in observed depth or a 2 mm centre line projecting
   below 0.15 pixels on the foreshortened axis.
5. Use exterior median light differences only when they agree within
   four codes and their mean magnitude is 3–10. Interpolate across the
   square. Preserve the [simulated residual and line tests](GROUND.md#simulated-codec-study).
   Low-detail blocks need decoded colour and matching edges. Veto
   displaced interior patches, glare, poor light or poor quality.
   Uniform surroundings, repeating patterns or equal alternatives
   provide no unique location. An identical replacement, clear glass,
   matching paper and a subpixel wire can leave no visible evidence.

### Age of proof

A current full match needs a second sighting of every closed cell in
an 8 by 8 grid within one second of the decision. Require distinct pixel
buffers, the same frozen reference, camera corrections within the sum
of their match errors, relative heading within 1° and scale within
0.01. A changed, blocked, ambiguous or failed comparison vetoes the
window. An inconsistent correction restarts corroboration.
`view.time` is the live stamp. `proofSince` is the oldest required
sighting. Two pictures 0.10 s apart with 0.08 s delivery delay rely on
evidence up to 0.18 s old. Never refresh a proof on a partial view.
Only the guard owns any separate carried confirmation.

## Cloud commands

Run in the cloud batch environment at this branch's HEAD with a fresh
output root. The first command flies eight homes. The second runs the
image study.

```sh
python3 tools/drone/e2e/batch.py "$OUT/ground-$(git rev-parse --short HEAD)" homes:1-8 --guard d9b72dbfb --tracker HEAD --explorer 2db0eaff8 --simulator 70fe4e803 --jobs 4
python3 tools/drone/e2e/ground_cloud.py "$OUT/ground-study-$(git rev-parse --short HEAD)" --jobs 4
```

The study builds the same pinned pilot, flies home 1 for 60 s and
transfers contiguous windows of measured translation and rotation
errors, uncertainty, age and outages to simulated approaches. It uses
a measured tight-fix perturbation at the reference hover, conditional
on obtaining such a fix. No tight fix causes spin fallback and fails
the climb study gate. Only the offline scorer reads residuals. These
are transferred errors from one home. They cannot establish actual
lock availability at a different pitch or on another surface.

At each of five heights and two pitches the optical axis intersects
the pad centre at the trial midpoint. Compare stationary and
0.12 m/s approaches for 30 pictures at 10 Hz. Use a simulated open
shaft and eight noisy, sparse, downward phone depth maps on a 10 cm
circle at 2.05 m. Generate the climb and all current pictures with
simulator optics and HEVC. The plain floor is uniform throughout.
The local sample and cloud study use disjoint seeds.

The 12,240 cloud trials comprise 6,000 core changes (hand, animal, 5 cm
toy, 5 mm cable and moved rug), 720 each for 2 mm cable, glass, paper
and camouflage, 1,680 clean trials and 1,680 lighting and blur controls.
Additional empty replays share trajectories, sensor seeds, errors and
backgrounds. Report how many changes had a passing empty replay.
`sequences.csv` records the first proof, age, total CPU,
peak CPU and elapsed times, refusal counts and coverage. `sequences.md`
reports results. Incomplete cohorts, any accepted change or failure to
reach 45/56 clean trials per textured floor at one common height fail
the cloud gate. Uniform floors require an operator.

## Previous local checks before the wide search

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

### Previous limit from the bounding rectangle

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
The current study instead measures coverage at five heights with a
scanline mask. It never extrapolates unsupported ground.
