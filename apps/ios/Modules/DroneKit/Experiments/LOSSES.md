# Loss of camera position in simulation

These are assumed stress cases, without hardware, a tracker or complete flights.
Run from DroneKit with `~/.cache/drone-scan/bin/compile timeout 285 python3 Experiments/losses.py`.
All policies replay the same 2,000 draws (seed 20261231). Each row below counts
airborne wall contacts first, then overlaps at ground contact. Outside is the
maximum hull incursion in metres past a ranch edge. Mean includes the zeros.

| After budget | Air | Occupied touchdown | Exits | Mean m | Worst m | Mean wait s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| LAND immediately | 125 | 381 | 52 | 0.010 | 1.29 | 0.00 |
| Wait for reserve | 867 | 0 | 199 | 2.388 | 112.97 | 210.83 |
| Search for 3 s then LAND | 219 | 244 | 105 | 0.034 | 2.48 | 3.00 |
| Ask until sustained drift or reserve | 152 | 104 | 66 | 0.036 | 14.00 | 74.63 |

| Onboard hold | Trials | Air, immediate / reserve / search / drift | Occupied, same order |
| --- | ---: | --- | --- |
| Working | 668 | 0 / 0 / 0 / 0 | 248 / 0 / 220 / 5 |
| Weak | 666 | 31 / 425 / 74 / 52 | 108 / 0 / 24 / 83 |
| Lost | 666 | 94 / 442 / 145 / 100 | 25 / 0 / 0 / 16 |

## Assumptions fixed before running

- Cycle room, corner and ranch edge, working/weak/lost hold, and k of 1 or 3 per
  second. Start stationary in a constant draught of 0.1–0.45 m/s at a random
  heading. Integrate v′ = k(U − v), subtracting 100%, 50% or 0% of kU after
  0.35 s. Keep the same drift during 0.25 s actuation and 0.35 m/s descent
  from 0.8–1.8 m. Reserve arrives 30–400 s after loss.
- Model the horizontal slice of the clearance budget at 20 Hz, with 0.207 m
  hull, 0.08 m margin, 0.03 m initial error, rounded speeds and a 0.45 m/s
  future gust. Use the nearest wall or edge. Apply an extra three seconds
  after expiry in the middle case for a small tilt and 0.2 rad/s turn.
  All outages persist. Give no credit for finding features, human response
  or intervention by aircraft sensors. The search assumes centred yaw.
- In two draws in five, a pet (0.20 m radius) or person (0.35 m) arrives at
  expiry, stays under that point for 2–30 s, then leaves. No later arrivals.
  This favours waiting. The zero in that row cannot predict safety near people.
  Overlap at touchdown misses side impacts with people and the effect of height.
- The fourth row requires a reported horizontal speed of at least 0.09 m/s
  for one continuous second before acting at or after expiry. The simple
  simulator supplies perfect timing and a constant wind direction. The guard
  also checks direction, sample gaps and whether it has refused movement.
  Real telemetry, vertical clearance, other drift laws and partial recovery
  could all change the ranking.

## Recommendation for review

Keep asking while the aircraft can hold. Permit the separate failed-hold exception
in simulation when there is persistent movement and insufficient proved room.
It trades more airborne contacts than immediate LAND for fewer occupied touchdowns.
It can still land on someone. Small unreported drifts can escape the area and a
close wall can be reached before the first second of proof. There is no demonstrated
safe policy for loss of both localization and station keeping. **Keep the pad clear.**

## End-of-flight decisions

All times are guard clock assumptions. A tick can overshoot by one sampling interval.
Hard reserve is the larger of 15 s and 20% of profile endurance. Time to reserve can
only decrease. It preempts every hold, including Stop, reentry and lost position.
Ordinary LAND needs a tracked camera and pad evidence as defined in
[CONTRACT](../../../../../docs/drone/BENCH.md#contract). Missing proof means neutral
sticks and help on a latched landing. A person's **Land here** is a single press.
No rule here overrides a protective confirmation on the basis of bottom sensing.

| Path | Action and upper bound | Evidence or authority |
| --- | --- | --- |
| Explorer LAND or done | Revocable until proved. One 3 s lateral look, one 1 s steep look, no restart from flicker. | Full proof and room to brake, inside confirmed area |
| No route | Stop translation. Search in place at up to 0.04 rad/s until a route or return threshold. | Both yaw histories, stationary sweep, two speed sources |
| Battery threshold | Recheck the proved return every tick. Fall back to asking by hard reserve. | Whole route plus inspection and descent priced before reserve |
| Outside | Brake and prove reentry before route refusal or explorer LAND. If trapped ask by reserve. | Independent fresh reports, checked inward path. Only recovery may request a proved landing when trapped. |
| Stop | Latch immediately and stay neutral. Ask by reserve. | Ordinary pad evidence or independent emergency |
| Person Land, seeking | Only a proved diversion while affordable. Otherwise ask by reserve. | Current shaft at diversion target, ordinary pad proof for LAND |
| Locked, timeout, bad wish | Neutral. Lock immediately, takeoff timeout at 8 s, bad planner input after 2 s. Ask by reserve. | Ordinary pad evidence |
| Camera lost, readings live | Level, neutral, ask on expiry. Resume after 0.2 s stable fixes. | Last proved clearance, confirmed area, rounded speed, new draught and pose error |
| Failed neutral hold, optional | After ≥1 s continuous movement at ≥0.09 m/s within 45° of initial direction, ordinary LAND, including unproved. | Reports ≤0.2 s apart. Camera budget exhausted or projected descent no longer fits. Flag driftEmergency. |
| Dead readings or lost radio | LAND after 2 s of invalid readings. Motion freshness remains 0.5 s. | Independent emergency, even unproved |
| App silent | Neutral after 0.25 s, LAND at 3 s even after Stop. Nobody can press any more. | Independent emergency, even unproved |
| Aircraft demand, unattended flight, hard reserve | LAND immediately, retry at most once per second without progress. | Independent emergency, even unproved |
| Land here | Act on the press, including protected confirmation or override after acknowledgement. | Person accepts site |
| Protected confirmation | Require fresh request ≤0.5 s and prior acknowledgement. | Current proof, bounded 4 s low confirmation or person |
| Stalled descent | After acknowledgement and 3 s continuous stall, override only with current proof. | Eligible profile, stationary, no pending confirmation |
| Ground | Finish after ≥3 independent reports over ≥0.5 s and plausible descent. | Grounded, motors off, low height and speed |

The separate drift exception is **an unverified LAND authority**. Without that commit,
a camera-only outage never forces LAND. Neither variant promises that the aircraft
can remain inside the area when station keeping has failed.
