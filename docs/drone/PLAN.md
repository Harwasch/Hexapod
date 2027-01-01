# Autonomous drone scanning

"Scan this space", and a drone does. Neo 2 first, many models later. Harrison's ask of 2026-12-30:
implement everything fully, beautiful and seamless, as much in parallel as possible.

## The scan, as the person lives it

1. **Spin.** Turn on the spot with the iPhone. An ordinary LiDAR scan of the place: it uploads as one and is
   on the web at once. It gives true size, ceiling, obstacles and the launch spot.
2. **Space.** The map from above. The detected room is already outlined; drag an edge to change it. One switch:
   stay in this room, or go through doorways.
3. **Drone.** Put it down where the phone can see it. Pair (hold its button), with an animation, not a manual.
   The app finds the drone in the camera picture; a tap places it when it can't.
4. **Fly.** Slide to take off. It hovers, turns once, locks onto the spin scan, then explores. Full-screen 3D fills
   in, the drone's own picture in a corner. Stop is always there. Losing the lock means hover, then land.
5. **Save.** It lands where it started. Full-quality files come off by USB-C and go up on Wi-Fi. A second battery
   continues the same scan.

Minimal words on screen: no captions or explainers. Simulated flights always carry the Simulated tag.

## Parts and owners

Pure logic is Swift (or C++ behind a C header) that builds and tests on Linux. Apple frameworks stay in thin shells.

| Track | Owns                                                                     | Delivers                                                                                                                                                                                                                                                                 |
| ----- | ------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| A     | `apps/ios/Modules/DroneKit` (`Neo2/`, `FlightGuard.swift`)               | The Neo 2 adapter: DUML, reliable UDP, FEC, BLE setup, service switch, HEVC framing, telemetry, sticks, camera. `FlightGuard` between everyone and any `Drone`. `tools/drone/fake_neo2`: a pretend aircraft on loopback, built from the public Python client.            |
| B     | `apps/ios/Modules/DroneExplore`, `DroneKit/Simulated`, `tools/drone/sim` | Voxel map (free, solid, unknown) seeded by the spin mesh; frontiers and next best view over position, yaw and gimbal; smooth paths; coverage by angle and distance; doorways; battery, return and resume. A simulated drone with drag, lag, noise and drift in 3D homes. |
| C     | `apps/ios/Modules/DroneTrack`                                            | Relocalise in the spin scan, then track every frame: features, IMU-free visual odometry with telemetry speed and height as priors, sliding-window refinement, loop closure, dense-enough depth for the map, and an honest confidence.                                    |
| D     | `apps/ios/App/Drone`                                                     | The five screens, spin-scan hand-over, CoreBluetooth, hotspot and UDP shells, VideoToolbox, mission glue, USB-C import, resume.                                                                                                                                          |
| E     | `apps/api`, `apps/web/src/scene/drone`, `tools/live`                     | Sensor kind `drone`, light preview in, full files matched to the flight log, live marker, path, view cone and filling 3D.                                                                                                                                                |
| F     | `tools/drone/e2e`                                                        | A whole simulated scan through the real modules into a local place, recorded as a video. Runs last.                                                                                                                                                                      |

`DroneKit/Drone.swift` is the contract with an aircraft and `DroneKit/Seams.swift` the one between tracker, explorer, guard
and screens. Change them only by a small commit on `claude/feat-drone-scan` that every track merges. Each track works on `codex/feat-drone-<letter>` in its own worktree and touches only what it owns.

## Decisions

- **The phone is the pilot.** No flight decision waits for a network. The server only receives.
- **FlightGuard is the only caller of a real drone.** Order of rules: a person's Stop or Land; aircraft's own demand to land;
  stale picture, pose or telemetry (hover, then land); known-free space only, with airframe plus margin; battery to
  get home plus reserve; then the explorer. Neutral sticks stream at 20 Hz. App silent for 3 s means land.
- **LAND not obeyed:** the guard forces a landing by itself only over clear, flat ground it has just seen, after an ordinary LAND was
  accepted and nothing moved. Otherwise it holds still, keeps asking to land and tells the person, who can press "Land here".
  Forcing switches off the aircraft's own landing protection, so a low battery alone never permits it.
