# Autonomous drone scanning

"Scan this space", and a drone does. Neo 2 first, many models later. Harrison's ask of 2026-12-30:
implement everything fully, beautiful and seamless, as much in parallel as possible.

## The scan, as the person lives it

1. **Spin.** Turn on the spot with the iPhone. The LiDAR scan gives true size, ceiling,
   obstacles and the launch spot. Apply the same privacy check before every upload.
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
  No image of a person may leave the phone, including spin, preview and full files.
  Withhold uncertain frames. Keep people out of the 3D scan and permanent obstacles.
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

## Made for the real drone

The owner, 2027-01-01 17:49 UTC: "make sure it will actually map onto the real drone system and be
useful after 'sim to real' across all domains".

1. No stated error shrinks on simulation alone. On the one real recording so far (TUM Freiburg1 xyz)
   the true distance error was 10.17% against 7.79% stated.
2. Every tracker and distance version passes the same test on real recordings first: rooms, halls and
   open air, as far as licences allow.
3. One file holds every simulator assumption with its source, best and worst value and the bench test
   that replaces it. Flights read it, so measured values need no code change.
4. A result counts only if it also holds at the worst values.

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

## Recorded scenes

Paper calculation from `~/.cache/drone-scan/out/f/people/{scenario}/home-{seed}/`.
Use `3dd95fc4e:tools/drone/e2e/PEOPLE-SMOKE.md`, harness `594a12eeb`, simulator
`4fa974f85`, guard `1d917cd54`. No person checks, phone flight poses or landings recorded.
All use layout 1 with pad at room centre. Maximum horizontal displacement was 0.094 m.

**First possible phone alert in recording seconds.** Three hypothetical level cameras.
In metres (right, up, back), hand (1.5, 1.38, 0.85) aims at pad azimuth, pad stand
(0.75, 1.1, −0.32) towards (x,z) = (0,1), door stand (−0.9, 1.35, 1.95) towards (0,−3.2).
A dash means no qualifying view. 0.34 precedes every lift. Two lists crossing then rear.

| Scenario | Seed | Prefix s |        Hand |      Pad |        Door | Recorded hit s |
| -------- | ---: | -------: | ----------: | -------: | ----------: | -------------: |
| empty    |    8 |        6 |           — |        — |           — |              — |
| sitting  |    9 |        9 |           — |        — |        0.34 |              — |
| standing |    1 |        8 |        0.34 |        — |        0.34 |              — |
| past     |   11 |       14 |        0.34 |        — |        0.34 |              — |
| rise     |   10 |       16 |        0.34 |        — |        0.34 |              — |
| door     |    2 |       14 |        6.44 |        — |        5.74 |              — |
| behind   |    7 |       12 |        7.54 |     0.34 |        7.34 |          9.732 |
| side     |   12 |       13 |        0.34 |        — |        0.34 |          4.823 |
| below    |   13 |       14 |        0.34 |        — |        0.34 |              — |
| child    |   14 |       13 |        4.74 |        — |        0.34 |              — |
| run      |    6 |       11 |        4.24 |        — |        0.34 |              — |
| sit-down |    3 |       15 |        8.14 |        — |        0.34 |              — |
| two      |    4 |       12 | 0.34 / 5.24 | — / 0.34 | 0.34 / 5.14 |          6.097 |
| dog      |   15 |       14 |           — |        — |           — |              — |

Project `people.json` from lift using `apps/ios/Modules/DroneKit/Sources/Simulated/People.swift`
at the simulator ref above. Its walk and run settings top out at 0.85 + 0.55 = 1.4 and
1.7 + 0.3 = 2 m/s. Assume 640 × 360, 70° × 43°,
f = 320/tan(35°) ≈ 457 px. Require 40 px between torso centreline points 0.15 and 0.60 m
above hip at adult scale. Axial range ≤457 × 0.45/40 = 5.14 m, child × 1.1/1.76 = 3.21 m.
Dog body spans 0.16–0.38 m and needs a separate detector. Check both ends and midpoint for
occlusion by hull and second body box, plus both jamb faces from `site.json` and `World.swift`.
Furniture, cropping, light and hand motion can undo these estimates. Sample from 0.25 s
every 100 ms, add 40 ms inference and
50 ms to guard. Allow up to 190 ms plus camera age on a first hit. No bound on misses.
The door view leads contact by 2.39 s in behind, 4.48 in side and 0.96 for the rear walker
in two. The first walker already blocks lift. Requiring 80 px instead halves the range,
cuts door-view vetoes from ten to one and misses the doorway entrant altogether.

