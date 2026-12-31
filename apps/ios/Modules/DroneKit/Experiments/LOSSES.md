# Loss of camera position in simulation

## Deadline for losing the camera on the joined guard

I recommend **five seconds after the proved hold first fails**, shortened by
a net-motion alarm, the hard reserve, loss of supervision or an aircraft
demand. No separate fence trigger. A single fix cannot restart this clock.
The old sustained-speed rule below is retained here only as historical evidence.

| Extra seconds | Exits | Wall contacts | Person 2/5 | Person 1/20 | Person 1/50 | Worst outside m | Longest travel m | Recovered if transient |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 1.58 | 2.76 | 164.15 | 20.52 | 8.21 | 1.43 | 2.78 | 0.00 |
| 5 | 2.21 | 4.01 | 186.06 | 23.26 | 9.30 | 2.08 | 3.04 | 958.24 |
| 10 | 2.57 | 4.53 | 201.91 | 25.24 | 10.10 | 2.08 | 3.04 | 958.24 |
| 20 | 2.85 | 5.26 | 245.91 | 30.74 | 12.30 | 2.08 | 3.04 | 958.24 |
| 30 | 2.91 | 5.57 | 281.54 | 35.19 | 14.08 | 2.08 | 3.04 | 958.24 |

Run `python3 Experiments/deadlines.py` from DroneKit. The first five outcome
columns are expected counts per 1,000 permanent losses. Distances are sample
maxima, **not bounds**. The last column is a separate sensitivity test per
1,000 temporary losses. Give the camera a fix at 2 s followed by 0.5 s of stable
fixes. Count a recovery only if still inside, clear and without a LAND by 2.5 s.
Give no credit for the rest of that flight. No assumed frequency of temporary
losses enters the other columns.

For permanent losses immediate descent wins every compared rate. It pre-empts
all recoveries in the transient case. Five seconds is the shortest positive
option and buys all the recoveries seen here. Against zero, it costs 0.63 exits,
1.25 contacts and 2.74 extra person overlaps per 1,000 permanent losses at 1/20.
Longer waits increase each rate. A different arrival distribution or more
temporary faults could change the choice.

Assumed simulation with 2,000 paired draws, equally cycling room, corner,
ranch edge, working/weak/lost hold and k of 1 or 3 per second. Weight the
hold groups 95/4/1 percent. Use the earlier geometry, first-order response,
0.35 s cancellation delay, 0.25 s descent delay and 0.35 m/s descent below.
Draught is uniform 0.03–0.45 m/s at random heading, persisting through
touchdown. The 20 Hz speed measurements have a common ±9% gain error,
a phase-shifted sinusoid up to 0.025 m/s per axis, uniform ±0.015 noise and
0.1 m/s rounding, including zero. Sum signed readings on each horizontal
axis over two seconds. Require an average outside ±0.09 m/s on at least
one axis to distinguish motion from zero. A sub-bin drift can still be
indistinguishable from rest. The deadline covers this case. The model has
no radio gaps, vertical draught, rotation, altitude correction or prior
command. Its expanding sphere includes the floor and closest edge.
Real map and mission checks may exhaust the guard budget sooner.

Given a visitor, arrival is uniform from 30 s before to 60 s after loss,
independent of policy. The person sits for 120 s at the aircraft's horizontal
location on arrival (the starting point before loss). Count a 0.35 m person
plus the 0.207 m hull at touchdown, excluding earlier wall contacts. Multiply
that conditional risk by the three stated presence probabilities. This
deliberately tests a person directly beneath the flight, not random occupancy
of an entire room. No real aircraft, human detection or contact probabilities
are validated here.

## Earlier comparison before the joined guard

**The fence trigger cuts the worst observed excursion from 14.00 to 1.29 m,
but increases landings on people for every stay duration tested.** Across the same
2,000 outages it prevented 14 exits and added 49, 39 and 10 person overlaps for
short, two-minute and permanent stays. It added 48, 45 and 6 pet overlaps. It
prevented no overlaps and made no difference to airborne wall contacts.

Keep the sustained drift exception separate for review. I recommend against
adding a blind LAND solely because the possible position crosses the fence.
The bound can expire over a stationary visitor even with working hold.
The exception in 494b258d9 also permits an unverified landing and cannot
guarantee containment. Neither policy resolves the case of a person who
stays under a working hover until reserve. **Keep the pad clear.**

## What was compared

These are paired, assumed stress cases, independent of the real tracker and the
[full harness gate](GATE.md). From DroneKit run

```bash
source ~/hw-tools/swift/env.sh
~/.cache/drone-scan/bin/compile timeout -k 5 285 python3 Experiments/losses.py
```

Every policy replays the same 2,000 loss events (seed 20261231). Use the same
arrival and location in all three occupancy scenarios. A sitting person or
sleeping pet stays fixed under the aircraft's position at budget expiry for
**2–30 s / 120 s / forever**, in that order in every person and pet cell.
Each column counts overlaps at touchdown across **all** losses in its group.
These are alternative stays, so do not add them together. A prior wall contact
ends a run without a touchdown. Count exits only on the ranch. Mean excursion
includes zeroes. Worst excursion is the largest observed hull overrun in metres.
Wait is the mean time from budget expiry to the LAND request, excluding descent.

