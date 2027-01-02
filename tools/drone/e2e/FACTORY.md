# Stationary factory trace

**Simulated DroneTracker · position easier than real**

The first failure is preparing the pad from the phone scan, before
the first aircraft picture. No eligible reference has 24 usable projected
features. Tracker `ea9853aa5` says **Face nearby texture**. The start check
fails even though enough landmarks elsewhere let `begin` return normally.

Both replays use seed 2, the original factory trace and the pinned build
in [POSITION.md](POSITION.md). Every one of the 100 delivered pictures
has the body at (2, 0.06, −5) m, motors off, grounded, with gimbal pitch
zero and a telemetry gap at most 72 ms (tracker limit 150 ms). The minimum
witnessed area is 45.49%. The trace ends without take-off, so it tests
grounded acquisition only.

| Stage in processing order | Legacy pictures | Stabilized pictures |
|---|---:|---:|
| Phone frames / corners | 47 / 9,864 | 47 / 9,864 |
| Corners with a range sample inside the depth grid | 5,245 | 5,245 |
| Stable 3D features after depth-neighbour check | 4,758 | 4,758 |
| References with ≥12 stable points | 32 | 32 |
| Eligible by pose, error and periodicity | 7 | 7 |
| Points in these references / passing the pad range test | 442 / 441 | 442 / 441 |
| Projected inside the 16 px margin / passing patch energy | 65 / 65 | 65 / 65 |
| Best single view, points / grid cells | 17 / 5 | 17 / 5 |
| Qualifying views needed / found | 3 / 0 | 3 / 0 |
| Survey fallback, lidar bins / extra near, middle, far / bearings | 196 / 11, 7, 10 / 8 | 196 / 11, 7, 10 / 8 |
| Qualifying survey centres needed / found | 3 / 0 | 3 / 0 |
| Live corners min / median / max | 73 / 78 / 82 | 141 / 151 / 166 |
| Best direct descriptor matches per live frame min / median / max | 12 / 15 / 18 | 7 / 10 / 14 |
| Native exits without supported fit | 100 | 100 |
| Accepted locks / delivered pictures | 0 / 100 | 0 / 100 |

The seven projected point counts were 8, 8, 17, 9, 7, 8 and 8 across
3, 1, 5, 5, 3, 3 and 3 cells. `Pad.prepare` requires both 24 points and
five cells in each candidate. Projection into the low camera's usable
field drops 376 of 441 in-range points. Patch energy rejects none of
the remainder. The parallax, agreement and scale checks are never reached.
`Survey.prepare` also lacks three qualifying viewpoints.

Every aircraft frame reaches the grounded solver. Without a ready pad or
survey it returns before patch following, pose consensus, inlier spread,
residual, distinct-centre and final confidence checks. There is no fitted
error to test. The live descriptor counts are a separate observation by
the probe, outside the grounded decision. They are different from matches
between adjacent pictures.

**Proposed next experiment.** Keep the same pad and aircraft trace. Walk a
lateral phone arc at lower heights, facing nearby features shared with the
ground camera. Check for three qualified views and the existing baseline
and agreement tests before collecting a new stationary clip. This is a
proposal only. The trace gives no evidence about airborne recovery.

Reproduce the stage counts with
`python3 tools/drone/e2e/factory_trace.py "$OUT"` after the controlled
replay. It checks the exit status, delivery, grounded state, trace length
and number of sampled keys before reporting. A zero call count means that
a check was never reached.