Sweep scripted boxes against half-extents (0.14, 0.06, 0.14) between 50 ms `ticks.jsonl`
truth samples. First hits match `encounter.json` within 1 ms. All started at ≤0.05 m/s.
Behind and side entered aircraft view only afterwards. Estimate relative speed from segment
velocity minus limb velocity, energy = 0.08 × speed² J for 160 g. Behind **0.315 m/s, 0.008 J**,
side **1.313, 0.138**, two **0.730, 0.043**. Excludes spinning blades and deformation.

### What changes on those traces

Isolate each idea. Count a pre-lift alert as a veto. Preserve later paths to give no credit
for untested avoidance. Assume the operator separately protected. Lost seconds sum vetoed
lift-to-last-tick windows out of 155.35 s. Actual time to equal coverage is unknown.

| Measure                                  | Remaining first hits / 14      | Cost or reason                                                                               |
| ---------------------------------------- | ------------------------------ | -------------------------------------------------------------------------------------------- |
| Door-facing phone                        | 1, behind                      | 10 vetoes, 115.25 s. Hand view alone vetoes 6 (71.3 s), pad stand 2 (21.05 s).               |
| 1.9 m waiting height                     | 1, side                        | Extra round trip from 1.3 at 0.5 takes 2 × 0.6/0.5 = 2.4 s per cycle.                        |
| Door strip                               | 0 flown, all 14 blocked        | Centre pad touches every strip, all 155.35 s lost. Closing the door alone leaves all 3 hits. |
| Sound and light                          | 3                              | No assumed response or added wait.                                                           |
| Door view + shut door + 1.9 m + warnings | 0 in 4 starts at 0.5 m/s climb | Same 10 vetoes plus 4 × 2.4 = 9.6 s for one cycle each. Open unwatched door blocks all.      |

At fixed 1.9 m the side hit is 1.313 m/s, 0.138 J. Include the climb by substituting
height = min(1.9, 0.06 + rate × seconds since lift), keeping horizontal paths. Each cell
gives first contact in m/s and J. This assumes uninterrupted ascent solely to test geometry.

| Rate m/s | Behind        | Below         | Side          | Two           |
| -------: | ------------- | ------------- | ------------- | ------------- |
|     0.20 | 0.372 / 0.011 | 0.691 / 0.038 | 1.328 / 0.141 | 0.757 / 0.046 |
|     0.35 | —             | —             | 1.358 / 0.147 | 0.810 / 0.052 |
|     0.50 | —             | —             | 1.405 / 0.158 | —             |

At 0.20 even the combined comparison retains behind. An immediate hold on its 7.34 s
alert leaves the drone at 0.06 + 0.20 × (7.34 − 2.25) = 1.078 m, still in the torso path.
At 0.50 the side hit comes at 4.736 s even aiming for 2.4 m. Never speed up to escape.
The [holder, landing and hardware requirements](PEOPLE.md#a-second-view-and-less-overlap)
still block real flight. One centred pad and selected scripts cannot estimate risk, false
alarms, detector accuracy, real reach or full scan cost.

## Simulator brief after the guard fix

1. Reproduce the pinned 14, then compare the fixed guard alone, each measure and all together.
   Run matching prefixes and full flights to landing. Keep Simulated labels and every refusal.
2. Add 100 paired seeds 0–99. Use tens digit for walk-in, seated, rising, door, running child,
   two entrants, pet, raised reach, pad intrusion or empty. Units 0–7 give eight bearings
   45° apart, 8–9 repeat rear and side behind occluders. Rotate entry geometry accordingly.
   Balance ceiling, doors including open plan, stature, lighting, timing and held/set-down
   phone poses across seeds. Vary pad position. Inject heat, missed frames, link loss and forced descent.
   Compare fixed heights and ceiling minus 30 cm only where proved. Include climbs and close views.
3. Enforce 0.20, 0.35 and 0.50 m/s everywhere even unseen (500, 286, 200 s per 100 m).
   Slow early. Stop, hold and alert on sight. Keep braking on. Retreat only through freshly
   proved air away from everyone. Apply [all restart and exclusion rules](PEOPLE.md).
   Never pass script truth to control. No people in 3D, permanent obstacles or transmitted
   frames. See vacated air free again. Score privacy leaks and falsely open or stale cells.
4. Log each subject's visibility, detection, brake, escape and every swept hit by body part,
   both velocity vectors including rotation, relative and closing speed, energy and rotor state.
   Every contact fails. Compare equal coverage, time, holds, batteries, ranges, landmark loss,
   refusals and safe landings. Count incomplete scans separately. No hardware credit.
