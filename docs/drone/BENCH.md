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

## CONTRACT

FlightGuard accepts an optional `landingView` on each `step` or phone `update`. Omission clears the
evidence. Only simulation consumes it. The guard never infers clearance from bottom sensing,
a previous LAND, or a recent map alone. The tracker and map must supply all of the following.

- Build a `LandingSurface` for a contiguous square in spin X/Z, in metres, with centre Y at
  measured support. Use the current spin or registered depth since this takeoff. For depth,
  stamp the oldest contributing exposure on the guard clock. Discard the surface on a frame
  reset, a new sortie, conflicting depth or a new obstruction. Supply the minimum number of
  direct returns in **any** cell, counting holes and unobserved cells as zero. Supply worst
  slope in radians, total height range and a conservative metric error covering depth,
  capture pose and registration. Bound verified empty air over the entire square by the
  lowest proved top Y (`clearThrough`). No extrapolation from neighbouring cells.
- At every exposure, supply the actual calibrated, undistorted native luma `CameraFrame`,
  its locked camera-to-world pose and a bound in metres on additional registration drift
  since the surface measurement. Use the same time as `pictureAt` and `pose.time`. The guard
  adds the current pose and stopping uncertainty to the body footprint. Return nil when
  that bound cannot be established, including during GPS-only tracking.
- Project the original, independently observed ground appearance into this exposure,
  one optional reference luma per native pixel. Registration must be independently checked
  over the whole patch. Use nil for occlusions, ambiguous matches and missing samples.
  Reject blur, poor exposure and uncertain alignment before constructing `LandingView`.
  Never copy current pixels into the reference or adapt it to an arriving object.
  Forward only the failable initializer's result. Keep sending pictures while stationary.

### Simulated assumptions and bench test

The staged pilot at guard `d9b72dbfb` requires `padPicture: .required`.
Call [LandingCheck.observe](GROUND-APPROACH.md#flight-contract) for each
picture during a landing check. Pass nil for a missing or refused picture.
Direct `assess` and `compare` calls are single-frame diagnostics.

For the landing track, a non-nil view from `observe` means that at
`view.time` the **entire** spin X/Z square in `view.surface` was visible, registered
and consistent with the earlier measured floor within the simulated video noise
limits. The unique exterior match covers the full aged position bound
plus reference error and 2.5 cm of search margin. Two independent sets of
surrounding features must agree on the location, scale and heading. In
the image projection use the fitted camera with match and reference error.
Keep the original measured camera and physical clearance radius for the
guard. Every closed cell in an 8 by 8 grid also had a second sighting within
one second of the decision, with consistent corrections against the same
reference. A change vetoes that window. `proofSince` gives
the oldest required corroborating exposure, `twiceSeen` the number of cells
confirmed twice. Keep the current time in `view.time`. Check `covers`, the shaft and
all the existing guard conditions independently. An oblique observation of the
launch pad ahead of the aircraft gives no licence to descend at the current body
position. Never retain a view for another tick or stamp an old match with a new time.

`coverage.polygon` gives the visible portion of that square in spin X/Z metres,
clipped at both support-height limits using the exposure pose with the
registration correction when available. Its
`exposure` is only the time of this geometry. A partial polygon, missing support,
lost lock or missing image yields no positive evidence. F logs `visiblePad`,
`groundCheck`, `minimumHeight` and elapsed `lastClearAge`. The latter is absent
until a full match and must keep increasing through every blind interval.
`lastClearSquare` gives that match’s centre X, centre Z and half-width in metres.
It is historical telemetry and cannot be passed as a current `LandingView`.

The registered initializer is additive for simulation. The original byte-exact
initializer still applies to its existing callers. The tracker checks the actual
optical axis (world Y below −0.70), independent reference depth, full coverage
and textured surroundings before calling the registered initializer.
For the first reference request a 0.5 s stopped look from 2.20 m
at −1.48 rad on the initial climb. Call `learnClimb` before approach.
The picture supplies appearance only, with depth from the spin map.
Only exterior samples supply geometric and lighting corrections. A uniform
interior needs decoded colour and matching local contrast. No interpolation
across depth holes or adaptation to the current object.
A monocular image cannot rule out subpixel wires, camouflage, transparent objects,
an identical projection, changes after exposure, or motion hidden from view.

The [earlier simulated HEVC study](GROUND.md#results) at tracker `7dfe3a449` observed
**0/2,880 false clears** on unseen changes and **3,175/3,240 refusals** on
unoccupied frames, including 655/720 ordinary clean frames. The comparison
uses a smaller test square than the windy flight envelope. Only 29 of 360
reference scenes passed both clean repeats. In these, each change including
the 2 mm cable was refused 29/29 times. This sample establishes no minimum
detectable size or upper bound on actual flight risk. Only 3/360 clean
approaches against downward references passed. Do not assume this supplies
enough evidence to prevent reserve holds. Those figures apply only to the
original single-picture algorithm. See the [new sequence study](GROUND-APPROACH.md)
for its separate protocol and results. The corrected local sequence samples
produced **0/36 clean proofs** and 0/23 core false clears. This is a failed
availability check. There is no evidence of reliable hazard detection in
these samples. The 6,000-change cloud gate remains unrun.

The [wide search with a stopped climb reference](GROUND-APPROACH.md#decision-for-the-first-version)
gave **0/50 clean and 0/50 changed** proofs across wood, carpet, soil,
grass and tiles, plus 0/10 each on fully uniform floor. No changed scene
had a passing empty counterpart. The first version needs a separate
operator confirmation (“Clear to land?”) for all six floors. This is a
handoff request. No operator path is implemented here. Keep nil on
refusal and never manufacture a picture from a manual response.

At the simulated −84.8° stop the shortest reach behind the camera is about
0.402 times camera height. Use the projected square and its errors. For a
last complete view at 1.25 m with a constant 0.42 m/s descent to 0.06 m,
the remaining blind interval is 2.83 s plus the age of that view. At
−45° to −55° even the plumb point is outside the picture. Keep partial
geometry separate from the last full match. No elapsed-time allowance is
granted by the picture check.

With motors disabled, use a supported camera over carpet, plain floor and grass. Repeat in
dim light and at the edges of the field of view. Record the measured footprint, registration
error, exposure time, latency, missed hazards and false refusals while stationary. After
recording the clean reference, introduce a hand, toy, low-contrast object, fine cable and
moving shadow separately, including at the footprint edge. Repeat with blur, a frozen frame
and lost lock. Require refusal on every obstruction or uncertain comparison, including on
retries. Measure clear-pad availability separately. No bench credit from simulation.

### Simulated pad and return assumptions

The guard caps the home pass within 40 cm horizontally at 0.23 m/s. An uncommitted explorer
request can take one sideways look, up to 12 cm at 0.10 m/s, turning back after 1.5 s and
ending at 3 s. It needs a downward camera and measured pitch at or below −1 rad, a complete
sweep and more than 25 s beyond the return threshold. A matched pad needs speed at most
0.03 m/s for an explorer landing.

A late return can take an optional `FlightGuardCore.HomeRoute` from the explorer for the same
pose time, with one to 32 world points ending above launch and separate conservative travel
and landing times in seconds. Without points only a direct level path is considered. The
guard rechecks the whole path, including confirmed area and braking, and prices each leg at
most 0.22 m/s with two seconds plus reaction and braking time. Allow at least 20 s for pad
inspection and landing. Arrival is within 10 cm horizontally, at 0.65–2.2 m above launch.
These simulated assumptions earn no bench keys.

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
