# Room tour flight comparison

Simulation only. **The first pass did not finish in any 120-second prefix.** The live proof and camera limits leave a large gap from [the proposed passes](ROOM-SCANS.md). Neither real-parts run obtained a qualifying pair. Keep the switch off by default. No hardware, large-site flights or cloud runs.

## Six local prefixes

The same binary flew two different layouts. F used its starting-room drawing through normal preview and confirmation, own walls, realistic readings, the standard simulated phone scan, scan person follow and no landing answer. The experiment clips the independent 3D judge at the room boundary. Close is the confirmed room's horizontal 2.5 mm/pixel score. The aircraft never gets truth geometry from the judge. The two ceiling modes are diagnostic upper-bound experiments. All replaces depth, pose and guard in F while retaining explorer admission. Map replaces depth only. Real uses all three specified components.

| Parts | homes |  3D % | Close % |     m | Moving s | Hover s | Blocked s | Stale s | Ground + takeoff s | Contacts |
| ----- | ----: | ----: | ------: | ----: | -------: | ------: | --------: | ------: | -----------------: | -------: |
| All   |     1 | 79.76 |   43.33 | 15.62 |    45.60 |   71.20 |         0 |       0 |               3.20 |        0 |
| All   |     3 | 68.33 |   66.97 |  7.93 |    29.45 |   87.35 |         0 |       0 |               3.20 |        0 |
| Map   |     1 | 18.20 |   19.09 |  4.71 |    16.00 |   82.75 |      9.70 |    8.40 |               3.20 |        0 |
| Map   |     3 |     0 |       0 |  2.12 |     3.50 |  100.90 |      4.75 |    6.95 |               3.95 |        0 |
| Real  |     1 |     0 |       0 |  2.09 |     3.20 |  103.60 |      4.90 |    5.10 |               3.20 |        0 |
| Real  |     3 |     0 |       0 |  1.86 |     1.80 |  102.90 |      3.90 |    7.50 |               3.95 |        0 |

All runs used `--seconds 120`. F logs one extra 50 ms interval on both Map runs and Real 3. No run completed landing within the prefix. Metres integrate 3D truth positions while flying, including drift. Assign the interval starting at each tick once. Count aircraft phases first, then guard refusals, then accepted speed above 0.05 m/s, then hover by purpose. Turning in place is hover. A refusal can occur while coasting.

| Hover seconds       | All 1 | All 3 | Map 1 | Map 3 | Real 1 | Real 3 |
| ------------------- | ----: | ----: | ----: | ----: | -----: | -----: |
| Settle after launch |  0.60 |  0.50 |  0.60 |  0.25 |   0.60 |   0.25 |
| Settle for motion   |  8.90 |  8.60 |  8.20 |  6.30 |   4.60 |   4.25 |
| Bearing             | 46.85 | 65.45 |  1.50 |  7.20 |  12.20 |   3.70 |
| Pitch               |  2.35 |  0.20 |     0 |     0 |      0 |      0 |
| Overview handoff    |  1.35 |  1.85 |     0 |     0 |      0 |      0 |
| Capture             |  2.90 |  1.35 |     0 |     0 |      0 |      0 |
| Brake               |  0.10 |  0.25 |     0 |     0 |      0 |      0 |
| Leg proof           |  4.60 |  0.20 |     0 | 11.20 |  21.75 |   5.50 |
| Pad route proof     |     0 |     0 |     0 |  1.00 |   4.00 |   0.75 |
| Landmark check      |  2.10 |  6.20 |     0 |     0 |   0.50 |      0 |
| Recover bearing     |  1.45 |  2.75 |     0 |  0.10 |   1.70 |      0 |
| Await fix           |     0 |     0 |  2.30 |  5.25 |   0.20 |   4.80 |
| Return              |     0 |     0 | 14.25 |  8.35 |  10.65 |   3.45 |
| Pad inspection      |     0 |     0 | 13.60 | 13.55 |  13.00 |  13.20 |
| Landing request     |     0 |     0 | 42.30 | 47.70 |  34.40 |  67.00 |

F can list multiple conditions per refusal. Use the first recorded condition to avoid charging one interval twice. A blank list stays unspecified. Neither All run had a refusal.

