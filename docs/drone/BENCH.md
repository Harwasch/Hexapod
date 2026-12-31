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
