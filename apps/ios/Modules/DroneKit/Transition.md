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

## Decision

The experimental change of direction admitted zero of the 553 refusals.
Keep the angle check for both velocities, plus an independent conflict
refusal for incompatible speeds. See revision `89d383b25` for the experiment.

## Clearance while crossing

Use the older receipt for age. Camera error covers the capture pose. Charge
wind and wash separately for the 85 ms exposure-to-receipt interval. The
outdoor envelope still reserves 350 ms after the decision through neutral
plus braking time. At 0.5 m/s the assumed 0.9 m/s² stress brake reserves
139 ms more than the nominal 1.2 m/s². The Neo sender now expires moving
input at 150 ms. Delivery within another 100 ms remains an assumption.

The map may implement `AirflowSpace` to distinguish a continuous barrier
from unknown air. Without it, only a fully observed free halo qualifies
for a diagnostic hover estimate. `windAllowance` cannot buy movement.
The guard always includes the profile wind and the separate
`rotorWashAllowance` in the finite sweep.

The [sustained draught check](Draught.md) rules out exposed passages.
The reach proof at revision `89d383b25` ends at the brake checkpoint.
It cannot justify a correction if a residual persists beyond that point.
A vehicle already drifting into danger may need human intervention even
when a wish points away from the wall. The direction veto still applies.
