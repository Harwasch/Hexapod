# Simulated hover and slow legs

Before handing off each guard version, run this from DroneKit on the shared
machine, substituting its commit for HEAD.

```bash
bash Experiments/gate.sh HEAD
```

The wrapper runs the rounded team's offline `bias/gate` under the compile
queue in this worktree. It stages their instrumented F snapshot and restores
four missing ScanSim link targets from the same harness revision. The only
change to their script is the scratch directory. The gate needs the local
`~/.cache/drone-scan/out/rounded/bias` files and the shared codec environment.
It runs `batch.py` on home 1 with harness 2df255520, tracker and simulator
70fe4e803, explorer 2db0eaff8, phone delivery and realistic readings.
Only the wishes are scripted. The images, controller readings, tracker, map
and return budget still come through the harness.

Read `gate.json` in the printed run directory under `gate-<commit>`. Inspect
the worker log, ticks and batch summary alongside it. The 125 s batch is
deliberately truncated. Its whole-flight safety check requires touchdown and
its motion check requires 20 m. Neither can pass a successful 12 m probe.

The local check starts at the first flying tick. It requires both 1,200-tick
windows, continuous flight without a landing flag or action, no contact and
no reported position error beyond its bound. Hover requires neutral sticks.
The twelve 5 s legs alternate world −Z and +Z at 0.2 m/s. For this fixture
each leg must receive a forward-axis command in the requested direction
and make net progress in that direction. Compare commands at single precision
with a full forward stick of 3 m/s. The log separately reports refusals,
camera lock and actual LAND commands. A recoverable landing flag still fails
this check. Simulation truth is read only after the flight.

## Recorded result for both landing guards

The two runs produced identical counts and displacements. The check failed for
both d9b72dbfb and 494b258d9. Each completed all 2,400 ticks with usable camera
lock, zero contact, zero position-bound overruns and zero LAND commands.

| Window | Ticks | Nonzero forward | Explorer | Stale | Blocked | Takeoff | Landing flag |
| ------ | ----: | --------------: | -------: | ----: | ------: | ------: | -----------: |
| Hover  | 1,200 |               0 |    1,005 |   147 |      47 |       1 |           21 |
| Legs   | 1,200 |             303 |      303 |   566 |     331 |       0 |          204 |

Hover moved at most 3.76 cm horizontally. Each 100-tick leg received 6, 2, 4, 2,
7, 11, 11, 20, 25, 57, 71 and 87 nonzero forward-axis commands respectively.
Net progress on legs 2 and 4 was −3.4 and −7.4 mm. All 42 stale intervals began
above 20 cm height disagreement. The first was 20.56 cm at hover time 47.15 s.
Height mismatch also appeared in 262 blocked leg ticks. Reacquisition requires
0.2 s of consistent fixes, so a later good frame can still be held. The first
landing flag came at 52.70 s. All 225 flags were recoverable stale holds with
`landingSiteUnverified`. None authorized LAND. The 125 s batch ended in flight
at 83% battery. The drift exception did not change this probe.

## Reading overlapping refusals

For each window, `blocks.first` counts each blocked tick once in F's
`Refusal.swift` order. `blocks.all` includes simultaneous causes, so the
counts can add up to more than the number blocked. Height mismatch takes
precedence in the harness. The movement limit in metres is
`0.10 + min(0.10, 2 * pose.error)`. The two medians use just the height
refusals with a recoverable camera error from the capture radius above
its 3 cm floor. Check `height_pairs` against the number of height refusals.
