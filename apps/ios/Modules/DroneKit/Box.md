# Simulated clearance on the joined guard

## What was blocking the pad

F's recorded home 1, tick 64 at 3.45 s (flight harness 4bd53c178,
guard 70fe4e803, explorer 2db0eaff8, realistic readings) requested hover.
It was still climbing. The tracker reported 52.47 cm/s upwards, the
controller 30 and truth 24.81. The guard used the largest **3D** speed
to grow every axis, even though the horizontal component was tiny.
The receipt age was 139 ms. The 1 mm hover probe did not set the braking time.

| Horizontal half-box                       |     cm |
| ----------------------------------------- | -----: |
| Body over all yaw                         |  19.80 |
| Tilt (inferred from the recorded extents) |   0.04 |
| Stand-off                                 |   8.00 |
| Tracker capture allowance                 |  11.89 |
| Transverse stop                           |   0.09 |
| Wind for 1.0653 s                         |  47.94 |
| Tracker velocity allowance for 1.0653 s   |  26.77 |
| Heading on vertical probe                 |      0 |
| Recorded total                            | 114.52 |

The vertical half-box was 110.37 cm including a 9.56 cm height mismatch.
This sample cannot establish settled drift. The following sensitivity
comparison isolates speed by fixing the other inputs.

## Matched straight probes

All distances in cm per side except the last row. Use SI units in the
formulas. F's metre audit (6e6f82271, simulated home, real tracker) gives
marginal medians of a = 0.073 s receipt age, P = 0.0749 m capture and
u = 0.2409 m/s velocity allowance. These are 3σ allowances from
`PoseEstimate`, including its floors. The measured median position miss
was 0.27 cm. Using that miss as P would discard the tracker contract.

Use a level body, agreeing heights and an illustrative measured lateral
drift c = 0.008 m/s, small enough to pass the independent direction veto
at 0.1 m/s. Both sensors agree. Velocity along the ray and the local cap
equal v. Confidence is one. These are matched queries, not a joint
percentile or a promise that the first cap probe fits.

Set b = 1.2 m/s², R = a + 0.35 s, m = hypot(v,c), T = R + m/b,
D(s) = Rs + s²/(2b). The 350 ms comprises 250 ms to neutral and an
assumed 100 ms delivery. The joined radial horizon J = T + a.

| Joined term           | Source and formula                                                | Hover |   0.1 |   0.3 |    0.6 |
| --------------------- | ----------------------------------------------------------------- | ----: | ----: | ----: | -----: |
| Horizontal hull       | Body, hypot(14,14) cm                                             | 19.80 | 19.80 | 19.80 |  19.80 |
| Vertical hull instead | Body, half height                                                 |     6 |     6 |     6 |      6 |
| Tilt                  | Measured, add 6 sin(tilt) horizontal and 19.80 sin(tilt) vertical |     0 |     0 |     0 |      0 |
| Buffer                | Assumed minimum                                                   |     8 |     8 |     8 |      8 |
| Capture               | Tracker, P                                                        |  7.49 |  7.49 |  7.49 |   7.49 |
| Cross drift           | Measured, D(c) using assumed brake                                |  0.34 |  0.34 |  0.34 |   0.34 |
| Height, Y only        | Measured absolute disagreement                                    |     0 |     0 |     0 |      0 |
| Heading, X and Z      | Assumed, D(v) sin(0.15 + 0.1 R)                                   |     0 |  0.89 |  3.14 |   7.72 |
| Wind                  | Assumed profile residual, 0.45 J                                  | 22.62 | 26.08 | 33.57 |  44.82 |
| Velocity error        | Tracker, u J                                                      | 12.11 | 13.96 | 17.97 |  23.99 |
| **Half width**        | Sum, excluding Y-only terms                                       | 70.36 | 76.56 | 90.32 | 112.16 |
| **Half height**       | Sum, excluding horizontal terms                                   | 56.56 | 61.88 | 73.38 |  90.65 |
| Forward length        | D(v), hover probes 1 mm upwards                                   |     0 |  4.65 | 16.44 |  40.38 |

The measured momentum rays are checked separately. Their lengths do not
add to the requested translation. The hover ray can still be followed by
a horizontal braking query. For the room calculation include that ray too.
The simulated body, brake and residual come from `Simulated/World.swift`.
No maker's claim sizes this box. The hover accuracy and wind resistance
claims in track A's Hold.md do not bound the transient response.

### Overlap audit

