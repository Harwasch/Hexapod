# Offline challenge to a place proposal

See [the committed split](SPLIT.md), [scan interventions](CAUSE.md) and
[rotation trace](ROTATION.md). No tracker state enters the proof.

**Versions.** V1 (7f11d190f) reserved alternate whole scan keys plus
96-pixel margins on the other keys. On development, the remaining depth
channel produced no XYZ proposals. It never saw evaluation data. V2 uses
all scan views, keeps the middle 320 columns for proposing and both outer
160-column strips for verification. It resamples verification keys to the
flight pixel pitch. Both versions reserve the outer 112 columns on each
side of each 480×270 decoded query for verification. The geometry, motion
and scoring grid are the same. Only V2 proceeds to evaluation, regardless
of whether development selects a candidate. If none qualifies, all rows
are diagnostics and there is no recommendation to enable a rule.

**Inputs.** The full proposal control is the existing gradient search on
the entire scan and frame. Only the split proposal is eligible for combined
proof. All masking happens before feature extraction, including both ends
of optical flow for pictures-only scan triangulation. RGB gets no depth
samples from the recording. It uses the same simulated phone pose drift
and sparse triangulation as the public benchmark. Those poses depend on
the reference scan trajectory. No private phone, ARKit or drone was tested.
The two optical channels share calibration, a coordinate system, scene
content and video compression effects. Data separation cannot guarantee
statistical independence.

**Image test.** OpenCV SIFT and AP3P run independently on withheld inputs.
Search every usable key, direct and mirrored. Seed each robust fit with
descriptor matches below 300 distance and a 0.86 ratio. Peel the first
inliers to search again within the same view. For scoring keep up to eight
neighbours including ties and count distinct 8×8 image bins with reprojection
error under four pixels. A rival is any reflection, a shift of at least 10 cm
or a rotation of at least 5°. Also test translations on world and camera
axes from 12 to 52 cm by 2 cm, quarter turns about vertical and optical axes
and transfers between ordered pairs of scan cameras. This finite search can
miss a rival. Its margin compares the best to the strongest **found** rival.

Require 12 bins, fits from two different scan keys with at least six bins
each within 8 cm and 4°, support in four of twelve image regions and both
wings, and proposal agreement within 8 cm and 4°. Each qualifying frame
must reach a best/rival ratio of 1.25, 1.5 or 2. For zero rival support the
denominator is one. No live point or projection from a proposal supplies
support.

**Motion test.** Integrate 10 Hz body velocities through measured attitudes
and compare the 3-D chord in the first camera frame and full relative turn.
Use only delivered samples. A missing or duplicated tick, stale sample,
gap above 150 ms, failed adjacent motion test or absent unique proposal
breaks continuity. Require all pairs among 2, 3 or 4 selected pictures in
a 1.6 s window to pass. Each pair clears the minimum time and displacement
after subtracting position uncertainty. Intervening pictures must pass
uniqueness and adjacent motion too. No output is carried into silence.

| Baseline index | Seconds | Metres |
| -------------- | ------: | -----: |
| 0              |    0.09 |   0.01 |
| 1              |    0.24 |   0.04 |
| 2              |    0.49 |   0.08 |

The motion allowance is conditional on the helper generator. Let noise be
√3 × 0.05 + 0.016 m/s for rounding and bias, U = (measured speed + noise)
/ 0.97, L the integrated U, T the tick span and a,b the absolute exposure
offsets from the two ticks. Translation adds the integrated noise + 0.04U,
both endpoint terms a(U + 3.2(0.05 + a/2)) and its counterpart at b, and
(0.019 + 0.0008T + 2.5a)L. Turn adds 0.038 + 0.0008T + 2.5(a+b) radians.
The 3.2 m/s² and 2.5 rad/s assumptions are not certified TUM limits.

**Output error.** Score the current proposal at exposure. No extrapolation.
For each supporting fit, propagate measured reprojection RMS (0.5 px minimum)
through the six-parameter projection Jacobian. Use three times the square
root of the trace of each covariance block, limiting effective sample count
to four per occupied region. Add the discrepancy from the independent
winner and take the largest such sum. Add the winner-to-proposal discrepancy.
Position also adds the 2 cm phone bound and three times the input depth
uncertainty (2% or 8%) times the largest supporting camera baseline.
This conditional estimate is not a guarantee against common bias, scan
distortion or a false place. Bare proposals and motion-only controls keep
the original benchmark optical limit and unstated turn limit.

**Stress tests.** A cold acquisition starts after 4–8 seconds without a
usable view, with 17 rendered pictures at 10 Hz. The missing prefix is
accounted for in elapsed time. The renderer uses textured planes and shelf
edges, equal copies 6 m apart, reflected and rotated copies, a close moving
torso proxy at 0.9 m drifting 8–12 cm/s, a 0.5–2° progressive scan yaw
error, a 20 ms row sweep in a turn, or a life-size static picture of the
tiled wall on a flat display at another site. A separate negative control
supplies a motion-consistent wrong trajectory on the same flight. It is
never used to support the verifier. The screen adversary proposes the
photographed scene. These are simplified geometric tests.

**Reproduction.** From the repo root with the existing real environment
and clean scratch output run the local script in this folder with arguments
`cause`, then `dev`, then `check`, then `78 260`, `260 442` and `442 624`
as separate queue jobs. The final batch scores B. The diagnostics use
print taps in a disposable git archive. No tap is compiled into the app.
The frozen input helpers are read via git show from 74e7bade8. No downloads.

## Reading the evaluation files

The `depth` column label means the RGB-D scan proxy. The `rgb` label means
phone images with the metric motion proxy and triangulation. Rule `full`
uses all pixels. Rule `split` uses the reserved-pixel proposal without
any proof. The `motion` controls start from full proposals, while `image`
and combined rules start from split proposals. Natural and forced tests
use the same 546 seeds. The period groups include all scene types sharing
that texture period.

- `overM` counts positions outside the stated limit. `over` counts the union
  of position and turn violations. Wrong rows also include fixed 20 cm and
  5° failures and the tile and forced criteria. `nearStep` is a conservative
  magnitude flag. It includes large shifts to another room.
- `retained` counts correct outputs at the same exposure as a correct full
  control. It applies only to recordings. `trials`, `issuing` and `failed`
  count sequences or flights represented, issuing a scorable answer or
  issuing at least one wrong answer.
- `gap` is the longest continuous interval without a right answer.
  `silentGap` counts silence only. Time ends one nominal period after the
  last exposure. Coverage gaps break covered intervals. `maxCold` includes
  the leading simulated blackout. `first50` takes the median delay among
  sequences that issued an answer. `span` is time between earliest and
  current witnesses in the shortest passing set. Times are seconds.
- `err` and `limit` are metres. `deg` and `turn` are degrees. The suffixes
  50 and Max indicate median and maximum over issued scorable answers,
  including incorrect ones. Empty fields mean no sample or no finite
  angular limit. In the wrong-frame files the raw angles are radians.
- Run `audit.py` with the scratch output folder as argument to reconcile
  aggregate wrong counts, affected trials, position overruns and sample
  sizes with the frame logs, then write the compact result tables.
