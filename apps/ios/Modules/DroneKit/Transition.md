# Direction changes in FlightGuard

## Before changing the guard

F’s original simulated home flight used the real DroneTracker and 836 pictures.
There were 553 locked refusals. In first-failure order the counts from
`refusals/original/home/refusals.md` were as follows.

| First check                 | Refusals |
| --------------------------- | -------: |
| No proved air               |        3 |
| Clearance against error     |       14 |
| Visual braking              |       12 |
| Visual direction            |      396 |
| Flight controller direction |      119 |
| Waiting after loss          |        9 |

Among the direction refusals, 57 pictures had no heading satisfying both
cones. That count measures incompatible **directions**. The velocity vectors
can still agree within error. These are single decisions with the original
history. They say nothing about coverage after changing a command.

## What the angle check protects

- With fast transverse motion, a shared acceleration budget can make lateral
  braking slower while the aircraft accelerates forward. Two clear stop rays
  can miss an occupied inside corner. The independent cross-track stopping
  distance assumes the full brake is available on that axis.
- On a reversal the cross product is zero. The lagged actuator can still drive
  past the measured stop before the reverse command takes effect.
- A biased, stuck or delayed sensor can place that corner on the wrong side.
  Agreement of angles misses a magnitude error. Near hover the angle of a
  small noisy vector becomes unstable. Check the vector residual in m/s and
  retain both readings. A camera estimate may already contain controller data,
  so agreement cannot justify shrinking either error.
- During yaw, the old body command rotates. A yaw-safe box covers the body
  but says nothing about how far its centre can move. Wind acts throughout
  reaction and braking, even with zero requested translation.
- A narrow corridor, an exclusion corner, the edge of an allowed area and
  the ceiling all need the same continuous proof, including the initial box.
  No new authority follows from a clear endpoint or an unobstructed centre ray.
- A stale picture cannot support the proof. The existing freshness, tracking,
  pose continuity, independent displacement and reacquisition checks come first.
  A common bias outside the assumed error bounds cannot be ruled out by geometry.

## Sufficient condition for one translation

This exception is for the level simulated plant only. All constants below are
**simulation assumptions**, including the adverse test cases. Their hardware
measurements are outstanding under `transition` in `docs/drone/BENCH.md`.
Passing that key still cannot select this exception on a real aircraft.

All previous sweep, stop, confidence, time, battery and mission checks must pass.
Require a camera pose with both rates. Refuse vector disagreement greater than
three reported camera speed sigmas, even for parallel motion. The simulated FC
samples exact body speed. For the sweep, additionally reserve a 0.03 m/s FC bias
in any direction. Sensor skew never increases the agreement tolerance.

Only exploration and return translations up to 0.5 m/s with both indicated
speeds at most 0.5 m/s can qualify. The existing small yaw correction up to
0.1 rad/s can accompany either. Retain brake-first for larger yaw, GPS, takeoff,
diversions, reentry and unsupported profiles. After any guard-issued translation
over 0.60 m/s, retain it for the rest of the sortie. A single hover sample
cannot clear actuator memory. The guard must be the only writer from launch.

### Reachable set and emergency stops

Let V be 0.60 m/s, including automatic climb and all previous input.
The simulated stick filter starts at zero. At integration steps up to 10 ms
its 75 ms response and the velocity filter's 160 ms response are convex
combinations. Rotation preserves norm. The undisturbed component therefore
stays inside the V ball, including during acceleration. The proof allows
instantaneous acceleration anywhere in that ball. This includes the simulated
acceleration limit of twice V divided by 160 ms and slower changes of direction.
No heading or component gets its own independent braking budget.

Let A be the older receipt age plus 85 ms for exposure delay, covering the
40 ms FC delay too. Let E be three times the larger of the stated visual
velocity sigma and 0.01 m/s, **plus** the FC bias reserve. Let W be 0.45 m/s,
the combined residual disturbance budget, including wind, gust and noise.

1. Enclose the starting centre by three times the larger of 1 cm and the
   stated position sigma, plus E × A. Retain the height discrepancy vertically.
2. Count A, 100 ms delivery and 250 ms stick lifetime as powered flight. For
   camera loss at any point in that interval, reserve a further full 350 ms
   before emergency braking. Thus P = A + 0.70 s bounds total powered time.
   Every renewal is another guard decision.
