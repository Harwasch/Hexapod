# Before a drone may fly by itself

Each model passes these in order, with a person beside it and guards on. Keys are the values of
`DroneProfile.proven`. Autonomy stays locked while any is missing.

| Key         | Test                                                                                              | Pass                                                     |
| ----------- | ------------------------------------------------------------------------------------------------- | -------------------------------------------------------- |
| `link`      | Propellers still. Live video and telemetry for 10 minutes while the preview goes over mobile data | No drop, picture delay measured                          |
| `land`      | 20 take-offs, hovers and landings                                                                 | All obeyed, or recovered by the guard                    |
| `link-loss` | Empty or netted room. Close the app, then cut the Wi-Fi, in a low hover                           | What it does is written down, and it ends on the ground  |
| `lens`      | Calibration board, live video and full-quality recording                                          | Below 1 px error at live size                            |
| `sticks`    | Short steps on every axis, measured with a tape                                                   | Speed per stick known within 15%, stop distance known    |
| `ring`      | Optional. Distance ring against a wall at 0.5 to 5 m, then glass and dark cloth                   | Units known, or the ring stays unused                    |
| `files`     | Record at full quality in flight, bring the file off, match it to the flight log                  | Within one frame                                         |
| `track`     | Spin scan, then a marked loop for 3 minutes                                                       | Within 20 cm, and it stops when unsure                   |
| `room`      | One room by itself                                                                                | 90% seen from two angles, no contact, five runs in a row |

## Added for open air

Needed before a flight by itself leaves a roof. Same rule: a person beside it, one at a time.

| Key        | Test                                                                                  | Pass                                                         |
| ---------- | ------------------------------------------------------------------------------------- | ------------------------------------------------------------ |
| `open-air` | Empty field, calm. Climb, cross and return over 50 m, then again in a light wind      | Stays inside the outline, lands within 1 m                   |
| `gps`      | The same loop with GPS against tape marks                                             | Its stated error covers the true one                         |
| `slope`    | Land on measured slopes and refuse the ones that are too steep                        | No tip-over, every refusal clear                             |
| `wires`    | A slack rope between two poles, several colours and backgrounds, flown by hand nearby | Written down at what distance each is seen, or that it isn't |
| `sections` | Two launch spots, one scan                                                            | The two parts line up within 20 cm                           |

## Required evidence for `link-loss`

Repeat independently during climb, translation, protected hover and landing confirmation. Test
backgrounding with the phone's bounded execution time exhausted, suspension before a send completes,
forced process death, radio silence, network change and restart. Record the last submitted stick,
peak drift, time to neutral, time to touchdown and any need for intervention. Test recovery with
the original aircraft and refusal of a second aircraft. Require a safe autonomous stop and touchdown
even when the phone never runs again. A running three-second watchdog provides no such guarantee.
The phone must request bounded background time immediately for Stop and recovery.

The connected socket, checksums, sequence history, service identifier and exclusive local owner
cannot authenticate a peer or exclude a second controller. A peer able to impersonate the aircraft
can forge consistent fresh reports, including sustained false touchdown. Verify aircraft identity,
exclusive control, replay resistance and safe behavior under conflicting valid reports independently
before crediting this key. Leave the key absent if trust or firmware behavior cannot be established.

For `sticks`, record conservative braking and maximum take-off excursion in addition to full-scale
speeds. For `land`, distinguish ordinary acceptance, a current confirmation request and a protected
hover. Verify that obstruction beneath the entire footprint prevents an unattended override.

## Doorway evidence

These are proposed measurements under existing keys. **All locks stay in force.**
Use a protected range, guards installed, manual supervision and virtual jambs
before any physical opening. Survey both jambs. Synchronise calibrated external
motion capture, video exposure, packet times and stick logs. Include instrument
error in each worst result. Use independent validation runs at high and low charge.

