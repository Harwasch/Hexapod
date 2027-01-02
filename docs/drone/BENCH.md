# Before a drone may fly by itself

Each model passes these in order, with a person beside it and guards on. Keys are the values of
`DroneProfile.proven`. Autonomy stays locked while any is missing.

| Key             | Test                                                                                                                                                                                                                                                                 | Pass                                                                                                                                                |
| --------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| `link`          | Propellers still. Live video and telemetry for 10 minutes while the preview goes over mobile data                                                                                                                                                                    | No drop, picture delay measured                                                                                                                     |
| `land`          | 20 take-offs, hovers and landings                                                                                                                                                                                                                                    | All obeyed, or recovered by the guard                                                                                                               |
| `link-loss`     | Empty or netted room. Close the app, then cut the Wi-Fi, in a low hover                                                                                                                                                                                              | What it does is written down, and it ends on the ground                                                                                             |
| `lens`          | Calibration board, live video and full-quality recording                                                                                                                                                                                                             | Below 1 px error at live size                                                                                                                       |
| `sticks`        | Short steps on every axis, measured with a tape                                                                                                                                                                                                                      | Speed per stick known within 15%, stop distance known                                                                                               |
| `ring`          | Optional. Distance ring against a wall at 0.5 to 5 m, then glass and dark cloth                                                                                                                                                                                      | Units known, or the ring stays unused                                                                                                               |
| `files`         | Record at full quality in flight, bring the file off, match it to the flight log                                                                                                                                                                                     | Within one frame                                                                                                                                    |
| `track`         | Spin scan, then a marked loop for 3 minutes                                                                                                                                                                                                                          | Within 20 cm, and it stops when unsure                                                                                                              |
| `room`          | One room by itself                                                                                                                                                                                                                                                   | 90% seen from two angles, no contact, five runs in a row                                                                                            |
| `hold-time`     | Camera covered in a netted hover, calm and with a fan. Measure drift, wall distance and descent                                                                                                                                                                      | The owner has confirmed a hold time from these numbers                                                                                              |
| `land-start`    | LAND from a steady hover, 20 times, full and low battery, and over a busy link                                                                                                                                                                                       | Longest time until it reports landing or has lost 5 cm. The guard assumes 1.5 s                                                                     |
| `land-speed`    | Time 20 descents from 1 m and 1.9 m over carpet, plain floor and a table edge                                                                                                                                                                                        | Slowest speed on the way down. The guard assumes 0.25 m/s                                                                                           |
| `draught`       | Closed room, doors and windows shut, no people or animals in it. No sticks: 20 automatic take-offs, 60 s hovers at 0.5 m and 1.2 m, 20 descents to the ground. Measure the sideways drift of each against tape marks, its mean, its peak and how long the peak lasts | Never above 12 cm/s, climbing, hovering or descending. The start allows for no more, and nothing flies by itself before this is confirmed           |
| `take-off-stop` | Optional, and only once the link has a confirmed command for it. Closed room as for `draught`: 20 take-offs told to stop at 0.5 m. Measure the height reached, the time and the sideways drift of each                                                               | Every one hovers below 0.8 m and drifts no faster than 12 cm/s. Unproven, the profile states no stop, and the draught is checked in the 1.2 m hover |
| `land-stop`     | Started landing in a netted room: each stick axis, then a box pushed below it                                                                                                                                                                                        | Written down what stops it, what it does then, and whether it goes on by itself. Until then the guard only alarms                                   |
| `low-steer`     | Only for the proposal in DESCENT.md. Netted room, soft boxes and material only, no people or animals: 20 slow stick descents to 0.5 m and 0.3 m, sticks sideways there, then LAND with sticks sideways                                                               | The height at which a descent turns into a landing, and what each stick does then, the same every time. Until then nothing steers down              |
| `place`         | Netted room, tape marks: 50 place proofs while the camera tilts, half in a fan's draught, some in another room                                                                                                                                                       | Every answer within its own limit, and none from the wrong room                                                                                     |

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

The guard claims a steady draught up to 12 cm/s, no gusts. With the simulator's gusts on top (36 cm/s
for 0.65 s, every two seconds) the 131 cm room holds only 1 cm/s, and 6 cm/s where the take-off can
stop at 0.5 m. That is open. The peak and its duration from `draught` decide how much it matters.

