# Proposal: come down steered, send LAND only near the ground

Simulation and sums only. Nothing is built. Question: LAND from 1.2 m cannot be steered and is counted
as 6.3 s. Could the guard fly down with normal, checked stick commands and send LAND only at 0.5 or 0.3 m?

**Answer: not yet.** The aircraft would really end 25 to 35 cm nearer in a steady draught, but the guard can hardly prove
any of it. Measuring how fast LAND really starts and sinks gains more, with no new behaviour.

## 1. Room

Furthest way off in cm at 12 cm/s, room 131. _Real_: if the camera is right. _Guard_: what it must
count, because its own unproved steering may have moved it. LAND counts 1.5 s, then 0.25 m/s (both
assumed). 9 cm is how loosely a hold sits. Gusts: 36 cm/s for 0.65 s every two seconds.

| Draught from lift-off, check at 1.2 m | Steady real | Steady guard | Gusts real | Gusts guard |
| ------------------------------------- | ----------: | -----------: | ---------: | ----------: |
| Today, LAND at 1.2 m                  |         115 |          115 |        233 |         233 |
| Steered to 0.5 m at 0.25 m/s          |          91 |          124 |        191 |         242 |
| Steered to 0.3 m at 0.25 m/s          |          81 |          124 |        191 |         242 |
| Steered to 0.5 m at 0.5 m/s           |          91 |          107 |        182 |         208 |
| Steered to 0.3 m at 0.5 m/s           |          81 |          103 |        159 |         197 |

Largest draught that fits by the guard's count: today 13 cm/s steady and 1 with gusts. Steered to 0.5 m
it is 12 and 0 at 0.25 m/s, 14 and 2 at 0.5 m/s. Steered to 0.3 m at 0.5 m/s it is 15 and 3.

Why so little: steering against 12 cm/s costs the allowance 12 cm for every second, as much as drifting.
The 50 cm last 4.2 s at 12 cm/s steady and about 2 s with gusts. At 0.25 m/s, with gusts, they are spent
at about 0.7 m, and LAND starts there. Anything spent in the hover before is missing. Only place proofs
give it back, and no result may hang on them.

For comparison, LAND as the simulator flies it (2.9 s from 1.2 m) needs 80 cm steady and 174 with gusts.
It would hold 19 and 5 cm/s. That is the better gain, and only `land-start` and `land-speed` can show it.

## 2. Does the camera still see enough?

119 simulated landings with the real tracker (draught runs of `codex/feat-drone-f`, both guards). These
were unsteered, with a level camera. A tilted camera and a real floor are not tested.

Time with a position: 78% at 1.0 to 1.2 m, 67% at 0.5 to 0.6 m, 63% at 0.3 to 0.4 m, 53% below 0.15 m.
No gap above 0.5 s: 82 of 119 down to 0.5 m, 77 of 119 down to 0.3 m. So about a third would lose the
place on the way. In the climb the position was there all the time.

**"Never worse than today when it is lost halfway" is refuted as the guard works now.** Losing the place
at height h leaves the wait, 1.5 s, and h / 0.25. Together with the time already spent that is today's
time plus the wait. By the guard's count it is always worse by the draught times the wait: at 12 cm/s
6 cm for 0.5 s, 24 cm for 2 s. Really it is worse if the loss comes sooner after the start than the wait
lasts: lost at 1.0 m with 2 s wait, 90 cm instead of 76. With LAND on the first missing picture it is equal
or better in every sum (76 and 76 by count, 66 or less really), apart from the age of that picture.

## 3. What DJI publishes

- [Neo 2 manual v1.2, Chinese](https://dl.djicdn.com/downloads/DJI_Neo_2/UM/20260427/DJI_Neo_2_User_Manual_v1.2_zh_cn.pdf)
  (our translation). Page 60: without satellites, its own visual positioning works best from 0.5 to 10 m and may
  get worse outside. So 0.3 m is outside, and 0.5 m is the edge.
- Page 62: pulling the stick down near the ground lands it if the ground looks fit, otherwise it hovers
  "at a certain height", and lands without avoidance if the stick is held. That height is not stated. So our
  own descent command may become a landing before we send LAND.
- Page 59, landing at the end of a return: unfit ground makes it hover, and if it cannot tell it asks at 0.3 m.
- Page 35: automatic landing can be left on the way down. Whether the sticks move it sideways is not said.
- Page 56: the forced descent on a nearly empty battery cannot be cancelled, but sideways control works.
- [Mobile SDK](https://developer.dji.com/api-reference/ios-api/Components/FlightController/DJIFlightController.html),
  other models: it pauses below 0.3 m for a confirmation. Nothing found on sticks during landing.

Unknown for a Neo 2 through our link: all of it, and above all the height where a descent turns into a landing.
Bench keys `low-steer` and `land-stop` ask for it.

## 4. What stays

- A landing that DJI started (battery, no-fly zone, lost link) is never cancelled, delayed or steered against.
  The steered descent ends the moment the aircraft reports landing.
- The person's "Clear to land?" comes before the steered descent, not before LAND. Flying down is landing.
- No position, something seen below, or the allowance spent: LAND or hold exactly as today.
- `blindLimit` stays 0.5 m, the room 131 cm, the claim 12 cm/s steady without gusts.

## Recommendation

1. Measure `land-start`, `land-speed` and `draught` first. They may settle it alone.
2. Then decide on 0.5 m, not 0.3 m, with LAND on the first missing picture, and only if `low-steer` passes.
