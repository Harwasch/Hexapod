# One tour of the confirmed room

Simulation only. The output of the [offline comparison](ROOM-RESULTS.md) is a list of proposed pictures.
Only a separately proved prefix can ever become a flight plan. No change to the real-aircraft lock.

## Choose pictures together

Start with the confirmed scan and flight polygons, parcel, exclusions, height limits, launch and camera.
Tile the floor, walls and ceiling where expected. Fit additional patches to phone depth and update them
from Survey. A shelf can hide a wall. A missing shelf in the spin proves nothing. Keep speculative
surfaces and obstacles separate from Volume. Only the offline judge has the world.

Sample positions at several heights and frusta across the gimbal range. For each visible patch use
Surface's 0.35–5 m range, outward cosine above 0.15, camera bounds and unobstructed ray. Store the first
direction and require at least 15° from it. Weight by area, favour completing pairs, discard redundant
views and rescore in route order. Check Footprint separately at 10 and 2.5 mm/pixel. A yaw alone adds
no baseline. Prefer a picture on a moving leg over stopping for it.

Price translation, yaw and tilt concurrently, including the trip back. First buy views through the
next corridors and across two independent return paths, then minimise time by nearest insertion and
segment reversals that preserve those dependencies. Unknown air is cheap in this estimate. Detour
around hits. Use the same solver on coarser tiles in a hall or pasture, refining near surfaces and
retaining slope, wire exclusions and the original fine proof. A doorway ends the search. Ask
“Scan this room too?” once through the mission flow. Silence leaves it closed. Only a new confirmed
outline starts another plan.

## Admit one reversible leg at a time

1. Before departure prove the takeoff shaft, settled station box above the pad, first brake sweep and
   return to pad approach. Include both measured velocities, pose age, tilt, drift and wind. If the
   box fails, get more phone views or move and reconfirm the pad. Already airborne, request a look
   only within a proved hold. Never shrink the box to escape.
2. Find the first missing cells of the outward **and reverse** swept volumes. Aim through them from here,
   then from a second and third already reachable position. Seek independent crossings (allow 18 cm
   plus both position bounds for a disputed ray). Retiring a warning earns no free vote. Wait for
   Volume itself to reopen the cells. If no such view works, cut that edge and reorder the remainder.
3. At each point, including bends and possible stopping points, prove a continuous reverse sweep back
   along the prefix and a checked polyline to home. Revalidate every tick before issuing a wish.
   Keep a second disjoint route where possible. Price the worse retrace with FlightBudget, approach,
   20 s touchdown, survey allowance and the existing max(15 s, 20%) reserve. Reject a leg before it
   breaks proof or budget. An external closure can still cut both routes. Invalidate immediately,
   hold for checked recovery or landing under FlightGuard. Test by cutting one then both paths
   mid-leg, inflating pose error and crossing the battery boundary by one tick.
4. Sample LandmarkField along both directions and turns. Require established support (12 landmarks
   across six cells), swing the camera back to texture or reject a blind approach. Keep forApproach
   (camera, confidence ≥0.75, bound ≤20 cm), allowsTransit and recovery gates. Use VisualGuidance's
   4% image motion budget including lateral flow, 0.1 rad/s moving yaw cap and tilt step. Replay
   blank walls, delayed pictures and sharp turns. No lock means no new survey leg.

## Interruptions and rollout

- Version every dependency including sight lines, landmarks, return tubes, pad and permissions. A
  changed tile cancels affected legs immediately. Rebuild from remaining patches and actual first
  rays. Discard stale worker replies. Target **250 ms** per phone replan off the control thread.
  On timeout keep only revalidated work or hold/return. Test late replies and a new cabinet across
  the suffix. Measure release wall time from snapshot to route, then repeat on phone before adoption.
- A person report carries position, extent, timestamp and uncertainty. Immediately close the swept
  walking envelope through reaction and stopping, expanded for age, uncertainty and drone clearance.
  Without a reliable motion bound close the affected area. Veto approaches, including returns,
  before the worker runs. Go around or wait. Lost reports never open air. Require new free evidence
  after departure. Test crossing, reversal, stale reports and a vacated corridor before and after rays.
- Return early and land normally. Atomically save mission/frame identity, patch ids, actual rays,
  pending views and launch. Next battery require matching confirmation and fresh localisation,
  rebuild free space and reprove departure. Test interrupted writes, shifted frame, moved furniture
  and union coverage versus uninterrupted replay.
- Compare paired seeds at each step. First compare offline with the true tour. Then shadow Routes.best
  and WidePass lane choice for timing and missed views. Next replace station selection and sweep
  turns in simulation, then wide lane ordering. Keep Routes for proved detours, mapping, guidance,
  BrakeSweep, guard, PadPass and landing. Compare paired surface and footprint per battery, motion,
  refusals, stale time, return margin, contacts and landing error against the preceding step.
  Stop on any lost proof. See the [switched simulation and measured gaps](ROOM-FLIGHT.md) and [detail and guide design](ROOM-DETAIL.md).