Counts below are proposed minima per condition and direction at each of
0.1, 0.2 and 0.3 m/s where applicable. Widths are [one change at a time](DOORS.md#what-could-change)
at 0.1 m/s, for analysis only. A sample maximum alone cannot prove a bound.

| Existing key                    | Measure on the installed Neo 2                                                                                                                                                                                                       | Result needed for the stated width                                                                                                                                                                                                                                           |
| ------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `room`, `sticks`                | Power isolated, measure tip sweep and guards about the tracked origin after 10 refits. Film flex, roll and yaw in 30 interrupted passes with crossflow.                                                                              | Half width, length and height ≤9.05, 8.85 and 3.20 cm give 157 cm. Prove both lateral extremes ≤10.5 cm throughout the allowed attitudes for 152 cm instead.                                                                                                                 |
| `lens`, `track`                 | 30 approaches each in bright, dim and backlit scenes. Compare signed distances to both jambs with truth. Lose one edge, then both, through rear clearance.                                                                           | Across-door error including frame location ≤3 cm throughout for 144 cm. Reject a lost reference unless independently covered.                                                                                                                                                |
| `track`, `sticks`               | 30 starts and stops with lateral drift each way, including just below and above 5 cm/s. Compare fused speed with truth at matching times, including stale and rounded packets.                                                       | Validated total speed error ≤5 cm/s for 148 cm. Keep the larger allowance on disagreement.                                                                                                                                                                                   |
| `sticks`                        | 30 stops after turns each way. Measure heading against the door normal from exposure through rest, including yaw after neutral.                                                                                                      | Total angle ≤0.05 rad for 169 cm. Verify the hull separately.                                                                                                                                                                                                                |
| `link`, `link-loss`, `sticks`   | 30 interruptions each by Stop, lost video, app suspension and radio loss. Measure exposure to decision, decision to physical neutral, deceleration and peak travel.                                                                  | Require b ≥1.2 m/s² and stops within 4.657, 10.147 and 16.470 cm. A proved 250 ms total after decision gives 156 cm and a 3.657 cm stop at 0.1. Requires a shorter sender deadline. Independently account for exposure lag and prove the two ages coincide for 160 cm alone. |
| `open-air`, `link-loss`, `room` | 30 sustained 45 cm/s crossflows per onset before, inside and beyond the frame. Compare air at the hover point and opening with calibrated probes. Measure drift, wash and recovery through rest or touchdown with late or lost hold. | **No reduction** from a calm approach. Reject any contact, buffer breach or unbounded drift.                                                                                                                                                                                 |

Keep the wall and corner attack in `DroneKit/Tests/DroneSimulatedTests/BoxTests.swift`
lines 348–421. Replay k = 1 and 3, 150 ms old pictures, doubled reaction,
halved brake and absent hold against every proposed reduction. Use simulation
for failure cases unsafe to stage. The test reproduces contacts today.
An 85 cm candidate needs every target together, a bounded response even on
hold loss and a fresh full-sweep check. No row unlocks flight.

### Below 85 cm

These extend the same keys and keep every lock. Use the setup above.
For each case run 30 independent repeats per direction, light and charge
condition at each proposed speed, including 0.10, 0.11, 0.20, 0.21, 0.22
and 0.30 m/s. Test the claimed width and one cm less with virtual walls.
Require refusal before entry whenever coverage or a bound fails.

- **A, `lens`, `track`, `room`.** Survey both faces, protrusions and far
  references independently. Measure lens offset, last simultaneous view,
  rear reach (target ≤10.5 cm), time to clear and worst error in each
  inferred gap until rear and buffer clear or the aircraft stops. Vary
  frame depth, blank and textured walls, pitch, sideways views, feature
  loss and false matches. Compare paired edges, one edge plus stored
  width and the far references against the same external truth.
- **A, `track`, `sticks`, `link`.** Log exposure, pose and radio clocks,
  handover gaps, changing bias, lateral acceleration, speed and yaw
  through rest. Inject stale frames, rounded zero and sudden flow.
  Require ≤1.5 cm per gap including handover, ≤3 cm/s total speed error,
  ≤0.02 rad total heading error and ≤74 ms age with no missing delay.
  These plus the earlier hull and timing targets give **80 cm at 0.10**
  in the [width calculation](DOORS.md#first-passing-whole-centimetre).
- **B, `room`, `open-air`, `link-loss`.** Pair identical calm approaches
  and closure reports with flow changes hidden from the aircraft.
  Include heating cycles, far openings and wash with different reveals.
  Measure peak additional lateral travel against matched still-air runs,
  including instrument and initial-state error. Also check absolute
  clearance through recovery or touchdown. At 0.10 on the earlier
  targets, 30 or 20 cm/s would require ≤30T or ≤20T cm respectively
  (T = 0.324 + 0.1/1.2 s) plus a proved bound on future conditions.
  Both fail the lasting test.
  **Keep ≥45 cm/s.**
- **C, `sticks`, `link-loss`.** Interrupt at entrance, middle and exit.
  Measure minimum net forward deceleration while holding sideways against flow,
  including tilt and loss of video or control. For **76 cm at 0.10**
  require all A targets, ≥2.4 m/s², a forward stop within
  100(0.1 × 0.324 + 0.01/4.8) cm and the full buffer on both sides.
  Replay half authority and total hold loss.
  Never count the same thrust twice. Both proposed widths still fail
  the required fault cases. Keep the stop rule.