- `positionBound(age:)` includes u a. `sweepBound` adds wind × a and
  then charges **both** rates for R + m/b. This repeats the same receipt
  interval, 3.285 cm wind and 1.759 cm speed error in every matched row.
  The tracker's separate capture jitter predates receipt.
- Existing motion, including drift from an established flow, already
  appears in measured stops. Adding a fresh 45 cm/s vehicle velocity on
  top of that is different from a new air-speed step. A speed reading
  cannot identify ambient air speed or available thrust.
- Axial travel, orientation error and body extent protect different
  directions. A large cap can make the first box misleading. The guard
  bisects failed translation probes and must still fit both measured stops.

## Lasting flow decides the wind allowance

**Keep 47.94 cm at tick 64.** There is no finite wind allowance for
unbounded hold loss in a lasting flow. The existing value is a finite
stopping-horizon reserve only. Neither it nor a successful quiet hover
certifies survival of this fault. No airspeed, independent backup hold
authority, guaranteed time to touchdown or future flow bound is supplied
by the joined guard inputs. Even a fully observed empty room can have an
open window. That applies equally in a field. The guard still checks
measured movement, mission boundaries, ceiling and known free space on
every decision. No place classification, calm latch or hardware change.

For an air step U = 0.45 m/s with drag k per second, use v′ = k(U − v)
before correction. From rest x = U(t − (1 − exp(−kt))/k) ≤ kUt²/2.
This describes **new** motion. At nonzero initial speed v₀, replace the
subtracted U(1 − exp(−kt))/k by (U − v₀)(1 − exp(−kt))/k. There is no
second initial drift. k = 1 is assumed and 3 is a stress case. The
0.24–0.54/s open rotor range is background from track A's Draught.md,
not a measurement on this aircraft.

After delay L, give the vehicle even the entire counter-acceleration A
toward safety. The limiting outward speed is U − A/k if positive. At
k = 3 the joined brake of 1.2 m/s² leaves 5 cm/s, the halved brake
leaves 25 cm/s and no hold leaves 45 cm/s. Eventually all three hit.
At k = 1, 0.6 m/s² can arrest the step. For A > kU the exact extra
distance after L is (v(L) − q log(1 + v(L)/q))/k with q = A/k − U.
From a rounded-away 5 cm/s at L = 0.85 s, total travel is 27.49 cm
for k = 1 and A = 0.6, or 36.19 cm for k = 3 with a hypothetical
1.5 m/s². The latter authority is not established.

The independent test starts the flow just after observation, giving it
150 ms of camera age plus twice 350 ms before counterforce. Earlier
onset maximizes travel for this monotone forcing. A 5 ms integration
runs for 12 s or to first hull contact. At 45° yaw each wall sees the
full 19.80 cm horizontal radius. The corner case directs the same flow
along the diagonal. There is a 3 cm adverse position error and the
velocity packet rounds 0.05 m/s from below to zero. We use the bin's
upper limit. No steering or successful landing after the interruption
is assumed. These are simulated forced exposures at an admitted hover,
not closed-loop scans.

## Sensitivity only

Full horizontal box width in cm. “Stated” here means the entire radial
speed allowance u. The Swift field `velocityError` is **one** sigma.
The last three columns instead supply each value as that field. No
change to either tracker or multiplier.

| m/s | Current |    u 5 |   u 10 |   u 20 |    σ 5 |   σ 10 |   σ 20 |
| --- | ------: | -----: | -----: | -----: | -----: | -----: | -----: |
| 0   |  140.72 | 121.53 | 126.55 | 136.61 | 131.58 | 146.66 | 176.82 |
| 0.1 |  153.13 | 131.00 | 136.79 | 148.38 | 142.59 | 159.98 | 194.75 |
| 0.3 |  180.64 | 152.15 | 159.61 | 174.54 | 167.07 | 189.46 | 234.22 |
| 0.6 |  224.33 | 186.30 | 196.26 | 216.18 | 206.22 | 236.10 | 295.86 |

## Before and after

The one guard change prices the requested simulated camera translation
first, limited by the local cap. The former first probe used the entire
cap even for a smaller wish. On rejection it tried up to 14 shorter
translations. Both versions enforce the stopping proof, both measured
momentum rays, confidence and the speed cap. A request to go slowly
cannot reduce the radius for existing momentum. Launch, diversion, GPS
transit, hardware and the bench keys keep their original rules.

