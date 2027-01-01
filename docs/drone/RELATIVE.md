# Can the two position margins share a bound?

**Simulation study only. Keep both margins today.** A common translation cancels for a static object observed by this tracker. The recordings cannot establish continuity or a worst-case bound. The reviewer and coordinator own any change.

## The condition

In a fixed metric frame let e(t) be estimated minus true position. For a static object observed at s, object minus body has translation error e(s) − e(u) at every instant u through braking. With valid absolute certificates its norm is bounded by B(s) + B(u). Take the minimum of this sum and an independently guaranteed displacement limit for this interval. Correlation alone proves nothing.

Include endpoint noise, integrated drift, scale error times path length and frame rotation along the path. Separately retain ray orientation error 2D sin(θ/2) at maximum range D, camera lever arm, body rotation, timing, calibration, depth, voxel, wind and stopping margins. Date both stereo pictures at exposure and include delivery lag through stop. The stereo baseline covers a different interval.

Require one verified physical lock and frame across all contributors. Revert to absolute after any reset, jump, loss, re-find or accepted correction, for expired or mixed evidence, phone air, pad coordinates, human walls and area edges. If absolute integrity fails too, withhold motion. Moving objects require separate closure.

**Implementation cost.** Tracker supplies certified epoch, time, rotation, displacement and scale envelopes. Map keeps origins, times, uncertainty, epochs and conflicting observations per witness alongside absolute evidence. Preserve unknowns and reopening votes. Guard independently reads both sources and reevaluates forward, reverse, braking and home sweeps at use, plus absolute permission. Never trust an explorer flag or bake transient credit into permanent free air.

## How truth can be closer

[Simulation](../../apps/ios/Modules/DroneExplore/Offline/test_relative.py) along a contact normal covers constant 3.8 cm/s slide by integration. Reversal hides 3.8 cm midway between identical endpoints. Repeating rooms can jump 18 cm in 0.2 s against a 0.76 cm prediction. A 2 m alias defeats both nominal 10 cm bounds. At 4 m, 2° yaw moves a point sideways 14 cm. Ignoring 0.7 s delivery hides 2.4 cm. Three-minute evidence can be 19 cm wrong. Around an 8 m square, opposite 2% scale errors leave 8 cm despite zero net travel.

## Recorded sensitivity

[Replay](../../apps/ios/Modules/DroneExplore/Offline/relative.py) reads ten room-plan4 logs and the depth archive. The two perfect controls have zero stereo closures. In eight real runs, difference the exposure camera residuals across uninterrupted reported locks, splitting gaps over 250 ms. At ages ≤1 s (73,280 pairs), median / p95 / max displacement were 0.39 / 1.74 / 8.31 cm. At ≤2 s (136,847 pairs), 0.43 / 1.84 / 9.46 cm. Orientation error across 8,565 cameras was 0.17° / 0.50° / 1.35°.

| Assumption       | Half-band cm median / p95 | Closures / distinct cells | Centred failures 7 / 1 | Pad / other active / return cells | Pad / return s |
| ---------------- | ------------------------: | ------------------------: | ---------------------: | --------------------------------: | -------------: |
| Today            |             69.85 / 95.15 |               5018 / 4868 |                 75 / 0 |                      17 / 94 / 24 |    191.15 / 54 |
| Relative         |             67.01 / 93.36 |               4287 / 4203 |                 75 / 0 |                        4 / 94 / 2 |    189.25 / 54 |
| Half depth error |             40.75 / 53.24 |               1484 / 1484 |                  0 / 0 |                        0 / 29 / 0 |   50.65 / 53.6 |
| Both             |             38.25 / 51.99 |               1243 / 1243 |                  0 / 0 |                        0 / 29 / 0 |   50.65 / 53.6 |

Half-band is 2rD + B(s) on the first closing ray. Halve r only in the depth arms. Model displacement with 9 then 10 cm plus a 1.4° lever at measured range. Leave the box intact, credit 8 cm already charged there when the current limit is at least that large, and clip the residual to [0, B(s)]. Revert after 2 s or a recorded lock break. These empirical caps cover sampled errors only. Substituting measured median / p95 / max for the translation caps leaves 3,106 / 3,297 / 4,118 closures. Even the median leaves 37 centred failures.

Replay all logged stereo rays in each closing exposure at 8 cm steps against affected cells. Deduplicate within flights. Centred failures use true range through 75 and 6 zero-vote blockers at capture. A positive margin still needs a sampled clearing ray. Count implicated closures at first query, then remaining logged pad and noWayHome ticks with any unexplained blocker or repeat retained. In home 7, 21 return cells get another hit at 66.618 s. If repeats explained by bands alone also shrink, half depth could remove the last 53.6 s. Their provenance is ambiguous. This fixed-history replay cannot predict new closures, recovered flight time or a safe route.
