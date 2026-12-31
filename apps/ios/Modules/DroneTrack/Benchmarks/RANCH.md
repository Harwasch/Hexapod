# Simulated ranch visibility audit

Run from the repository root in the same environment as the receiver
comparison. Use a fresh cache whenever the renderer, codec, seed or
script changes. The short clips are separate from the cloud flight gates.

```bash
p=apps/ios/Modules/DroneTrack/Benchmarks
bash "$p/ranch.sh" "$cache" "$output" survey down
bash "$p/ranch.sh" "$cache" "$output" level low slow overlap
```

The first pass saves decoded pictures, link delivery, sampled packets
and ground truth. Setting `AUDIT=0` runs only the live estimator.
Setting `AUDIT_ONLY=1` analyses an existing result. The offline process
cannot write to the running estimator. Each row of `*-loss.csv` has
the exposure index, height above terrain, westward travel, delivery,
usability, actual error and three-sigma estimate, local metric and
bearing counts, retained landmarks, anchor status, local fit spread
(out of twelve regions), RMS residual in pixels, confidence and tracker
time. No-delivery rows have no new observation. Their tracker counters
describe the last call.

The separate observability columns use the known pose to centre
searches. They give an optimistic diagnostic. A match here is never
a flight fix. Features are detected corners. Paired patches use
the preceding image. Visible counts projected spin points, including
duplicates across cameras. Each fit counts individual live patches
once on a 60 by 34 grid and records matches, PnP inliers, occupied
regions and RMS. The diagnostic counts support at 24 inliers, five
regions and at most 1.48 px RMS. Online checks also require a live
prediction or global resection, ambiguity rejection, motion consistency,
quality, a usable radius and any phase-specific evidence.

- Spin uses original phone points in all overlapping views.
- Half detects and follows points on half-width and half-height images.
- Plane warps patches around measured points using a horizontal tangent.
  It creates no ranges.
- Long uses phone stereo beyond 5 m, verified in a third phone view.
- Climb triangulates from earlier pictures sampled every 0.6 s through
  11 s. It cannot use a later view to rescue an earlier loss.
- Combined deduplicates all five sets before a joint fit.
- Distant counts upper-image pairs with under two pixels of disparity.
  This is an upper bound on potential direction cues, including nearby
  surfaces in a pivot. No semantic label or metric point is inferred.

The cause column attributes each failed attempt once. Link comes first.
A finite radius at least 1 m includes already weak measurements and may
coincide with a geometry failure. Other weak measurements follow. For
the remaining failures the table checks detected corners, projected
ranges, inlier support and spread in order. Resection means insufficient
online evidence despite plausible offline geometry. No cause is inferred
from the true error.

Survey replays the first 36 s of F's seed 1 route. Down renders the
same body path and link mask with pitch ramping to −1.04 rad between
2 and 8 s. Level climbs to 5 m, turns west and begins a 24 m traverse.
Low changes the height to 2.5 m. Slow lengthens the climb from 10 s to
16 s. Overlap lengthens the planned traverse from 36 s to 54 s. Prefixes
stop at the same nominal displacement. These three counterfactuals need
new renders because the original recording contains no such viewpoints.