Full horizontal widths in cm at a 1.5 m/s local cap, with the matched
inputs above. The last column includes the independent measured ray and
rounds up to the first passing whole centimetre. A wall touching the
box fails.

| m/s   | First query before | First query after | Required for this speed before and after |
| ----- | -----------------: | ----------------: | ---------------------------------------: |
| Hover |             140.72 |            140.72 |                                      142 |
| 0.1   |             372.61 |            153.13 |                                      154 |
| 0.3   |             372.61 |            180.64 |                                      182 |
| 0.6   |             372.61 |            224.33 |                                      226 |

At a 0.5 m/s local cap the former first width for 0.1 or 0.3 was
209.44 cm. This saves failed probes. It does **not** make the physical
minimum smaller. At hover and while turning, the measured drift still
has its own stop ray. Its endpoint adds c(R + m/(2b)) and its heading
spread uses D(m).

In a fully mapped empty room at flight height with 2.50 m of vertical
space, the matched hover and in-place turn fit a 1.42 m square. A
centred **one-metre traverse** at 0.1 m/s with full stopping distance
at the far end and a 90° turn needs a 2.63 m square in the scripted
test. A 2.62 m square fails full speed. The traverse length is a test
choice. There is no unique minimum room without a travel distance.

For the prescribed door trace use the metre audit's door medians
a = 74 ms, P = 16.04 cm and u = 24.17 cm/s. With a square centred
approach, no transverse speed and ample lintel clearance, the first
passing widths are **170, 198 and 242 cm** at 0.1, 0.3 and 0.6 m/s.
No 80 or 146 cm door. This is a guard geometry threshold, without
map erosion or a flight through a door. **No finite door** guarantees
survival of an unlimited draught after loss of hold.

## Reach and attacks

For each speed and seeds 1–10,000 across eight homes, take off with
`SimulatedDrone`, establish forward motion for 750 ms, measure from
the last observation, let the final command arrive 173 ms later and
allow the sender to expire. Sample truth at 50 ms intervals for two
seconds following that delivery. Check the actual level hull against
all six faces of the swept prism, preserving 8 cm. The simulator checks
physical contacts internally on each integration segment. The reach
is the largest sampled Euclidean centre displacement, including axial
travel. These trials isolate plant response with a fixed proof at each
speed. They do not run image tracking.

| m/s   | Worst reach cm | Seed | Least surface gap to proof edge cm |
| ----- | -------------: | ---: | ---------------------------------: |
| Hover |           1.85 | 7614 |                              48.90 |
| 0.1   |           7.01 | 1471 |                              54.21 |
| 0.3   |          19.68 | 1471 |                              65.71 |
| 0.6   |          38.74 | 1471 |                              82.98 |

Zero contacts in 40,000 ordinary trials. The joined `.gust` fault
adds a controller target for 650 ms. In 84 separate trials with a
150 ms picture age and gust edges every 50 ms from capture to +1 s
the peak lateral reach was 21.33 cm at the earliest edge, with zero
contacts. That pulse does not model the sustained flow.

The initial reaction-only test failed with 11 contacts in 12 cases.
It used the 350 ms quadratic term, 5 cm/s × 500 ms for velocity
uncertainty and A = 1.5, 0.6 or 0 m/s². The regression also exercises
A = 1.2. It places the walls 0.1 mm beyond the actual joined hover proof
with 150 ms age, P = 3 cm and u = 5 cm/s. Wind accounts for 29.32 cm
in that **different** hover. A passing regression requires reproducing
the unsafe counterexamples and retaining at least the original allowance.

| k per second |          A m/s² | Wall contact s | Diagonal corner contact s |
| ------------ | --------------: | -------------: | ------------------------: |
| 1            | 1.5, 1.2 or 0.6 |          clear |                     clear |
| 1            |               0 |          1.615 |                     2.050 |
| 3            |             1.5 |          clear |                     clear |
| 3            |             1.2 |          1.585 |                     4.685 |
| 3            |             0.6 |          1.275 |                     1.895 |
| 3            |               0 |          1.190 |                     1.570 |

Run from the DroneKit directory on the shared machine. Without
`BOX_FULL=1` the ordinary reach smoke test uses eight seeds per speed.

```sh
HEAVY_CPUS=4 ~/.cache/drone-scan/bin/compile env BOX_FULL=1 swift test -c release -j 4 -Xswiftc -num-threads -Xswiftc 4 --disable-sandbox --no-parallel --filter box
```