- **Immediate** requests LAND at the first tick when the horizontal drift bound
  reaches the nearest wall or permission edge.
- **Reserve** waits for hard reserve.
- **Search** allows three more seconds of tilt and slow yaw, capped by reserve.
- **Drift** waits for one continuous second of reported motion and exhausted
  clearance, or reserve. This is the sustained drift experiment for 494b258d9.
- **Drift + fence** adds LAND at the first possible permission-edge crossing.
  Only the ranch has a separate confirmed edge in these draws. Indoors the
  clearance limit is a wall. If every wall also marks a permission edge, the
  proposed trigger gives the Immediate row instead.

## Paired counts by hold

Working hold has 668 draws, weak and lost have 666 each. The all rows are the
original stress mix. The split is deliberately close to even to expose failures.

| Policy | Hold | Air | Person | Pet | Exits | Mean m | Worst m | Wait s |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Immediate | working | 0 | 114/123/123 | 134/148/148 | 0 | 0.000 | 0.00 | 0.00 |
| Immediate | weak | 31 | 74/80/80 | 34/35/35 | 11 | 0.004 | 0.47 | 0.00 |
| Immediate | lost | 94 | 19/20/20 | 6/6/6 | 41 | 0.027 | 1.29 | 0.00 |
| Immediate | all | 125 | 207/223/223 | 174/189/189 | 52 | 0.010 | 1.29 | 0.00 |
| Reserve | working | 0 | 0/28/123 | 0/31/148 | 0 | 0.000 | 0.00 | 216.61 |
| Reserve | weak | 425 | 0/0/0 | 0/0/0 | 100 | 2.629 | 77.79 | 211.95 |
| Reserve | lost | 442 | 0/0/0 | 0/0/0 | 99 | 4.542 | 112.97 | 203.90 |
| Reserve | all | 867 | 0/28/123 | 0/31/148 | 199 | 2.388 | 112.97 | 210.83 |
| Search | working | 0 | 104/123/123 | 116/148/148 | 0 | 0.000 | 0.00 | 3.00 |
| Search | weak | 74 | 20/24/24 | 4/4/4 | 42 | 0.019 | 0.98 | 3.00 |
| Search | lost | 145 | 0/0/0 | 0/0/0 | 63 | 0.083 | 2.48 | 3.00 |
| Search | all | 219 | 124/147/147 | 120/152/152 | 105 | 0.034 | 2.48 | 3.00 |
| Drift | working | 0 | 3/29/123 | 2/33/148 | 0 | 0.000 | 0.00 | 212.40 |
| Drift | weak | 52 | 59/66/66 | 24/25/25 | 20 | 0.073 | 14.00 | 10.77 |
| Drift | lost | 100 | 12/13/13 | 4/4/4 | 46 | 0.036 | 1.57 | 0.30 |
| Drift | all | 152 | 74/108/202 | 30/62/177 | 66 | 0.036 | 14.00 | 74.63 |
| Drift + fence | working | 0 | 41/58/123 | 44/72/148 | 0 | 0.000 | 0.00 | 140.30 |
| Drift + fence | weak | 52 | 64/70/70 | 29/30/30 | 11 | 0.004 | 0.47 | 7.16 |
| Drift + fence | lost | 100 | 18/19/19 | 5/5/5 | 41 | 0.027 | 1.29 | 0.15 |
| Drift + fence | all | 152 | 123/147/212 | 78/107/183 | 52 | 0.010 | 1.29 | 49.29 |

## Expected events per 1,000 losses

For planning, assume **95% working, 4% weak, 1% lost** conditional on losing
camera position. Working hold is the normal case. These shares are assumptions
without field measurements. Also show a more reliable and a more stressed mix.
Each estimate is the sum of each group's event rate times its assumed share,
multiplied by 1,000. Mean distances and waits use the same shares. A maximum
cannot be averaged this way, so the worst observed excursion stays visible.
Values below 0.0005 m round to 0.000 m.

With 95/4/1 hold, the fence trigger raises two-minute person overlaps from
45.40 to 86.97 per 1,000 losses while exits fall from 1.89 to 1.28. With
working hold and permanent visitors, all five policies eventually overlap
the same 123 people and 148 pets. Waiting helps only if the visitor leaves,
the aircraft moves clear or some other intervention occurs.

