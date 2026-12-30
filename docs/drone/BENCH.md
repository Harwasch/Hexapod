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
