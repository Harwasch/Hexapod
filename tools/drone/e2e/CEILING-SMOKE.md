# CEILING, not a result · simulated home 3

**Simulated DroneTracker · position easier than real**

## Extended tour · one simulated battery

Harness `cdd8a4052` ran the full tour with explorer `f66b93ba7` and the
same guard, tracker, simulator, ground module and settings listed below.
This is a truth-assisted ceiling with a stand-in controller. The guarded
route uses only the ordered stops and needs its own measurements.
The pilot passed the async frame check and exited with code 0.

The flight visited 69 of 69 views without skips, travelled 97.74 m
and landed at 232.00 s, 1.38 cm from the pad with 66% left and no contact.
The plan uses one camera per stop. The flight uses 902 scored exposures,
including pictures between stops. Offline replay matched the live scores.

The [frozen definition](README.md#simulated-static-homes--reachable-v1-frozen)
is from `f093e8f32`. The room is the starting room within the confirmed
home. Legacy room 3D uses the original mask clipped to that room.
No targets remained unresolved.

| Scope | Measure    |  Reachable / total | Unreachable | Planned legacy | Planned v1 | Flown legacy | Flown v1 |
| ----- | ---------- | -----------------: | ----------: | -------------: | ---------: | -----------: | -------: |
| Home  | 3D surface | 171.49 / 178.56 m² |       3.96% |         99.40% |     99.32% |       99.51% |   99.44% |
| Room  | 3D surface | 125.55 / 132.62 m² |       5.33% |         99.18% |     99.08% |       99.33% |   99.23% |
| Home  | Coarse     |    426 / 540 cells |      21.11% |         78.33% |     99.30% |       78.52% |   99.53% |
| Room  | Coarse     |    330 / 330 cells |       0.00% |         99.09% |     99.09% |       99.39% |   99.39% |
| Home  | Close      |    426 / 540 cells |      21.11% |         64.26% |     81.46% |       77.04% |   97.65% |
| Room  | Close      |    330 / 330 cells |       0.00% |         78.48% |     78.48% |       98.48% |   98.48% |

## Earlier smoke checks · legacy scores

These flights predate pilot exit recording. Their exit status is unknown.
They are retained for replay diagnostics.

Linux CPU smoke check, one flight per arm. Guard `1d917cd54`, tracker
`165ab6ec4`, explorer `02b5b025f`, simulator `f302b3e0a`, ground
`829b2b1cb`, own walls, realistic readings and no landing answer. Both
launched at 1.25 s. The scratch pilot was built from the working files
committed as `37a379a4c`. The local refs file captured its parent
`476992e84` before the commit. The [matrix command](README.md#ceiling-not-a-result--simulated-homes-only)
builds the extended tour from the current checkout.

| Arm                | Coarse |  Close | Room coarse | Room close |     3D | Distance m | Moving s | Turning s | Hover s | Pictures | End            | Left |
| ------------------ | -----: | -----: | ----------: | ---------: | -----: | ---------: | -------: | --------: | ------: | -------: | -------------- | ---: |
| D                  | 22.22% | 12.96% |      36.36% |     21.21% | 19.28% |      24.41 |    60.95 |      3.15 |   54.95 |     1200 | 120 s cutoff   |  82% |
| E, horizontal pass | 77.04% | 72.41% |      98.48% |     91.21% | 39.32% |      34.12 |    64.15 |      4.70 |    4.10 |      740 | landed 74.30 s |  88% |

Each used one battery with zero refusals, contacts or measured pose residual.
D's last recorded return reason was “no progress”. The requested time
limit stopped the run. E visited 19 viewpoints and landed 1.17 cm from
the pad. The room is the frozen starting outline, 330 of 540 target cells.

Offline replay of those saved ticks gives the following legacy / reachable-v1
scores. Both use the home 3 target counts and unreachable shares above.

| Arm                | Home 3D         | Room 3D         | Home coarse     | Room coarse     | Home close      | Room close      |
| ------------------ | --------------- | --------------- | --------------- | --------------- | --------------- | --------------- |
| D                  | 19.28% / 19.26% | 26.34% / 26.31% | 22.22% / 28.17% | 36.36% / 36.36% | 12.96% / 16.43% | 21.21% / 21.21% |
| E, horizontal pass | 39.32% / 39.29% | 40.00% / 39.96% | 77.04% / 97.65% | 98.48% / 98.48% | 72.41% / 91.78% | 91.21% / 91.21% |

## What can reach 90%

The original horizontal scorer counts the full rectangle. Every sight
line begins 0.01 mm above the sample. A sample inside a solid at that
point is occluded for every camera. This gives the following strict count
of excluded cells and an optimistic upper bound for either horizontal
score, even with unlimited batteries. Each seed uses layout 1.

| Home | Embedded | Total | Upper bound |
| ---- | -------: | ----: | ----------: |
| 1    |      114 |   540 |      78.89% |
| 2    |      114 |   504 |      77.38% |
| 3    |      114 |   540 |      78.89% |
| 4    |      114 |   540 |      78.89% |
| 5    |      140 |   560 |      75.00% |
| 6    |      104 |   510 |      79.61% |
| 7    |      104 |   525 |      80.19% |
| 8    |      140 |   576 |      75.69% |

The low 3D score prompted the second planning pass in `04e29db72`.
The joined Swift test projected 99.40% reachable surface at 69 nominal
poses. This projection excludes flight and control error. The extended
flight above used a later harness and the same home seed.

## Off control

The ceiling-disabled factory 14 replay with explorer `f66b93ba7` and
`--scan-person move` produced identical bytes in all 13 flight files with
and without the ceiling code. The process log was excluded. This control
stayed grounded after the phone deadline. It verifies the scan, ticks and
reporting path. It does not exercise airborne decisions. The SHA-256 of
`ticks.jsonl` in both builds was
`7ed3a99f01bcae901904dae8586044eff48c9dd1ec9970bda19716fffefdc21f`.