| Policy | Working / weak / lost % | Air | Person | Pet | Exits | Mean m | Worst m | Wait s |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Immediate | 95/4/1 | 3.27 | 166.86/180.03/180.03 | 192.70/212.67/212.67 | 1.28 | 0.000 | 1.29 | 0.00 |
| Reserve | 95/4/1 | 32.16 | 0.00/39.82/174.93 | 0.00/44.09/210.48 | 7.49 | 0.151 | 112.97 | 216.30 |
| Search | 95/4/1 | 6.62 | 149.11/176.37/176.37 | 165.21/210.72/210.72 | 3.47 | 0.002 | 2.48 | 3.00 |
| Drift | 95/4/1 | 4.62 | 7.99/45.40/179.08 | 4.35/48.49/212.04 | 1.89 | 0.003 | 14.00 | 202.22 |
| Drift + fence | 95/4/1 | 4.62 | 62.42/86.97/179.41 | 64.39/104.27/212.36 | 1.28 | 0.000 | 1.29 | 133.57 |
| Immediate | 99/0.9/0.1 | 0.56 | 169.98/183.40/183.40 | 199.06/219.82/219.82 | 0.21 | 0.000 | 1.29 | 0.00 |
| Reserve | 99/0.9/0.1 | 6.41 | 0.00/41.50/182.29 | 0.00/45.94/219.34 | 1.50 | 0.028 | 112.97 | 216.56 |
| Search | 99/0.9/0.1 | 1.22 | 154.40/182.61/182.61 | 171.97/219.40/219.40 | 0.66 | 0.000 | 2.48 | 3.00 |
| Drift | 99/0.9/0.1 | 0.85 | 5.26/43.89/183.20 | 3.29/49.25/219.69 | 0.34 | 0.001 | 14.00 | 210.38 |
| Drift + fence | 99/0.9/0.1 | 0.85 | 61.66/86.93/183.26 | 65.61/107.12/219.75 | 0.21 | 0.000 | 1.29 | 138.96 |
| Immediate | 80/15/5 | 14.04 | 154.62/166.82/166.82 | 168.59/185.58/185.58 | 5.56 | 0.002 | 1.29 | 0.00 |
| Reserve | 80/15/5 | 128.90 | 0.00/33.53/147.31 | 0.00/37.13/177.25 | 29.95 | 0.622 | 112.97 | 215.28 |
| Search | 80/15/5 | 27.55 | 129.06/152.71/152.71 | 139.82/178.15/178.15 | 14.19 | 0.007 | 2.48 | 3.00 |
| Drift | 80/15/5 | 19.22 | 17.78/50.57/163.15 | 8.10/45.45/183.18 | 7.96 | 0.013 | 14.00 | 171.55 |
| Drift + fence | 80/15/5 | 19.22 | 64.87/86.65/164.50 | 59.60/93.36/184.38 | 5.56 | 0.002 | 1.29 | 113.32 |

## How the hull ended 14 m outside

Trial 1616 (zero-based) starts 1.030 m from the ranch edge at 1.188 m
height. The last fix is at t = 0. The aircraft knows the area, last pose,
uncertainties and rounded readings. It gets no further position, pad proof
or intervention. It cannot observe the following simulated truth directly.
A 0.11955 m/s draught with k = 3/s acts along (0.80148, −0.59802). Weak
hold cancels half the forcing after 0.35 s.

1. The observed X/Z speeds start at (0, 0) m/s. From 0.30 through 1.00 s
   they read (0.1, 0). At 1.05 s they become (0, 0) through reserve. Only
   0.75 s of samples are nonzero. The one-second drift test never fires.
   True speed tends to (0.04791, −0.03575) m/s. Both components fit the zero
   bin even though the horizontal speed is 0.05977 m/s.
2. The peak reading remains charged. The possible radius is 0.317 m plus
   0.73119 m/s times elapsed seconds. At 0.95 s it is 1.012 m. At 1.00 s
   it is 1.048 m, beyond the permission edge. The true hull is still 0.775 m
   inside. A person arrives there and stays 8.827 s in the short case.
3. Immediate and Drift + fence command LAND at 1.00 s. Search commands it
   at 4.00 s. Descent takes another 3.643 s. All three touch down inside
   the area, 0.219 or 0.398 m from the visitor, within the combined 0.557 m
   radius. **All three land on the person in this draw**, even for the
   shortest of the three tested occupancy scenarios.
4. Drift and Reserve remain aloft. The hull first crosses at 17.163 s.
   At 120 s it is 4.927 m outside. Reserve arrives at 305.703 s with
   13.823 m already outside. Touchdown at 309.347 s adds another 0.175 m,
   reaching 13.998 m. Both miss the visitor, even if the visitor stays.

This trace explains why a possible crossing is useful warning information
but cannot prove the pad is empty. It also shows why issuing LAND at the
crossing cannot guarantee containment during descent.

## Simulation assumptions and limits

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
  expiry. No later arrivals. The short-stay case favours waiting.
  Overlap at touchdown misses side impacts with people and the effect of height.
- The Drift policy requires a reported horizontal speed of at least 0.09 m/s
  for one continuous second before acting at or after expiry. The simple
  simulator supplies perfect timing and a constant wind direction. It checks
  both rounded speed axes every 50 ms through trigger or reserve. The guard
  also checks direction, sample gaps and whether it has refused movement.
  Real telemetry, vertical clearance, other drift laws and partial recovery
  could all change the ranking.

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