For `sticks`, record conservative braking and maximum take-off excursion in addition to full-scale
speeds. Record also the longest automatic take-off and the furthest the aircraft drifts sideways in it,
in moving air and with the guard giving no sticks. Until then the launch sweep counts the whole wind
allowance for the whole climb. For `land`, distinguish ordinary acceptance, a current confirmation request and a protected
hover. Verify that obstruction beneath the entire footprint prevents an unattended override.

## CONTRACT

Choose `padPicture` once when constructing FlightGuard or FlightGuardCore. For legacy
simulation callers the default is `.notConnected`. Every decision reports `mapOnly` and
a tracked camera pose plus a clear shaft at most 0.5 s old is required for ordinary LAND.
Only `.required` can earn picture bench credit. Supply `landingView` on each `step` or
`update`. Nil refuses a new ordinary LAND, even with fresh depth. No in-flight downgrade.
Neither mode treats bottom sensing as proof. These changes are simulation only.
The tracker and map must supply all of the following.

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

The comparison assumes a downward optical axis (depression at least 45°), a projected span of at
least eight pixels per axis, luma 24–231, local contrast of at least 12 and exact agreement
at every tested pixel. These are simulated rejection tests. Noise, codec changes and shadows
can reject a clear pad. A monocular image cannot rule out subpixel wires, camouflage, an
identical projection, changes after exposure, or motion hidden from view.

With motors disabled, use a supported camera over carpet, plain floor and grass. Repeat in
dim light and at the edges of the field of view. Record the measured footprint, registration
error, exposure time, latency, missed hazards and false refusals while stationary. After
recording the clean reference, introduce a hand, toy, low-contrast object, fine cable and
moving shadow separately, including at the footprint edge. Repeat with blur, a frozen frame
and lost lock. Require refusal on every obstruction or uncertain comparison, including on
retries. Measure clear-pad availability separately. No bench credit from simulation.

### Simulated pad and return assumptions

**Keep the pad clear.** Tell everyone nearby before approach and until the motors stop.
A camera cannot exclude arrivals during descent. All numbers here are simulated assumptions.

At 1.2 m and −50° the rectified 16:9 camera sees floor 0.275–2.839 m ahead, 1.99–4.99 m
wide. A 1.30 m square centred 1.1 m ahead fits. At 1 m, −45° to −55° leaves 0.32–0.14 m
ahead unseen and misses the point underneath. Use this oblique approach for shape and
early rejection. Keep walls visible until the final look. Within 1.5 m of home, approach
at up to 0.23 m/s. The following assumes 0.22 m/s and 1.5 m starting height, 0.15 s
picture age at decision, 0.25 s actuation lag and descent at 0.35 m/s (slower than the
simulator target of 0.42). Ages are seconds since the last **full** exposure. Slower
progress makes them older. Waiting before a successful final exposure adds no age.

| View                           | Commit | 1.2 m |  1 m | 0.6 m | 0.3 m | Ground |
| ------------------------------ | -----: | ----: | ---: | ----: | ----: | -----: |
| Oblique only, 1.1 m left       |   5.15 |  6.26 | 6.83 |  7.97 |  8.83 |   9.69 |
| One short vertical look        |   0.15 |  1.26 | 1.83 |  2.97 |  3.83 |   4.69 |
| Oblique then 1 s vertical look |   0.15 |  1.26 | 1.83 |  2.97 |  3.83 |   4.69 |

At 1.2 m initial height subtract 0.86 s from subsequent descent ages. At 4.69 s a
person at 1.4 m/s can cover 6.6 m, a pet at an assumed 3 m/s 14.1 m and a ball at
5 m/s 23.5 m. At 9.69 s those distances are 13.6, 29.1 and 48.5 m. Choose the third
case to retain wall tracking as long as possible. Lock survival is unproved. Slewing
from −50° to −84.8° at 1.5 rad/s takes 0.41 s of the one second. Level on weak lock.
**Explorer.inspectPad** must keep the landing wish revocable and climb in proved air
to fit the actual square before committing. Ideal nadir minima from the review are
1.03/1.15/1.25/1.52 m (best/good/typical/poor). At the actual pitch stop the shorter
side reaches only 0.40 times height. Use projection of all corners including error.
The joined simulation permits the final look from 1.2 to 2.2 m, in both
connection modes. The higher endpoint is a camera command only. The explorer
must first prove any climb and its full stop inside the area and below the
ceiling. If a landing wish, or a return over the pad, still starts too low for the
whole square to fit, the guard climbs to that height plus 15 cm, at most 2.2 m.
The climb needs the whole way proved clear and time beyond the return threshold.
It passes every check of a planned move, and the looks start again on top.
Where the climb is refused nothing changes: look from where it is. Require a pose no
older than 0.15 s. Allow up to three one-second looks per visit with two seconds
for wall tracking between attempts. A stationary arrival with a steep request
over the pad can spend one of them. Save the other two for landing. A new
visit requires moving more than 40 cm horizontally from the first look.

