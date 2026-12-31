# Simulated map handoff and return

These short cuts explain a failure. Use the **full** missions to score a
candidate. From a fresh cloud checkout with history, Swift 6.2, Python 3.12,
av, pillow and numpy, run each with a new output folder.

```bash
p=apps/ios/Modules/DroneTrack/Benchmarks
bash "$p/full.sh" survey "$OUT/survey"
bash "$p/full.sh" doors "$OUT/doors"
bash "$p/full.sh" homes "$OUT/homes"
```

The unguarded survey uses F's four routes with realistic readings, HEVC,
packet delivery, exposure effects and no satellite receiver. Count all
7,200 exposures per route. A descent without a position in the final
second fails. Check time to first lock after each pad crossing at 180, 352,
524 and 696 seconds. Crossing the launch coordinates may leave all surveyed
points outside the camera. F also checks returns to individual ground cells.
The 4.75–5.25 m band samples changing heights. It cannot establish a
constant-altitude flight.

The closed-door spin sees none of the second room. Seeds 101–140 rotate
through straight, left, right, turning and long stay. Include zero-lock
flights. Measure from 12 cm past the doorway. The goal is 2.4 m in and
the wall is at 4 m in this world, so the 4 m bound needs a larger world.
Guarded homes use the same guard, explorer, simulator and encoded readings
for both tracker commits. Compare lock fractions for each home. F also
checks safety and progress. Prior ScanSim surface coverage used a stand-in
tracker. These diagnostics measure position only.

## Short cuts

```bash
export DRONE_READINGS=realistic
bash "$p/passages.sh" --cuts "$cache" "$out" survey door
python3 "$p/cuts.py" "$out"
bash "$p/known.sh"
```

Use an empty cache for a new harness. The first render freezes luma,
packets, timestamps and delivery. Truth enters only the scorer. The survey
keeps frames 0–199, 1700–1899 and 7000–7199. Time advances over the
gaps. The map, receiver, codec and random stream have only processed the
cuts, so the returns do not reproduce the exact cloud histories. Door 105
uses route 4's first 20 s with camera effects. Exposure numbers are zero
based. The drift column divides the change in the 3D error vector by the true
chord from the last usable control, for chords over 50 cm. This is a
diagnostic, independent of the distance used by the estimator.
The loss table uses delivered frames and median baseline when one
exists. The branch entering this round includes experiments subsequent to
093aa4ebf.

| Window         | Delivered | Baseline cm (pictures) | Tested | Paired | Other view failed | Low parallax | Range mismatch |  Made | Kept | Re-seen | Keys added |
| -------------- | --------: | ---------------------: | -----: | -----: | ----------------: | -----------: | -------------: | ----: | ---: | ------: | ---------: |
| Survey 120–149 |        30 |                7.6 (9) |  264.6 |   85.5 |              14.7 |         11.1 |            0.5 |   1.1 |  1.1 |     2.3 |          3 |
| Survey 150–199 |        48 |              22.7 (32) |  216.4 |   53.3 |              36.8 |         12.2 |            0.9 |   1.8 |  1.4 |     4.4 |          4 |
| Door 80–96     |        17 |              33.0 (17) |  313.4 |  278.2 |              75.5 |         40.6 |            7.2 | 152.8 |   63 |   120.2 |          6 |
| Door 97–116    |        20 |              32.0 (20) |  316.6 |  301.8 |              57.2 |         30.6 |            7.3 | 205.1 |   60 |   145.4 |          5 |

Tested through re-seen are mean counts per picture. Some paired sites
lack a baseline or fail the final two-pixel reprojection check. Re-seen
counts old flight points in the current metric fit. The 180-slot rolling
view keeps up to 120 old tracks. Eight views age out in 0.8 s. Archived
keys enter every 24 cm or about 16° with at least 18 points. Neither
20-key survey nor 22-key doorway history had reached 96-key eviction.
The survey lost six otherwise new points to confidence 0.457 on 173.
After 176 no pose survived. Door 112 retained 149 metric matches at
confidence 0.896, but 3.70 m after the last anchor the radius reached
1.009 m. The 1 m publication gate held. Local matching continued
privately. A bad baseline had set the maximum scale slope for every
future metre.

The first return had zero visible fixed landmarks in the sampled
projection, mean brightness 112.5 and a nearest spin view 4.5 m below
with a 0.2 rad turn. Descent averaged 20.5 then 31.7 projected fixed
points, luma 112, and 0.1 then 0 rad turn. The spin search spent 8–16
reference orientations per exposure, 2,656 then 2,526 comparisons,
zero candidate poses. The old flight search needed a valid prediction
within a distance plus angular penalty of 0.85 m for surveyed controls
or 1 m for local keys, followed by a nine-pixel search. It made zero
attempts across both returns. No recovery can be proved by a path that
shows no previously surveyed texture.