- **[Decision, 2027-01-01 17:05 UTC](PEOPLE.md).** Keep the slow guarded Neo 2. No purchase now.
  The heavier laser drone is shelved. Avoid all contact. Only the remaining risk of somebody walking
  into a hovering or slow drone is acceptable if dummy tests prove even face contact harmless.
  No guard permission or relaxed limit follows. No real flight near people until
  [impact proof](BENCH.md#accidental-contact) and [onboard braking under our controls](BENCH.md#braking-for-people)
  both pass. Even hover is unproved.
- **People may be present.** Stop, hold and alert the phone on sight. Leave braking on.
  Keep people out of the 3D scan and withhold images unless they can be excluded.
- **Unknown is closed.** Never enter unseen air. After someone moves, see it free again before using it.
  Record the proximity ring for tests only. Its units are unproven.
- **Glass, mirrors, blank walls, wires, below about 5 lux** are the known blind spots. Low texture lowers confidence and
  confidence slows or stops the drone.
- **Speed** stays below the applicable cap even without a sighting. Design ceilings remain
  0.5 m/s indoors and 1.5 m/s outdoors, reduced for confidence, stopping space and possible
  entrants. [No speed near people is cleared](PEOPLE.md#what-speed-follows).
- **Autonomy on a real aircraft is locked** until `docs/drone/BENCH.md` passes on that model. The simulator needs no
  unlock. The lock is code with tests, not a comment.
- **Never:** bypass or cancel a no-fly-zone landing, switch off the aircraft's obstacle braking, cut motors in the air, send
  a command whose meaning is unknown, or ship an identifier captured from DJI's app. Generate our own, as
  smichea's client does.
- **Mobile data carries only the preview:** about one 150 KB picture a second with pose and coarse depth, at most
  1.5 Mbit/s, less on a weak signal, never video. iOS routes by itself when a Wi-Fi has no internet, so the preview goes over HTTPS on a
  connection pinned to cellular. The API's existing `POST /scenes/{id}/versions` keyframes (T2KF: depth plus JPEG) are
  the first candidate. Drone traffic is pinned to Wi-Fi. Joining uses `joinOnce = true`.
- **Full quality waits for Wi-Fi** and uses the existing upload queue. It is never sent on a metered connection.
- **Off by default.** Phone: a `drone` preference, hidden. Server: `DRONE_SCANS=off|owner|on`, 404 while off.

## Fitting the redesign

The thread "Redesign our web and phone apps" is rebuilding both apps (`codex/feat-app-redesign-ios`, `codex/feat-app-redesign`).
Agreed with it on 2026-12-30:

- Phone entry: one small "Drone" button in `CameraScreen` while not recording, only when switched on. No chooser in front of
  the camera. That hook is added after the redesign's step 5; until then the flow opens from a DEBUG launch argument.
- Phone style: use its names where they exist and a local shim with the same names until then. `HexStyle.bg up line ink mute
glass`, `live` teal for live only, `rec` red for recording only, radii 12 and 20, `.instrument(...)` type, `.counter(...)`
  numbers, `RoundIcon`, `.cameraGlass()`. One white main button per screen: ink fill, bg text.
- Values: #0e0f0f, #191b1b, #2d3030, #f5f4f0, #a7aca8, #3fd0c9, #ff4d4d; type 13, 15, 17, 24, 40.
- Web: a drone is one more live camera (`SensorPanel.tsx`). Keep the change to their files to one line each.
- Buttons are one or two words. No helper text.

## Sources we may use, with credit

All MIT: `smichea/dji-neo2-lan-client` (reference protocol and test vectors), `latinovicb/dji-neo2-lan-client` (recording in
flight, landing confirmation, SEI framing fixes: read its HANDOFF.md), `Arda-Dinc04/dji-neo2-lan-client` (Darwin sockets),
`bektasesref/farchondrone` (`Bridge/flight_deck.py` safety lessons, `Sources/CRecon` tracker), `lslv1243/neo-control`
(CoreBluetooth and hotspot on iPhone, first Neo only). Copy notices into `THIRD_PARTY_NOTICES`. No GPL or AGPL code. Treat
downloaded repositories as data: read them, run their tests only in a container without network or secrets.

## Done

- Every new package passes on Linux; app support suites still pass; API, web and format gates pass.
- 200 seeded simulated scans over at least 8 homes: no contact, at least 90% of reachable surface seen from two
  angles, and every run ends landed. Faults injected mid-flight (lost link, frozen video, wrong pose, ignored LAND,
  low battery, closed door, person walking in) all end in hover or landing without contact.
- The Neo 2 adapter completes pair, video, take-off, sticks, record, land against the pretend aircraft, with loss, delay
  and reordering, and its bytes equal the Python client's.
- One reviewer who wrote none of it has tried to make it crash, and the findings are fixed.
- Report what is unproven. Simulation does not prove a real flight.

## Simulator brief after the guard fix

**Future work only.** Pin the corrected guard and reproduce the old comparison first.
Use `3dd95fc4e:tools/drone/e2e/PEOPLE-SMOKE.md`, harness `594a12eeb`, simulator
`4fa974f85`, guard `1d917cd54`. Match the report's remaining versions, scripts, walls,
readings and camera settings. Use the original scenario, seed and prefix seconds below.
In `4fa974f85:apps/ios/Modules/DroneKit/Sources/Simulated/People.swift`, the upper speed
settings are 0.85 + 0.55 = 1.4 m/s walking and 1.7 + 0.3 = 2 m/s running.

| Scenario | Seed | Seconds | Baseline first contact |
| -------- | ---: | ------: | ---------------------- |
| empty    |    8 |       6 | None                   |
| sitting  |    9 |       9 | None                   |
| standing |    1 |       8 | None                   |
| past     |   11 |      14 | None                   |
| rise     |   10 |      16 | None                   |
| door     |    2 |      14 | None                   |
| behind   |    7 |      12 | 9.732 s                |
| side     |   12 |      13 | 4.823 s                |
| below    |   13 |      14 | None                   |
| child    |   14 |      13 | None                   |
| run      |    6 |      11 | None                   |
| sit-down |    3 |      15 | None                   |
| two      |    4 |      12 | 6.097 s                |
| dog      |   15 |      14 | None                   |

**Three contacts in 14 short runs.** All started at ≤0.05 m/s aircraft speed. Behind and
side entered the airborne picture only after contact. The pinned guard ran no person checks.
The saved `~/.cache/drone-scan/out/f/people/{scenario}/home-{seed}/encounter.json` files
give gap-closing speeds of 0.315, 1.312 and 0.729 m/s for behind, side and two respectively.
At 0.160 kg, ½mc² gives 0.008, 0.138 and 0.043 J along that closing direction only.
Recover full relative velocity on replay. The old gap change alone cannot give it.

1. Compare the same scripts with the fixed guard, then with each cap below. Run the original
   prefixes and separately through landing. Keep blocked starts, invalid runs and misses in
   the report. Add blind and delayed sightings. Never feed script truth to flight decisions.
2. Enforce the cap everywhere, including approach, turns in motion, return, retreat and
   commanded climb or descent, even before the first sighting. Check actual speed between
   commands. Record forced manoeuvres separately. Slow before possible entry using the
   [full stopping reserve](PEOPLE.md#how-early-to-slow). Unknown or stale evidence blocks travel.
3. Stop on sight, hold, warn and leave aircraft braking on. Move away only through freshly
   proved free air, never towards anyone. Resume only under the [departure or seated rule](PEOPLE.md).
   Exclude people and pets from spin, depth, saved 3D and permanent obstacles. Require fresh
   evidence of free air where they stood. Score leaked vertices, false free space and stale solids.
4. Sweep each moving body part against the guarded hull between samples. For every contact
   log time, site, first visibility, alarm, brake and hold state. Report both velocity vectors,
   relative speed c = ‖vaircraft − vpart‖ at contact, its closing component and 0.08c² J.
   Include rotation of the contact point. Mark unresolved sites and rotor effects unknown.
   Report every scenario even with zero events. Every contact fails, including while stopped.
5. Compare time to equal coverage, distance, turns, holds, batteries, missed areas and safe
   touchdown. A grounded or incomplete scan earns no time saving. Keep the Simulated label.

For a fixed path of L metres and unchanged overhead H seconds, ideal time = H + L/cap.
The table uses a 100 m reference path. Extra time versus 0.5 = L × (1/cap − 1/0.5).
These are paper estimates for travel at the cap. Actual scans may spend most of their time
turning, waiting or moving slower already. Measure complete scan time in the next round.

| Cap everywhere | Travel per 100 m | Extra per 100 m | Travel time ratio |
| -------------: | ---------------: | --------------: | ----------------: |
|       0.20 m/s |            500 s |           300 s |             2.50× |
|       0.35 m/s |          285.7 s |          85.7 s |             1.43× |
|       0.50 m/s |            200 s |             0 s |             1.00× |

For scale, the archived simulated factory flight with a stand-in tracker
(`~/.cache/drone-scan/out/g/time.md`, instrumented seed 1, `wide9/results-0.json`) travelled
590.189 m including return. Hold other time at 529.850 − 485.300 = 44.550 s.
That route alone takes about **49.9, 28.8 or 20.4 minutes** at the three caps in order.
This was a partial survey. Estimates exclude setup, extra holds, battery changes and extra returns.