| Refused seconds                  | Map 1 | Map 3 | Real 1 | Real 3 |
| -------------------------------- | ----: | ----: | -----: | -----: |
| Blocked, controller direction    |  4.25 |  1.55 |   1.30 |   0.25 |
| Blocked, visual direction        |     0 |  0.10 |      0 |      0 |
| Blocked, hover space unproved    |  3.30 |  1.75 |   0.65 |   2.95 |
| Blocked, clearance against error |  0.30 |  0.10 |      0 |   0.10 |
| Blocked, controller brake        |  0.10 |  0.20 |   0.10 |   0.20 |
| Blocked, visual brake            |  0.55 |  0.75 |   0.40 |   0.40 |
| Blocked, height mismatch         |  0.80 |  0.30 |   2.45 |      0 |
| Blocked, brake outside envelope  |  0.10 |     0 |      0 |      0 |
| Blocked, outside envelope        |  0.30 |     0 |      0 |      0 |
| Stale, landing latched           |  0.85 |  0.60 |   0.75 |   0.30 |
| Stale, other                     |  2.75 |  3.70 |   2.10 |   5.75 |
| Stale, unspecified               |  4.80 |  2.65 |   2.25 |   1.45 |

## Why the projection missed

- **All.** The kind-scan offline first passes for these layouts project 95.93% and 94.60% at 95.1 s and 82.7 s. Live initial proposals had 25 and 31 views, versus 26 and 27 offline. The flight uses F's map and mesh in addition to the sketch. A nominal 0.5 m/s route with concurrent tilt omits stops, loss of support, extra bearings and the time to prove corners. The first implementation abandoned both baselines as the moving stop box expanded. The next lost the wall bearing. Grouping directions at three proved positions and recovering tilt at rest brought coverage to 79.76% and 68.33%. Of 42 possible band endpoints per room, 17 and 21 completed at 54.90 and 71.05 s. The remaining time went to infill. Across the prefix 6 and 18 aims were interrupted by landmark loss. The tight triangle on home 3 spanned only 0.79 m in Z. At 100 s the scores were still 64.3% and 52.0%. The local cap cut off both tours. No flown detail pass can be claimed.
- **Map.** Confidence at the return decision fell to 0.741 and 0.579 at 32.20 and 39.65 s, below the 0.75 approach gate. Maximum horizontal distances were 1.06 and 0.32 m. The guard still owned the landing decision.
- **Real.** At 52.70 and 26.60 s the current box fit where the drone was, but the same half-widths of 0.861 and 0.875 m no longer fit above the pad. The survey stopped. Maximum horizontal distances were 0.34 and 0.19 m. The harness logged unanswered landing questions at 82.10 and 46.60 s. The planner cannot turn an unanswered question into descent permission.

## What runs

`DRONE_ROOM_TOUR=1` selects the simulated, tracker-aware confirmed rectangular room path. Wide missions retain WidePass. The room path checks approach, station precision, continuous outward and reverse sweeps, the pad route, brake speed, budget, projected landmark support and gimbal limits before issuing a leg. Recheck on each update. DriftControl and FlightGuard still decide motion. A failed look can only schedule a later view. Volume retains sole ownership of clearance. The harness's perfect-depth adapter updates Survey directly, bypassing the ordinary sketch update in `observe`.

Charge yaw, tilt at 0.16 rad/s, travel and 3 s for a station, alongside the existing reserve and return allowance. The clock permits 2 s without progress, 1 s on failed leg evidence, 2 s for the pad box and up to 10 s to find a supported tilt without yaw or translation. Retire an unavailable proposal and try the rest. A safety return and landing are mandatory once started. Their waits belong to the existing recovery, pad and guard paths. The live implementation uses direct pad routes and conservative retrace, with a bounded set of alternate viewpoints. It does not implement the full design's general multi-route graph or saved tour across batteries.

## Replay

Explorer 005215afa, harness cc0af8577 (includes 39793d9de), guard 1d917cd54, tracker 165ab6ec4, simulator f302b3e0a, ground 829b2b1cb. Frame audit passed with 108 async frames, 3,553 accesses and zero outside. Both 12 s switch-off tick files matched 881c92df5 byte for byte. The full Swift gate passed 124 tests. The measured replay passed separately.

On a provisioned Linux CPU cloud worker with the F Python environment, Swift, local git objects and the shared compile wrapper, run from the repo root. Set COMPILE if the wrapper is elsewhere. Use a fresh directory. Each stage uses the same pilot, one battery per job. Inspect All before continuing. No upload, push or compute provisioning is performed.

```bash
tour=apps/ios/Modules/DroneExplore/Offline/cloud.sh
out="$PWD/out/room-005215afa"
"$tour" "$out" build
"$tour" "$out" all
# Inspect the coverage and interruptions before continuing.
"$tour" "$out" map
"$tour" "$out" real
```

Each folder contains ticks.jsonl, seconds.csv, outcome.json and worker.log. ROOM_END gives the pass boundary. The reporter pairs it with the last ROOM_SCORE. With no ROOM_END report the prefix only. The [complete offline table](ROOM-SCANS.csv) includes all 16 sites and all damage cases.