## Design and limits

The local map takes its keyframe, covisibility and alternating structure
and pose steps from the ideas in [ORB-SLAM, sections V and VI](https://arxiv.org/pdf/1502.00956).
This implementation uses its own photometric patches. No third-party
code, vocabulary or phone dependency is required. It optimizes the
current camera against older ranges, then optimizes range with the
accepted cameras held fixed. It does not run a full pose graph solve.

- A sparse frontier may triangulate against two archived views with
  different baselines even if the last picture barely moved. A 30 cm
  transverse chord at 312 px focal length and 0.06 inverse-metre sampling
  can skip 5.6 px. The longer search steps by one pixel near infinity,
  at most 112 samples per ray. Quantization and failed patch matches
  are not separable in the original counters.
- Up to six covisible views refine inverse range after a pose has passed
  the capture checks. At least three must agree. New points cannot vote
  on their birth pose. The worst contributing position floor travels with
  each point. The 32 surveyed controls stay separate from the 96 flight
  keys. Only a confirmed surveyed constraint can retire the shared error.
- During loss, rank spin, control and flight views at three scales and
  nine translations, including a reflected competitor. Check at most two
  candidates geometrically per picture, cycling overlapping neighbours.
  A proposed place needs two current six-axis fits within 350 ms, at
  least 32 inliers in six image regions, 75% inliers, RMS at most 1.25 px.
  A flight key can restore local correspondence but cannot reduce the
  accumulated common variance. The original descriptor sweep still runs.
  When that sweep finds the last trusted view again within 35 mm and
  about 3°, two disjoint, independently resected sets of surveyed
  features can corroborate the same view on one exposure. Each must
  meet the geometric criteria above and agree to 15 mm and 0.01 rad.
  A different place requires two consistent exposures.
- A speed packet predicts patch centres and can regularize a solution
  that has already passed visual consensus. A zero bin includes up to
  5 cm/s per encoded axis before bias. It gives no stationary constraint.
  The pressure-height gate includes 5 cm half-bin plus 9 cm allowance
  for bias and timing. Outside this interval the position error grows.
  During a return the pad search tries one offset per exposure at
  0, ±5 or ±10 cm from the reported height. Terrain matching must
  recover the pose twice. A height difference cannot determine
  horizontal scale in level flight.

With path length d and scale slopes s, the shared radial floor squared
includes the initial radius squared plus 9 times the sum of 0.00012 d
and the square of the accumulated slope-distance products. Better
stereo reduces the slope on future increments only. At the best allowed
0.03 slope, starting at 13 cm, 4 m requires at least 39 cm and a 1 m
radius is reached by 10.96 m. Even perfect matches do not meet the door
target under this model. For a 37 m leg with 20 cm initial radius the
effective one-sigma scale term would have to be below 0.87%. This is a
limit of this estimator and sensor model. Other estimators may differ.

For exploration, call `await tracker.forecast(path: cameras, lens: lens)`
with up to 32 optical poses while a precise fix remains. Prefer an
oblique pass with a 1–1.5 m transverse baseline in the known room where
clearance allows. At 312 px focal length and 5 m depth that gives
62–94 px of disparity. Test a look back before the forecast reaches
30 cm, within roughly 2.9 m of the last anchor even in the best case.
To fly longer legs, deliberately revisit surveyed texture from comparable
heights and headings, or add externally surveyed controls along the route.
Projection alone cannot prove an anchor, range, or free space.

## Per-picture guard margin

Each cloud gate runs `bash "$p/rooms.sh" "$out/limits"`. The reference
tracker comes from git object `70fe4e803` and links to the same receiver,
simulator, sensor and scorer as the candidate. F's home number is the
seed (1, 3, 5, 7) on its home 1 fixture. This test supplements the
guarded flights. It avoids comparing pictures taken on different paths
after the guard makes different decisions.

The 16 s cut has a 1.14 m rise over three seconds, hover and lateral
out-and-back strokes at 0.1, 0.3 and 0.6 m/s peak. Compare positions at
exposure and velocities at that instant. Both replays read the same
delivered HEVC luma, realistic packets and timestamps. One wider bound,
lost reference fix, dropped velocity or error outside its limit blocks
promotion. Transition speeds below 0.1 m/s still count for truth checks.
Missing velocity is printed as NA and never counted as measured zero.
The four extra columns are three-sigma contributions in metres. Add the
visual, exposure and clock terms in quadrature, then take the maximum
with the inherited floor. Read every exception in `limits/exceptions.csv`.