At the simulated pitch stop of −1.48 rad, let a = 0.5 / (0.55 × 16/9).
The rear limit for a centred square is (a sin(1.48) − cos(1.48)) divided by
(sin(1.48) + a cos(1.48)), or 0.4016 times height above the nearest possible
surface. With 1 cm each of depth error, relief and registration drift, reduce
height by 3 cm. At 1.45 m the rear limit is 57.0 cm, at 1.9 m it is 75.1 cm.
For a level, stationary, aligned aircraft with no extra FC displacement reserve,
include both horizontal half-counts through braking, 8 cm buffer, body radius,
position, velocity, wind, registration and depth. These are calculated examples.

| Position σ m | Velocity σ m/s | Age s | Required half-width m | Minimum height m |
| -----------: | -------------: | ----: | --------------------: | ---------------: |
|         0.01 |           0.01 |     0 |                 0.532 |            1.354 |
|         0.01 |           0.01 |  0.06 |                 0.594 |            1.508 |
|         0.01 |           0.02 |  0.10 |                 0.651 |            1.652 |
|         0.03 |           0.05 |  0.12 |                 0.786 |            1.988 |

`python3 Experiments/pad_heights.py` in DroneKit prints both connection modes. Map-only
needs 1.27, 1.43, 1.57 and 1.91 m for the same rows, since it pays no registration.
The upper end is the 2.2 m look limit. At −50° the point below is never in view at
any height. Neither a slow descent nor a sideways or backwards look widens this:
speed is charged to the footprint and costs 2 to 30 cm of height at 0.1–0.2 m/s,
except 1 cm gained backwards in the best map-only row. Look while still, higher up.

Use the exact projection and actual sweep for every frame. A larger square,
yaw, motion or extra uncertainty may still refuse. At 1.9 m the assumed gap
to ground is 5.83 s, enough for a person to move 8.2 m. No exposure is
stitched to an older frame. A higher look earns no extra confirmation time.

A successful matched LAND can cover a fresh, acknowledged aircraft confirmation at
0–0.35 m for at most 4 s from exposure, from at most 1.5 m up. Require continuous
tracking and the original square to contain both the current footprint and accumulated
lateral travel including rounding. Every intervening shaft must still be clear with an observation no older
than 0.5 s. Unknown or blocked support, inconsistent height, loss of lock or
an observation gap over 0.5 s permanently cancels this exception. It never authorizes another LAND
or force. Without proof, ask for a person even at reserve while continuing ordinary
LAND for aircraft demands. Confirmations using this exception report `carriedProof`.
For picture credit require `Decision.verifiedLanding` on the LAND tick and
check touchdown separately. Map-only, help and confirmation requests do not
earn picture credit. A still-clear map cannot detect a new arrival between updates.

In simulation a planned hover leans back to its place at up to 0.2 m/s once the fix
is further away than its own error plus 2 cm, if the whole way back is proved clear.
Below 5 cm/s the controller reads zero, so a draught and a sliding camera look the
same. Steering the controller has not confirmed is summed as a vector, charged on
every side for the whole flight, asks for help above 25 cm and ends at 50 cm.
If a hover ends up 50 cm from its place anyway, LAND. A doubted fix never leans.

The height veto is max(10 cm + 2 sigma, 6 cm + 3 sigma at launch + 3 sigma now), at
most 25 cm. With 1 cm poses it is 12 cm. The vertical sweep pays the whole difference.

The caller should pass `pictureMark: frame.mark`. The same pixels under a new time
then count as no picture and the camera loss starts at once. Without a mark only an
exposure time that stands still is noticed, after 0.5 s. A tracker that repeats one
place on changing pictures is caught by the position witness alone.