3. Stress the 1.2 m/s² profile brake with only 0.9 m/s². Allow T = V / 0.9 s
   to brake. The remaining nominal path length is at most V × T / 2 = 0.20 m.
   The simulated neutral response also fits. Summing each first-order
   recurrence after neutral bounds the total residual path by
   V × (0.075 + 0.160) = 0.141 m even with arbitrary yaw. Take the larger bound.
4. Add V × P, the braking path and **(W + E) × (P + T)** to the starting
   radius. This sums worst errors and gust in the same direction for the
   entire maneuver. For every prefix the triangle inequality gives the
   same bound or smaller, including a stop initiated at that prefix.
5. Add the yaw-enclosing body and the unchanged 8 cm buffer. Require the
   whole resulting box to clear the independent ceiling and confirmed mission
   (including tie, parcel, area errors, exclusions and height). For the map,
   additionally keep the centre at least 47 cm from obstacles so the
   simulator's proximity force cannot turn on. A 1 mm horizontal probe must
   certify that entire starting volume. This avoids the launch shaft exception.

The guarantee ends at the emergency stopping horizon. A persistent disturbance
afterwards requires fresh supervision. It assumes sound unchanged map evidence,
bounded errors, and a functioning deadman. A moving obstacle, shared sensor
failure outside the bounds or stuck motor is outside this proof. A frozen or
late speed indication is different from a stuck actuator.

## Repeat the check

Run through the shared compile queue with the DroneKit Swift package and
`--filter interruptedDirectionChangesStayInsideEveryLimit`. The deterministic
seed is `0xA6_FC_2026`. Set `DRONE_CLOSEST` to a writable TSV path to save the
20 smallest remaining distances. Modes 0–4 mean stuck visual rate, stuck FC
rate, delayed measurement, FC bias and matching readings. For the separate
read-only home check set `DRONE_HOME_TRACE` to F’s original `home/trace.jsonl`
and select `originalRealTrackerHome`.

The simulated stress test generated 160,000 samples and selected 159,825 that
the old angle rule vetoed. Of these, 133,192 were within 10 cm on either side
of refusal. The guard accepted 115,421, including 88,788 near a limit. No
contact or exit was observed. These are conditional test frequencies. They
do not estimate a flight acceptance rate or coverage.

| Simulated translation     | Accepted | Minimum remaining beyond the 8 cm buffer (mm) |
| ------------------------- | -------: | --------------------------------------------: |
| Explore lateral           |    9,300 |                                        0.0229 |
| Explore lateral with yaw  |    9,416 |                                        0.2109 |
| Explore reversal          |   19,164 |                                        0.0340 |
| Explore reversal with yaw |   19,464 |                                        0.0382 |
| Return lateral            |    9,426 |                                        0.1856 |
| Return lateral with yaw   |    9,394 |                                        0.0159 |
| Return reversal           |   19,601 |                                        0.0360 |
| Return reversal with yaw  |   19,656 |                                        0.0207 |

A reversal has a negative projection on at least one rate. Yaw means the
existing small correction. Gimbal pitch cannot affect the translation proof.
Minima are rounded down. These distances include the adversarial remaining
stop from every point. They are mathematical reserves in synthetic geometry,
not instrument precision.

## Effect on F’s original home trace

**Simulated flight, real DroneTracker.** Zero of 553 refusals changed to
permissions, including zero of 396 visual and zero of 119 FC direction
refusals. The 38 other rows have no new path to permission. Of the 515
direction rows, two request turns at speed. Even granting a slow command
history, the remaining 513 would need air below the surveyed floor. The
smallest shortfall was 1.075 m. F's trace lacks the larger queries, but
the floor alone rules them out. This is a per-row veto check with original
inputs, not a rerun of a changed flight.

The all-direction bound deliberately charges the entire previous input,
gust and stop vertically too. A slower wish alone cannot remove that cost.
To permit tighter indoor maneuvers would require evidence for a smaller
vertical reachable set, for example independently timestamped altitude and
vertical rate, measured vertical actuator lag, and a bound on vertical
cross-coupling during horizontal braking. A longer spin can improve registration
but cannot move the floor. No coverage improvement has been demonstrated.
