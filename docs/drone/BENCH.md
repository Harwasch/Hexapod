# Before a drone may fly by itself

Each model passes these under supervision with guards on. Keys are the values of
`DroneProfile.proven`. Autonomy stays locked while any required key is missing.
**Withhold `transition` until both [braking](#braking-for-people) and [impact proof](#accidental-contact)
pass.** No real flight near people before both, including manual trials. No empty-room waiver.
The decision covers an accidental walk-in only. Every contact in a flight trial still fails.
Use dummies and synthetic materials only. Never expose a person, child or animal.

**Condition for the first real flights.** Everyone keeps their distance and looks after
themselves (owner, 2027-01-01 17:41 UTC). The app says so once before take-off: "Keep clear."
The assumption adds to the tests below and replaces none of them.

**Condition on the build.** Every program that flies a real drone is built with Swift 6.4.2 or newer,
or proven free of [Swift issue 91639](https://github.com/swiftlang/swift/issues/91639): older compilers
can reserve too little memory for async functions that hold positions and maps, and then overwrite
other memory in silence. 6.4.0 and 6.4.1 lack the repair. Check the compiler Xcode really used.
Exposed on the phone loop `10bcb90d0`, optimised: 23 of 129 async functions in the app, 12 of 72 in
DroneKit, 3 of 10 in DroneExplore, 3 of 3 in DroneTrack. None was too small in the builds measured, but a
change elsewhere can tip one. So every flying build also passes the frame check (`tools/drone/check-frames.sh`).
Quick compiler test, `swiftc -swift-version 6 -parse-as-library -Onone b.swift`; a faulty compiler stops
with "freed pointer was not the last allocation":

```swift
@inline(never) func make() -> (String, SIMD3<Double>) { ("x", SIMD3(1, 2, 3)) }
@inline(never) func use(_ a: (String, SIMD3<Double>)) { precondition(a.1.x == 1) }
@inline(never) func hop(_ a: (String, SIMD3<Double>)) async throws { await Task.yield() }
func keep() async throws { let a = make(); try await hop(a); use(a) }
@main struct Main { static func main() async throws { try await keep(); print("clean") } }
```

| Key          | Test                                                                                              | Pass                                                     |
| ------------ | ------------------------------------------------------------------------------------------------- | -------------------------------------------------------- |
| `link`       | Propellers still. Live video and telemetry for 10 minutes while the preview goes over mobile data | No drop, picture delay measured                          |
| `land`       | 20 take-offs, hovers and landings                                                                 | All obeyed, or recovered by the guard                    |
| `link-loss`  | Empty or netted room. Close the app, then cut the Wi-Fi, in a low hover                           | What it does is written down, and it ends on the ground  |
| `lens`       | Calibration board, live video and full-quality recording                                          | Below 1 px error at live size                            |
| `sticks`     | Short steps on every axis, measured with a tape                                                   | Speed per stick known within 15%, stop distance known    |
| `ring`       | Optional. Distance ring against a wall at 0.5 to 5 m, then glass and dark cloth                   | Units known, or the ring stays unused                    |
| `files`      | Record at full quality in flight, bring the file off, match it to the flight log                  | Within one frame                                         |
| `track`      | Spin scan, then a marked loop for 3 minutes                                                       | Within 20 cm, and it stops when unsure                   |
| `room`       | One room by itself                                                                                | 90% seen from two angles, no contact, five runs in a row |
| `spin-match` | Marked points in one room, in the phone's spin and in the drone's own view                        | Largest distance written down, at most 10 cm             |

## Measure first

The run with worst values decides the order. Each measured value replaces its guess in the assumption
file. Already known to matter: picture delay, stick delay and braking, and how well the aircraft holds
its place during its own take-off (the clear column above the pad depends on it).

**Take-off climb, before anything else in the air.** Netted space, nobody near. 20 automatic take-offs in
still air, then 10 each with a fan giving a measured 10, 20 and 45 cm/s across the pad. Film from the
side and above against floor marks. Write down: sideways way at hover, climb time, whether the aircraft
holds its place by itself in the climb, what its own speed readings say meanwhile, and whether the climb
can be stopped at 0.5 m. Until then the climb counts as drifting with the air.

Every "no contact" number from simulation up to 2027-01-01 was flown with a climb straight up and no
draught during the climb. Quote it with that note.

## Added for open air

Needed before a flight by itself leaves a roof. Supervise from outside the flight space.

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

## Required evidence for `transition`

This key blocks all real autonomy until the following measurements have been reviewed.
The direction veto also applies in simulation. Settle before changing direction.

All numbers here are **assumptions for simulation**, including the stress cases. In an enclosed
test range with independent calibrated motion capture, time-sync exposure, telemetry generation
and arrival, stick submission, actuator response and physical stop. Preserve the raw traces.
Repeat on each axis, diagonals, full reversals and yaw while translating. Include maximum load,
low battery, radio contention, a delayed or frozen speed report and video loss at every phase.

- Verify upper bounds of 85 ms for image receipt, 40 ms for controller sample delay, 100 ms to
  apply a stick and 250 ms to neutral. Measure end-to-end reaction separately, including a stop
  requested during a direction change. Each reaction must fit 350 ms.
- Measure acceleration, overshoot and distance remaining after neutral. Check the full trajectory
  against 75 ms stick and 160 ms velocity response assumptions, including stored motion after
  hover. Verify the 0.60 m/s envelope for slow inputs and automatic climb. Establish at least
  1.2 m/s² equivalent braking from the stopping distance and measure time to rest independently.
  The extra simulation stress at 0.9 m/s² gives no credit here.
- Apply measured gusts in both directions and across the path. Verify residual motion stays
  within 0.45 m/s including disturbances and position hold. Measure obstacle response onset and
  effects in all directions, including multiple surfaces. The simulated onset is 0.47 m.
- Compare both velocity vectors in the same frame with motion capture. Include delay, bias,
  drift and yaw error. Verify the controller error fits 0.03 m/s and the visual velocity and
  position errors fit their respective three-sigma bounds. Check every interrupted path plus its
  remaining stop against the independently surveyed free space, outline and ceiling.

Leave the key absent on an exceedance or missing evidence. Replace unsupported assumptions with
reviewed measured bounds and repeat the tests before considering real direction changes.

### Braking for people

**Unpassed.** [DJI warns about moving people](PEOPLE.md#what-dji-documents).
Test the real, guarded Neo 2 with a human pilot through FlightGuard and our iPhone's
20 Hz Wi-Fi DUML sticks (WLM QoS). Keep the same video load, firmware, mode, guards
and accessories throughout. Verify Brake is active after pairing and each reconnect.
No bypass, disabled protection, autonomous test commands or credit for DJI Fly.
If the locked adapter cannot support a supervised test or expose the evidence, stop here.

**Set up first.** Two operators outside a netted range, one on flight and independent
Stop, one on a soft adult dummy on a guided trolley. One operator only with an automatic
trolley and independent stops. Use hard travel limits and independent aircraft restraint
that cannot let the two touch even on failure. Prove this unpowered. Keep lines slack and
supports outside view. Check with an empty trolley that neither rig nor net triggers braking.

Use calibrated overhead and side views at 120 fps or faster (≤1/120 s per frame), a surveyed floor grid,
a lux meter at the target and a flashing clock shared with the phone and aircraft logs.
Record actual speeds, first line of sight, first sensor event, stick sends and acceptance,
brake onset, phone alert, neutral, time and travel to rest, closest guard-to-target gap,
drift through hold and landing. Include clock, position and speed error against every limit.

**Freeze limits before counting.** Practise slowly with the dummy, then at test speeds.
Measure worst stop time, travel and drift by speed and direction. For the minimum gap
from the guards, add reach, drift and approach through recovery after rest, measurement
error and 8 cm. This is a test floor. No human separation is approved. For the latest safe
trigger add aircraft stop travel and 1.4 m/s × time to rest. Keep any larger
[required gap](PEOPLE.md#how-far-both-can-travel-before-rest). Mark an independent abort
line allowing room for both to stop. Never run if either limit cannot be kept.

**Braking stages.** Light levels and sample counts follow the test design in commit
`68b59c93d`. Six speeds × six paths give 36 runs per stage. Reset and keep failures.

1. Soft dummy only. Try hover, then 0.1, 0.2, 0.3, 0.4 and 0.5 m/s measured over the floor.
   At each speed approach the nose, left, right and tail, then cross in both directions.
   Hold heading and fly forward, sideways or backwards to meet the approach. Time crossings
   so paths would meet without braking. Move the dummy at 1.4 m/s. Arrange first visibility
   beyond the trigger line at a marked distance. Stop the trolley before intrusion.
2. Run all 36 encounters in each of four stages. Use plain light then plain dark clothing
   at 300 lux, then both at 10 lux. Four repeats per speed and path give 144 runs.
   Repeat with low child and pet shapes. Include slow entries, rising, reaching, two entrants
   and a doorway reveal near the trigger line. Add 0.35 m/s as a separate speed check.
3. Repeat using the [running cases](PEOPLE.md#what-speed-follows) of 2 and 3 m/s on the rig.
   Substitute actual target speed for 1.4 in all distances. Check adult and child dummies.
   If room, restraint, dummy response or evidence is inadequate, leave the key absent.

**Every run must pass.** Require a time-stamped onboard obstacle intervention by the trigger
line. Compare against clear runs with the same sticks. Prove the aircraft began braking
while still receiving travel commands, before phone neutral, command expiry or pilot action.
Keep all phone stops active. In hover require an aircraft report proving it blocked motion.
Simply staying still or reporting an unverified range fails. Require hold without detour,
automatic restart or approach towards the target.

Proposed limits from the transition and clearance assumptions, tightened by any stricter
measured bound. From first visibility allow 350 ms for brake onset or hover block and phone
alert. At speed v allow a further v/0.9 seconds to rest and at most 0.35v + v²/1.8 metres
total travel. Mark rest at the start of two seconds within the measured hover speed and
drift limits. Check the hold through safe landing. Fail on any late or missing event, contact,
gap at or below the floor, loss of hold, unexplained stop, rescue by rig or pilot, or missing
trace. Stop, investigate and repeat on fresh trials. Requalify after any configuration change.

With zero failures in n independent trials, the one-sided 95% upper failure bound is
1 − 0.05^(1/n). Four passes give 52.7%, 36 give 8.0%, 144 give 2.06% and 2,995 give 0.10%
(rounded). The larger counts cover only the tested mix, never an individual direction.
Count correlated repeats once for confidence. Report raw counts by test condition.
These stages can reject a model quickly. They cannot establish a safe failure rate by themselves.

Before release also measure the seated restart gap with a rising and reaching dummy. Cover
the fastest allowed approach through a second full stop, sensor errors and drift until safe
recovery. Confirm on fresh runs that the aircraft stops again before that reserve is spent.
Without a reviewed distance and proof of continued separation, keep `transition` absent.

### Accidental contact

**Required and unpassed.** The [decision](PEOPLE.md) includes the face. The evidence must cover
minor harm, including painful pressure, bruises, scratches, eye damage and hair traction.
If a dummy only predicts severe injury, it cannot pass this claim. Testing below is separate
from the no-contact braking trials. Never put a person, child or animal in either test.

#### Fix the pass conditions before testing

- Require **zero** blade access, including during guard flex and rebound, zero contact with
  the eye itself, zero hair capture or pulling, zero cuts, abrasions, pinch marks, cracks,
  loose parts or detached material. Any one fails. Check even when the motors stop.
- For every body site and age group, an independent specialist must first identify validated
  injury endpoints and numerical limits for that surrogate, contact area, direction, speed
  and duration. Record the supporting study, uncertainty, detection floor and failure rule.
  Every measured maximum plus uncertainty must be strictly below its limit. Include secondary
  hits. No averaging away a peak. Missing limits, invalid measurements or uncertain coverage
  block approval. **No validated facial pass value is available.** Never substitute 65 N,
  a toy energy rule or a crash injury threshold from [the comparisons](PEOPLE.md#what-the-evidence-covers).
- A hobby bench can weigh, inspect, gauge openings with power isolated and find obvious
  failures with inert mock-ups. Passing those checks earns no safety credit. Require an
  independent [ISO/IEC 17025](https://www.iso.org/standard/17025) lab. Verify its
  [accredited scope](https://a2la.org/accreditation/mechanical-testing/) covers each actual
  method, load range and calibration. Separate labs may be needed. Require independent
  clinical and paediatric review of how the measurements predict harm. Accreditation
  alone cannot supply that missing link.

| Test and specialist                    | Rig and measurement                                                                                                                                                                     |
| -------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Head and neck, impact biomechanics lab | Validated head model on articulated neck. Record linear and angular head motion, neck force and moment in every axis, local throat pressure and deflection. Include side and rear hits. |
| Face, craniofacial impact lab          | Compliant forehead, nose, cheek, jaw, lips and teeth. Map local pressure, contact area over time, force, impulse, deflection and surface damage from rim, seam, camera and blade.       |
| Eyes, ocular biomechanics lab          | Instrumented synthetic globe, cornea, lids and orbit. Check open eye and grazing rim or blade entry, pressure, deformation and microscopic damage. Any globe touch fails.               |
| Hands, mechanical access and skin lab  | Articulated adult and child probes, soft fingertips, webbing and calibrated synthetic skin. Check blade reach, cuts, pinch and local pressure in every gap.                             |
| Hair, entanglement lab                 | Loose and anchored synthetic strands and bundles, fine and coarse, wet and dry, from every side. Film intake, winding and breakage. Measure pull at a load cell on the anchor.          |
| Children, paediatric biomechanics lab  | Repeat every applicable test with separately validated child sizes, tissue response, eye exposure and neck support. No scaled adult limit. Missing ages remain unproved.                |

#### Lab sequence

1. Enclose and interlock the rig. Operate remotely with containment, independent catch and
   emergency stop. Verify with inert masses. Weigh each complete aircraft and survey the
   guarded outline. Calibrate the compliant target and hard backing with known impacts.
   Synchronise a multi-axis force plate, pressure array, head and neck sensors, rotor tachometer
   and high-speed video. Start at the [wall study's](https://arxiv.org/pdf/2602.05922#page=2)
   6,250 samples/s and 1,000 frames/s for blunt impacts only. At the listed maximum one turn
   takes 60/43,820 ≈ 1.37 ms. Increase rates and validate bandwidth against shorter blade pulses.
   Unresolved peaks, clipping, timing gaps or rig interference invalidate the run.
2. Compare the same orientations with guards fitted and removed, rotors still then spinning
   at measured hover and worst service rpm. **Unguarded is a captive lab control only.**
   Never fly unguarded. Reweigh and report changing mass and geometry. Use a contained rotor
   fixture for exposed blade tests. Require every guarded case to pass independently. If a
   guard can detach or be omitted in service, that reachable state must also pass or be prevented.
3. Present each side, top, bottom, corners and seams at normal and glancing angles. Include
   the [study's 45° tilt](https://arxiv.org/pdf/2602.05922#page=6). Use guided release without
   added carriage inertia or drive at contact. No free flight at a target. Retain braking.
   Record actual speeds and rotor state, impact angle, first contact, every rebound and spin-down.
4. Cross the [aircraft speeds](PEOPLE.md#accidental-contact) including hover and the extra
   [0.35 m/s candidate](PLAN.md#simulator-brief-after-the-guard-fix) with target speeds
   0, 1.4, 2 and 3 m/s. Include crossing, reaching and sliding contact, stationary thrust
   against fabric and hair drawn in without impact. Log relative velocity, area, energy in,
   rebound energy and work on the target (integrate force over local displacement).
   Separate target motion from deformation. Repeat after guard wear and flex.
   Test falls through 1.5 and 2 m (existing fault cases, `2572c631a`) on stationary and moving
   targets. Measure actual descent. A powered slow descent cannot clear a faster power-loss fall.
   Runs and falls are failure checks outside the walk-in decision.
5. Screen every combination. Stop on any safety fault or failed guarded test. Randomise units,
   guards and runs. A screen of 29 independent repeats gives 1 − 0.9²⁹ ≈ 95.3% chance to see
   at least one failure if the true rate is 10%. Zero failures still permits about 9.8% at
   one-sided 95% confidence. This only finds gross failures. Before qualification fix an
   independently justified maximum failure probability p and number of claims K. Require
   zero failures in at least ceil(ln(0.05/K) / ln(1 − p)) independent tests per claim.
   Repeated hits on one unit do not establish independence. Retain failures and repeat
   after changes. No accepted p, no evidence of harmlessness, no flight.

### Still unknown without a real Neo 2

- Installed mass, guard openings above, below and beside each rotor, blade clearance under
  flex, latch wear, access when tilted, and what happens after the first strike.
- Blade rpm, inertia, motor torque, stall detection, time to rest, restart and automatic
  landing after each kind of contact. A software report cannot establish blade rest.
- On our exact link, actual speed and overshoot, first useful range by direction, size,
  clothing and light, brake onset, alert latency, command expiry, drift, hold and recovery.
- Actual forces, areas, eye access, small finger reach, hair capture and damage on the
  validated rigs. Even hardware cannot supply missing medical limits or prove zero risk.
  No acquisition or live trial is authorised.

## Required evidence for `outline`

[DJI specifies](https://www.dji.com/neo-2/specs) 167 × 171 × 54 mm with propeller guards and
the digital transceiver. The additional 5 mm on **each face** is assumed. With power isolated,
measure all six extremes about the tracked body origin, including blade sweep, flex, fitting
variation and installed accessories. Repeat after reassembly. Include measurement error. Fail
if any extreme exceeds 90.5 mm sideways, 88.5 mm fore or aft or 32 mm vertically.

In the protected range measure all corners through peak braking, gusts and turns, including
lag after neutral. Verify heading against independent truth through biased and late reports.
Simulation assumes 0.15 rad heading error, 0.20 rad extra tilt and a 120 ms yaw-rate filter
in addition to the stick response. Hardware reserves the entire three-dimensional corner
radius regardless of heading. Keep this key absent until the installed outline is verified.

## Required evidence for `airflow`

Hardware always keeps at least 0.45 m/s residual allowance. Validate it with independent
motion capture and calibrated airflow measurements in a protected range. Start in still air
and introduce abrupt jets up to the operating limit before, within and after a passage.
Repeat from both sides of a doorway, an open window and a map frontier, at different wall,
floor and ceiling offsets, and with a late or frozen sensor. Include rotor wash, asymmetric
obstacle response and sudden video loss. Check the entire body and remaining stop against
the surveyed surfaces and mission. Fail for any excursion, underestimated sensor error,
residual above the allowance or missed reset.

Simulation assumes a 1 m clear halo beyond the whole stop, a 0.5 m locality radius, 4 s
expiry and a 0.20 m/s planning floor. Compare with held-out measurements before crediting
any of these. The 16 one-second hover maxima estimate average local disturbance. They cannot
predict a draft confined to the doorway. Passing this test alone gives no permission to
reduce the emergency allowance or the hardware floor.

Test room air separately from rotor wash. Measure in line on the near side of an internal
opening and behind a solid wall. Compare with an unseen room connected by an open window.
Survey the entire connected volume, including gaps. The guard assumes a local influence
radius of 1 m beyond the sweep and alignment within 5 cm. Test these with directional jets
and a sudden 0.45 m/s residual starting halfway through the opening. Confirm full stopping
space even if the estimate never updates.

For rotor wash, measure still-air drift versus minimum centre separation d from each
surface, including corners, opposed walls, a lintel and floor together. Subtract instrument
bias only after independent calibration. Simulation assumes an aggregate upper bound of
0.12 × max(0, 1 − d/0.47) m/s, rounding d down to 0, 0.20, 0.35 or 0.47 m. This shape
comes from the simulated obstacle response and has no measured aerodynamic validation.
Repeat with superimposed drafts, yaw and braking. Fail `airflow` on any exceedance of
either bound or the combined envelope.

The clearance stress plant had 220 ms velocity response and 0.9 m/s² brakes. Reserving
1.2 m/s² alone allowed contact. The simulated Neo 2 guard now limits braking credit to
0.9 m/s² in both stop distance and time. Both values are assumed. Hardware needs measured
lower bounds under the simultaneous load, airflow and latency tests above.

### Draft onset and the last moving command

Keep the full 0.45 m/s residual over the entire reaction and stop. Before considering a
ramp, measure the minimum flying mass with the transceiver and guards. In the protected
range, independently time-stamp upstream air velocity, pressure, body acceleration,
attitude, stick submission, last possible moving packet, receipt of neutral and physical
stop. Include clock and instrument errors. Sweep jet onset from before exposure to after
neutral, including onset halfway through a doorway, with lateral motion initially zero
and again with a pre-existing residual. Repeat through yaw, braking, loaded rotors,
oblique flow and the closest allowed surface offsets.

Run still-air, jet-only, surface-only and combined trials. Account for controller response
and rotor forces as well as passive drag. Verify a conservative bound on net lateral force
and on how much initial residual the guard could miss. Check integrated displacement
at every instant through rest. Fail `airflow` on a breach of the current envelope. A
smaller allowance requires independent validation of the force, initial speed and onset
bounds for the entire operating range. Nominal mass or a wind-resistance rating alone
cannot establish them.

For `link-loss`, start the clock at the last accepted input and exercise all send phases,
delay, loss, reordering and suspension. Verify the historical 250 ms sender timeout plus
100 ms assumed delivery budget actually bounds time to neutral at the aircraft, including
tick alignment. A stopped sender may never deliver a neutral packet. Fail on any overrun.

## Required evidence for `draught`

Leave this key absent. The [doorway calculation](../../apps/ios/Modules/DroneKit/Draught.md)
cannot demonstrate a stop against a sustained crossflow at the assumed upper drag.
The hardware residual floor stays at 0.45 m/s. No autonomous test or free flight
through a jet is authorised by this procedure.

Use a protected instrumented rig with a soft mock doorway, independent restraint
and a fan across the opening. Map air velocity on both sides and at the centre
plane with calibrated probes. Synchronise measured air speed, vehicle velocity,
acceleration, attitude, control effort, body position and packet timing. Bound
instrument error, restraint load and rotor interference with matched still-air
runs. Use the actual mass, rotor area, guards, payload, low battery and firmware.

- Hover on each side in line with the opening. Compare the guard's decision
  against the probes with ordinary air, steady 2 m/s flow, blocked probes,
  noisy, delayed and frozen motion readings, and stabilisation that conceals
  wind from both velocity sensors. Require a strong-draught refusal before
  departure for excessive flow. If compensation masks the push, leave the key
  absent until there is independent evidence. Check the assumed metre of
  influence around the whole stop, including wide openings and roof vents.
- Step through 0 to 0.45 m/s from either side. Reverse from −0.45 to +0.45 m/s
  while the old compensation persists. Measure incremental lateral acceleration
  versus relative air velocity at each instant. Bound k including uncertainty
  and transient peaks across yaw, load, tilt, proximity and wash. Reject any
  unmodelled force or upper bound above 3/s. Measure the minimum available
  braking and holding acceleration separately under joint forward and lateral
  demand. Require strictly positive net authority through rest, including
  reversal, or a separately reviewed bound on gust duration and recovery.
- Change onset from before exposure through the middle of the doorway and
  every point of braking. Include loss of camera, control and radio. Repeat
  2 m/s pulses lasting 650 ms and sustained 2 m/s steps on the rig only.
  A simulated sustained jet at k = 1/s gives contact in a 146 cm opening even
  with full lateral braking. This is an operating limit. Require exclusion
  of that exposure before entry. Every allowed trajectory and remaining stop
  must retain the full 8 cm stand-off and respect the mission and ceiling.
- For Neo motion the current sender expires moving input at 150 ms. Verify
  actual neutral within another 100 ms including tick alignment, delay and
  queued packets. Test the last-moving-command faults above against this
  stricter 250 ms total. No sender deadline proves a receiver-side timeout.

Do not award the key from a drag fit alone. Any failed trial, unknown bound
or missing independent check keeps autonomy locked.

### Sustained residual and single-wall recovery

A limit on residual **speed** after station keeping cannot bound drift distance
through hover. Require a measured upper bound on displacement until touchdown
or independently verified position hold, including loss of both camera and link.
Repeat with a single wall, corridor, shelf, floor, roof, opening, area boundary
and ceiling. Keep the disturbing flow on after commanded speed reaches zero.
Sweep the sign of both reported speeds, delayed reversals and overshoot.
Check the entire reachable body from each interruption through the end of the
test. Neither neutral nor the first instant at rest is a pass criterion.
Measure the available sideways authority separately from neutral braking.
Leave `draught` absent unless it exceeds the worst sustained push with margin
and every permitted approach retains clearance and a proved escape or hold.
Require the same results after a maximum-rate turn followed by straight travel.

Include wind and wash during the full exposure-to-receipt delay, assumed at
most 85 ms. Validate combined surface response at a bookcase, corners and
intersecting surfaces. The simulated resultant is capped at 0.25 × max(0,
0.47 − d) m/s using the nearest centre separation. Overlapping surfaces cannot
each claim the entire wash budget. The real bound still needs measurement.

## Picture and speed timing for the link and track checks

Record per unit, firmware, stream mode and cold start. Use a flashing time
code in the camera view and an external timestamped pose reference sharing
that clock. Map both clocks to the phone monotonic clock with sync pulses at
the start and end. Save clock fit residuals, exposure midpoint, image arrival
before decoding, tracker delivery, speed packet order, arrival and values.
Measure exposure-to-arrival separately from the relative speed offset.

Use the supervised marked loop above with distinct starts, stops, climbs
and changes of direction. Fit the time shift of the body speed against
reference velocity, accounting for any averaging interval. Fit gain and
bias separately. Positive offset means speed samples later than the image
for equal arrival stamps. Report repeatability, drift, jitter, dropouts and
tails by unit and flight, including poor links. Hover alone cannot identify it.

Compare the online estimate and three-sigma interval against independent
runs, including the uncalibrated start. Check the exposure-time position
and velocity bounds on every usable picture. Retain the raw logs and
worst misses. Leave autonomy locked if reference uncertainty prevents
verification, a timing assumption fails or a bound is exceeded.

## Controller readings against surveyed truth

Do this in the protected instrumented range before using the simulated reading
model as evidence. Keep hardware autonomy locked. Capture unmodified DUML
bodies and sequence numbers, sensor sample times if available, phone receipts,
video exposure times and an independent synchronized six-axis optical track.
Survey the tracked origin, battery gauge reference and physical gimbal angle
independently. Keep reference uncertainty and clock residuals in each trace.

1. Compare FC03/43 signed height and each world speed axis before rotation
   against metrology. Use stillness, slow drift across each rounding boundary,
   reversals and calibrated traversals on textured surfaces, blank floors and
   grass. Estimate per-flight gain, bias, correlation time and residuals on
   each axis, including missing and stuck-zero runs. Check axes after rotation
   during a turn, pressure drift at fixed heights and return to launch zero.
2. Sweep pitch, yaw, roll and the gimbal separately against the optical track
   and surveyed angle targets. Include wrap, motor vibration, indoor magnetic
   disturbances, long holds and changes of direction. Measure stationary bias,
   drift over each battery, lag, hysteresis and quantization of FC03/43 and 04/05.
3. Compare FC03/55 percentages to a calibrated charge and energy integrator
   across packs, loads, temperature and discharge. Measure gauge error, stale
   updates, critical flag onset and energy still available then.
4. For every channel measure delay, jitter, missing bursts and reordering with
   both clean and congested links. Verify receipt age after replay and gap
   repair. Repeat across aircraft and cold starts. Compare held-out maxima,
   tails, serial correlations and joint errors with the assumed envelope in
   DroneSimulated/Readings.swift. Any exceedance, missing reference or unknown
   clock relation requires revisiting the model and clearance proof.
5. Independently track the phone through high and low sweeps. Check camera
   origin, heading drift and common scale error against surveyed planes at
   varied ranges, grazing angles and reflective surfaces. Include invalid
   ranges, depth registration, moving foreground and the measured launch pose.