A sideways look is limited to 12 cm at 0.10 m/s, returning after 1.5 s and ending at
3 s. It needs measured downward pitch, a proved sweep and over 25 s beyond the return
threshold. Toggling LAND in place does not renew it. For explorer LAND charge the stop
including both horizontal 0.05 m/s half-bins to the measured square.

A late return can take an optional `FlightGuardCore.HomeRoute` from the explorer for the same
pose time, with one to 32 world points ending above launch and separate conservative travel
and landing times in seconds. Without points try a direct level path. On a homeward wish around a corner,
also try the horizontal projection onto that heading followed by a leg to home. The
guard rechecks the whole path, including confirmed area and braking, and prices each leg at
most 0.22 m/s with two seconds plus reaction and braking time. Allow at least 20 s for pad
inspection and landing. Arrival is within 10 cm horizontally, at 0.65–2.2 m above launch.
These simulated assumptions earn no bench keys.

**Explorer integration** — `WidePass.countdown` and `FlightBudget` must use
`FlightGuardCore.returnPrice(travel:landing:)` in seconds. Sum each proved leg's
distance divided by its guard-limited speed (at most 0.22 m/s), plus 2 s, 0.35 s,
observation age and speed divided by braking. Supply at least this travel price
and at least 20 s for inspection and descent. Start the return 2 s before the
price reaches reserve. Supply points for detours. The guard uses the same proved
travel cost for both checks and rechecks before every movement. The full
price starts the return. A delayed return may consume the inspection time
if the complete travel cost still fits strictly before the hard reserve. The old 12 s touchdown
and observed survey pace in the pinned explorer underprice this return.

### Camera outage in simulation

On fresh aircraft readings, level the camera and neutralize the sticks. From the last
consistent exposure let elapsed seconds be t. Expand the body radius by 8 cm, the
initial three-sigma position error, any additional controller displacement
charged at the last fix, and t times the peak speed bound plus a new
sustained draught of at least 0.45 m/s. Also include the last command through 0.35 s
reaction and braking. The simulated receiver rotates after rounding. Bound speed by
the larger of visual speed plus three sigma and (controller norm + √3 × 0.09) / 0.91.
Each axis pays 0.05 m/s rounding, 0.025 residual and 0.015 noise. All assumptions
need measurement. Use a frozen map and confirmed area from that exposure. The current
map and area can only shorten the hold. Require a continuous 0.5 s of
consistent fixes before resetting a lost-camera hold. If the clearance expires,
ask for help and allow up to five more seconds before ordinary LAND even
over unverified ground. **These five seconds are for simulation only, chosen by
the project coordinator. Before any real flight the owner must be asked, with
numbers measured on the real drone.** Hardware autonomy stays locked until the
`hold-time` key is earned. Earlier aircraft, supervision and reserve demands win.
There is no independent fence trigger. See DroneKit Experiments/LOSSES.md.

Flicker does not restart the five seconds. They run from the first loss, and only
fixes that stay good for 0.2 s, tighter than the hold they replace and inside it,
re-prove the place. Such a stretch pays back its own length and no more, and
nothing where the proved place has no clear air. Motion waits for 0.5 s. Within
10 s of a loss the net travel between proved places over the last 20 s, beyond
both errors and 10 cm of assumed sway, is run on through the descent. LAND when
that no longer fits. Any horizontal command starts this measurement again.

When only the position witness refuses a fix, while the camera agrees with itself
and with every packet, rounding and sway may be the cause. Sticks stay neutral and
the pad unproved. The hold pays the whole miss, plus its rate through the five
seconds and the descent, so a frozen camera runs out of room before the wall.

With the camera lost, use the signed velocity integral in the controller grid
over two seconds. Require a horizontal component outside ±0.09 m/s on average.
The half-count, bias and noise allowance applies independently on each axis.
A common positive scale cannot change whether the interval includes zero.
Reject packet gaps above 0.2 s. Start the window once the last command has braked. Net drift can force earlier LAND. With a good
camera during a refused move, require eight seconds and net visual displacement
as well as a failed descent corridor check. For a lost hover only, oppose height
change beyond two 14 cm endpoint uncertainties, with a simulated 0.25 m/s cap,
braking and a clear vertical path to the anchor. Never override Stop. Height
feedback cannot prove horizontal clearance or prevent every collision.
