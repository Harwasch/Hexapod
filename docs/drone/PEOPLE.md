# Flying in a room with people

**Parked, 2027-01-01 17:41 UTC.** The owner: "Just assuming people will stay away and keep
themselves safe". That is now the design assumption for people in the room. The phone as a second
eye, hovering above head height, the 100 walk-ins and the detection ranges are parked. The dummy
tests stay written down and no longer hold up the simulation work. Nothing built is loosened:
avoiding, stopping, the alarm under the drone and the "Clear to land?" question stay. This
clears no real flight.

**Even hover is unproved. No speed near people is cleared.** Someone walking at 1.4 m/s
into a hovering 0.160 kg aircraft still brings ½ × 0.160 × 1.4² = 0.157 J of relative
motion, before counting spinning blades. There is no demonstrated harmless limit for the face.

**Decision, 2027-01-01 17:05 UTC.** Keep the slow, guarded Neo 2. No purchase now.
The heavier laser aircraft is shelved. The earlier comparison remains in
`2572c631a:docs/drone/PEOPLE.md`. If proof fails, keep using the phone scan.
Accept only the residual risk of somebody walking
into a hovering or slow aircraft **if dummy tests prove even a facial bump harmless**.
The guard must avoid every contact. Never trade away speed limits, distance, braking or hold.
No real flight near people until [impact proof](BENCH.md#accidental-contact) and
[onboard braking under our controls](BENCH.md#braking-for-people) both pass. Autonomy stays locked.
**Seeing nobody never proves that nobody is there.** Checking a room once cannot clear the next second.

## What the phone and aircraft must do

- Keep obstacle braking on throughout. One possible person, pet or aircraft obstacle alert is enough.
  Cancel travel, including return and held orders. Brake, hold while safe, send neutral at 20 Hz
  and alert the phone immediately, including direction if known. Never wait for a second frame.
  Missing, stale or frozen pictures, detection, position or safety reports also stop travel.
  Preserve [Stop, Land, mandatory landing and link-loss protection](PLAN.md).
- If someone keeps approaching, hovering alone cannot protect them. Move away only along a freshly
  proved clear path, including the entire stop, never towards anyone. No blind reverse, climb or descent.
  Without that path, hold, warn the pilot to keep people back and seek a verified landing site.
  If continued separation through landing cannot be assured, do not launch or enter that space.
- Resume only after confirming that each person has left or sits still and remains tracked
  beyond a measured distance. Recheck the route and braking first. A lost track is unresolved.
  Any new movement stops travel again. Wait for pets to leave. No seated distance is approved yet.
- Keep people and pets out of the 3D model, even when still. No picture containing a person
  leaves the phone. Drop affected or uncertain frames from spin, preview, logs and exports.
  Mask associated depth before fusion. Keep detection local. Block unfiltered upload paths.
  Mark their space and anything hidden behind them as unknown for travel. Never save a person as
  a permanent obstacle. Only fresh observations of free air can reopen it. Time alone cannot.

## What can give warning

The aircraft sends one live view. The phone's earlier LiDAR spin cannot watch the room. Look for partial
bodies as well as whole ones. A human detector gives no pet coverage. No detector is validated here.
At 1.5 m high, level, the [uncalibrated preview](../../apps/ios/Modules/DroneKit/Sources/DroneKit/Neo2/Neo2Drone.swift)
with vertical focal length 0.98 frames cuts off everything below about 0.99 m at 1 m distance.
The aircraft may sense a surface without knowing what it is. Its distance ring has unverified units.
Every row requires the stop, hold and phone alert above. S and W are distances in the next table.

| Encounter                        | Possible warning                                                          | Distance to allow and what still fails                                                                               |
| -------------------------------- | ------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------- |
| Sitting                          | Phone sees head or torso. Vision or front laser may see chair first.      | S while still. Reserve W for rising. Hold until the seated rule passes. Furniture can hide a reach.                  |
| Standing                         | Phone sees body or legs. Aircraft may see a broad surface.                | S now, W for a first step. Stay stopped even if they stand still. Plain clothes may vanish.                          |
| Walking past                     | Phone may see a crossing. Give side vision no credit for walkers.         | Allow W from either side of the whole path. Wait for the crossing to clear. A person can pass between pictures.      |
| Entering a door                  | Phone or front laser might catch a shoulder beyond the jamb.              | Keep W from the nearest possible emergence. Hold short if unseen. A wall range says nothing about the hidden step.   |
| Child                            | Phone may see a small head. Downward infrared may see a surface below.    | Block flight over them. W covers walking only. Low, crawling or running children and reaching hands remain unproved. |
| Pet                              | A separate animal detector might see it. Low returns may look like floor. | Hold for exit. W only up to 1.4 m/s. A dash or jump has no proved bound.                                             |
| Behind or beside, out of picture | Vision excludes walkers. No rear or side laser.                           | No phone deadline. Require a measured onboard stop and alert even in hover. Neither is proved.                       |

No scan camera angle or phone model can recover an unseen approach, a body below the frame or a
miss between frames. Only independent onboard sensing and braking here or on another aircraft
can cover those gaps. No camera sees through a closed wall. Refuse a blind corner with too little
room even if the aircraft passes every open approach. The [80 cm test doorway](../../apps/ios/Modules/DroneKit/Clearance.md)
already fails the clearance check without people.

## How far both can travel before rest

[Doorway replay](../../apps/ios/Modules/DroneKit/Clearance.md) used the real tracker on simulated
pictures. Age since receipt was 74 ms median, 91 ms at the 95th percentile. [Desktop tracking](../../apps/ios/Modules/DroneTrack/README.md)
took up to 43.62 ms in seeded replays. Neither measures phone detection or aircraft response.

Use the phone budget, range age and step example from `1ebfa8a8c:docs/drone/PEOPLE.md`.
On a first-look hit, allow 100 ms to a picture, 85 for transmission and decode, 40 for detection
and 50 to send neutral, totalling 275 ms. Keep the earlier 150 ms data age allowance and the full
[350 ms reaction reserve](../../apps/ios/Modules/DroneKit/Draught.md) even if they overlap.
That gives T = 0.775 s (0.716 s using the replay's 91 ms instead). The separate sender test
requires neutral within 150 + 100 ms after the last moving input. None is a measured flight limit.

Use the stressed 0.9 m/s² brake and steady speed v until braking. Time t = T + v/0.9.
Aircraft travel S = vT + v²/1.8. An approach at u adds ut. W = S + 1.4t bounds closing
from any angle for u up to 1.4 m/s. Hover shows time exposed even without aircraft travel.

| v m/s |   t s | S m, still person | Walker m | W m, both | W m with 91 ms age |
| ----: | ----: | ----------------: | -------: | --------: | -----------------: |
|   0.0 | 0.775 |             0.000 |    1.085 |     1.085 |              1.002 |
|   0.1 | 0.886 |             0.083 |    1.241 |     1.324 |              1.235 |
|   0.2 | 0.997 |             0.177 |    1.396 |     1.573 |              1.479 |
|   0.3 | 1.108 |             0.283 |    1.552 |     1.834 |              1.734 |
|   0.4 | 1.219 |             0.399 |    1.707 |     2.106 |              2.000 |
|   0.5 | 1.331 |             0.526 |    1.863 |     2.389 |              2.277 |

These rounded sums are **motion only**. A 0.50 s old range costs another (v + u) × 0.50 m,
taking 2.389 to 3.339 m at top speed. A step 1 m ahead of that wall takes it to 4.339 m.
Do not assume that step is bounded. Add the swept hull, at least 8 cm stand-off, reach, drift,
wash, pose, speed and range errors and protection after rest. Keep stricter guard checks.
A missed first look has no time bound. For blind approaches substitute measured aircraft travel
plus 1.4 × measured seconds from first exposure to onboard stop. Include time to block new motion
even in hover. Without those measurements no safe speed follows.

## What DJI documents

All external links below were checked **2027-01-01**. Figures are maker claims unless labelled.
Start with the [Neo 2 manual v1.2, 2025-12-10](https://dl.djicdn.com/downloads/DJI_Neo_2/UM/20251210/DJI_Neo_2_User_Manual_v1.2_en.pdf)
§§2–4, [specifications](https://www.dji.com/uk/neo-2/specs?set_region=GB) and [FAQ, note 1](https://www.dji.com/uk/neo-2/faq?set_region=GB).

| Direction               | Sensor and published limits                                                                                                                                        |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Front, rear, both sides | Monocular vision. Detection 0.5–15 m up to 8 m/s aircraft speed. Only front lists measurement at 0.5–10 m.                                                         |
| Above and below         | DJI lists detection 0.5–15 m up to 3 m/s. The manual describes the all-round vision unit as horizontal and up. It separately mentions downward vision for landing. |
| Front only              | LiDAR, 60° × 60°, measures 0.3–8 m above 10% reflectivity.                                                                                                         |
| Below only              | Infrared, measures 0.3–8 m above 10% reflectivity. No separate speed guarantee for either active sensor.                                                           |

Vision needs texture and **over 5 lux**, with diffuse reflectivity over 20% below. No guaranteed
minimum object size, moving-target speed, detection delay or stopping range is specified.
The manual flags extremes below 1 or above 100,000 lux, abrupt changes, blank or black surfaces,
mirrors, glass, thin wires, branches and poles. The front laser also misses glass and dark,
poorly reflecting targets. Partial vision loss can change bypass to braking. Loss of positioning
can remove precise hover and braking altogether. Stay in good daylight with a clear pilot view.

[DJI’s FAQ](https://www.dji.com/uk/neo-2/faq?set_region=GB) says “The vision system cannot detect certain objects or surfaces, including … moving obstacles (e.g., walking people, moving vehicles) …”
The manual says the aircraft cannot avoid moving people or animals in its gesture and
tracking instructions (§§3.1, 3.3). The general sensing warning also lists walkers (§4.4).
Tracking someone for a shot gives no promise of stopping for them. Keep clear of crowds.
[DJI recommends guards](https://dl.djicdn.com/downloads/DJI_Neo_2/SG/20260112/DJI_Neo_2_Motion_Fly_More_Combo_Safety_Guidelines_v1.2.pdf#page=4).
Require both guards, check every catch before flight and keep fingers clear. A loose guard can
block the front laser (manual p. 74). Guarded size is 147 × 171 × 41 mm without the transceiver,
167 × 171 × 54 mm with it. Guards cannot prevent a strike.

### Guard openings and blade speed

DJI calls the guards [full coverage](https://store.dji.com/uk/product/dji-neo-2-motion-fly-more-combo?set_region=GB).
The [manual drawings, pp. 71–74](https://dl.djicdn.com/downloads/DJI_Neo_2/UM/20251210/DJI_Neo_2_User_Manual_v1.2_en.pdf#page=71)
show removable open ribs above, spokes with gaps below and a rim around the sides.
DJI describes protection for the propellers. I found no rated opening size, clearance
under load, hair test or child finger exclusion. A strand or small finger may still get in.

Manual p. 97 lists a 46.7 g battery and a maximum 43,820 rpm. Taking the listed 55.88 mm
as propeller diameter gives a tip speed of π × 0.05588 × 43,820 / 60 ≈ **128 m/s** at that
maximum. Actual hover speed and energy in the spinning blades are unknown.
On a detected collision without a crash, palm and phone modes can auto-land (§§3.1–3.2).
The RC emergency stop on p. 39 requires pilot action. No guaranteed automatic stop at
first touch or time to blade rest was found. Never rely on one or cut motors in flight.

DJI's speed table gives horizontal maxima of 8 m/s Normal and 12 Sport or tracking.
Cine's 0.5 m/s figures are for climb and descent. No Cine horizontal limit is listed there.
No mode proves the [project cap](PLAN.md) on actual speed, including drift and overshoot.

### Which controls keep braking?

| Route                                                                                                                       | Evidence and decision                                                                                                                                                                                                         |
| --------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [Our iPhone](../../apps/ios/Modules/DroneKit/Sources/DroneKit/Neo2/Neo2Drone.swift)                                         | Bluetooth pairs. Wi-Fi carries DUML sticks over UDP with WLM QoS at 20 Hz. No DJI guarantee of Brake, alert or hold here. Prove all three on this route.                                                                      |
| [DJI Fly on Wi-Fi](https://support.dji.com/help/content?customId=01700043608&lang=en&paperDocType=ARTICLE&re=AU&spaceId=17) | DJI documents phone joysticks. No separate promise for mobile sticks or proof settings persist into our session.                                                                                                              |
| DJI remote with transceiver                                                                                                 | Normal or Cine with working vision and Brake selected is the documented baseline. Bypass can steer around. Sport, FPV Manual and Easy ACRO disable avoidance. Check goggles separately.                                       |
| Palm, gesture, tracking or return                                                                                           | No general stop guarantee. Spotlight follows the setting, ActiveTrack and orbit can bypass, return can climb. Landing protection is separate. Never force through an obstacle.                                                |
| [DJI developer products](https://developer.dji.com/)                                                                        | No Neo 2 on the [Mobile SDK list](https://developer.dji.com/doc/mobile-sdk-tutorial/en/) or documented custom flight SDK route found. Other models' virtual sticks, a simulated flight or a DJI Fly stop cannot qualify ours. |

## Accidental contact

[DJI lists](https://www.dji.com/uk/neo-2/specs?set_region=GB) takeoff mass of 151 g or 160 g with transceiver.
Count the flight battery once, already in takeoff mass. Use 160 g with guards as the working case.
The weight line omits guard status. [Manual p. 97](https://dl.djicdn.com/downloads/DJI_Neo_2/UM/20251210/DJI_Neo_2_User_Manual_v1.2_en.pdf#page=97)
lists the pair at 8.1 g. Its maximum mass entries disagree (160 and 249 g under different model
codes). Neither weighs our setup. If the guards are extra, 168.1 g raises energy by 168.1/160 − 1
≈ 5.1% and spring peaks by √(168.1/160) − 1 ≈ 2.5%. Weigh before testing.
If included, removing them on the lab rig leaves 151.9 g. A walk into hover then gives
½ × 0.1519 × 1.4² ≈ 0.149 J with direct blade access. Less mass cannot clear that hazard.

Use m = 0.160 kg. Head-on speed c = v + 1.4 m/s. For a vertical fall from rest through h metres
to contact, v = √(2 × 9.81h), ignoring drag and thrust. Walking is perpendicular, so c = √(v² + 1.4²).
Kinetic energy is ½mv² in the room and ½mc² relative to the walker. Neither measures injury.

| Travel or fall | v m/s | c m/s | Room J | Walker frame J | Peak N at c |
| -------------- | ----: | ----: | -----: | -------------: | ----------: |
| Fly            |   0.1 |   1.5 | 0.0008 |         0.1800 |      19–190 |
| Fly            |   0.2 |   1.6 | 0.0032 |         0.2048 |      20–202 |
| Fly            |   0.3 |   1.7 | 0.0072 |         0.2312 |      22–215 |
| Fly            |  0.35 |  1.75 | 0.0098 |         0.2450 |      22–221 |
| Fly            |   0.4 |   1.8 | 0.0128 |         0.2592 |      23–228 |
| Fly            |   0.5 |   1.9 | 0.0200 |         0.2888 |      24–240 |
| Fall 1.5 m     |  5.42 |  5.60 | 2.3544 |         2.5112 |      71–709 |
| Fall 2 m       |  6.26 |  6.42 | 3.1392 |         3.2960 |      81–812 |

For a square hit on a heavy target use the illustrative spring from `2572c631a`.
For example, contact times of 40 and 4 ms imply k = m(π/t)² ≈ 1 and 100 kN/m.
Peak = c√(mk), contact time = π√(m/k), about 4–40 ms. These examples cannot bound real peaks.

## What the evidence covers

**No published harmless-contact threshold found** for a guarded 160 g Neo 2, with or without
power, for any site below. No study below clears unguarded operation either. Test the actual
rim, seams and camera as well as the blades. All sources checked 2027-01-01.

### US rules and guidance

- [FAA](https://www.faa.gov/faq/do-faa-rules-and-regulations-apply-commercial-uas-or-drone-operations-conducted-indoors-only)
  says Part 107 does not apply to flights wholly inside a home. No US indoor bump limit identified.
  Reassess any outdoor leg separately.
- Outdoor comparisons only. [14 CFR 107.110](https://www.ecfr.gov/current/title-14/chapter-I/subchapter-F/part-107/subpart-D/section-107.110)
  requires Category 1 aircraft to stay ≤0.55 lb fully loaded with no exposed rotating parts that would
  lacerate skin. Mass fits. Guards alone do not prove the second part.
  [107.120](https://www.ecfr.gov/current/title-14/chapter-I/subchapter-F/part-107/subpart-D/section-107.120)
  also requires Category 2 injury severity below that of a rigid object transferring 11 ft·lbf
  (11 × 1.356 ≈ 14.9 J), with other conditions. Dividing that energy by mass gives no flight clearance.
  [FAA guidance §8.7.6](https://www.faa.gov/documentLibrary/media/Advisory_Circular/AC_107-2A.pdf#page=63)
  distinguishes a full skin cut from an abrasion. Even an abrasion fails our test.

### Other uses of published limits

| Claim and source                                                                                                                                                                          | What it actually tests                                                                                                                                                                     | Applies to us?                                                                                                                                                                  |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [ASTM F3389/F3389M-20](https://store.astm.org/f3389_f3389m-20.html)                                                                                                                       | Small aircraft blunt head impacts. Method C can use head and neck injury measures.                                                                                                         | Useful apparatus. Serious injury criteria miss scratches, eye strikes and blade cuts.                                                                                           |
| [Vehicle rule S6 and S21.5](https://www.law.cornell.edu/cfr/text/49/571.208)                                                                                                              | Head acceleration over up to 15 ms gives HIC15 limits of 700 for the adult test and 570 for the three-year-old airbag test. Neck force and bending give Nij ≤1 with dummy-specific scales. | Crash comparisons only. A passing dummy can still have a local facial injury.                                                                                                   |
| [ISO/TS 15066:2016](https://www.iso.org/standard/62996.html), [Annex A, pp. 23–25](https://files.infocentre.io/files/docs_clients/126_2007938440_3134709_ISO_TS%2015066_2016.pdf#page=29) | Industrial robots. Adult pain data and injury estimates. Quasi-static force entries include skull/forehead 130 N, jaw 65 N, rear neck 150 N, hand/fingers 140 N.                           | The standard excludes face, skull and forehead contact. **No transient face allowance.** Neck and hand figures cannot clear a throat, a cut or a child.                         |
| [EN 71-1:2014+A1:2018](https://imanor.gov.ma/wp-content/uploads/2023/05/21.8.001-EN-71-1.pdf#page=49)                                                                                     | Specified stored-energy toy projectiles above 0.08 J have a 2,500 J/m² contact-area limit.                                                                                                 | Different mechanism. [Flying toy guidance](https://www.imanor.gov.ma/wp-content/uploads/2023/05/21.8.001-EN-71-1.pdf#page=197) says §4.27 does not cover remote toys over 50 g. |
| [Eye protection test](https://www.law.cornell.edu/cfr/text/21/801.410)                                                                                                                    | A ⅝-inch steel ball drops 50 inches onto a spectacle lens to test fracture.                                                                                                                | Lens fracture gives no tolerance for a bare eye.                                                                                                                                |
| [IEC 61032](https://webstore.iec.ch/en/publication/4336) and [IEC 60335-2-23:2016 §22.103](https://webstore.iec.ch/en/publication/25059)                                                  | Enclosure access probes and hair dryer intake protection respectively.                                                                                                                     | Borrow access and draw-in checks. Neither sets a safe hair pull or finger gap for a drone.                                                                                      |

### Individual studies

- **Head and neck.** [Flight and drop tests](https://pmc.ncbi.nlm.nih.gov/articles/PMC5691092/)
  measured Hybrid III head acceleration and neck forces and moments with 1.2–11 kg aircraft.
  Impact angle and deformation matter. [Child dummy study](https://pubmed.ncbi.nlm.nih.gov/39072454/)
  tested head injury scores at 249, 500 and 900 g and 19, 24 and 29 m/s on a three-year-old model.
  Neither tested this mass and speed. No child limit follows from adult tests.
- **Face.** [Wall tests, Tables I–III](https://arxiv.org/pdf/2602.05922#page=6) found mean frontal peaks of
  84.4–230.4 N over 17.2–41.4 ms for 250–410 g at 3–4 m/s, four trials per setup, rotors off.
  Tilting one design raised the mean from 105.6 to 133.9 N. No face was tested. Discard the earlier
  65 N screen. Neither the wall data nor the spring estimate supplies a pass value.
- **Eyes.** [Projectile analysis](https://pubmed.ncbi.nlm.nih.gov/16374288/) fitted 50% corneal abrasion
  risk at 1,503 J/m² of projected area for projectiles including pellets, rods and foam.
  [Blunt eye tests](https://pubmed.ncbi.nlm.nih.gov/17311182/) found 50% rupture risk at 35,519 J/m²
  for human eyes and 71,145 for pig eyes. These are injury probabilities, never safe thresholds.
  [Two paediatric drone cases](https://pubmed.ncbi.nlm.nih.gov/29548836/) document eye and orbital harm
  without establishing a dose. A narrow guard edge can hit the eye before a blade reaches it.
- **Hands and skin.** [Blade tests](https://pubmed.ncbi.nlm.nih.gov/33686619/) against a fetal bovine skin
  surrogate reported abrasions above 25 m/s tip speed and small cuts above 60 m/s. The calculated
  maximum exceeds both. Neither finding predicts access through a guard or a child's finger injury.
- **Hair.** [FAA discussion](https://www.faa.gov/sites/faa.gov/files/uas/commercial_operators/operations_over_people/OOP_Final%2520Rule.pdf#page=70)
  recognises hair hazards separately. No matched snag or scalp traction study found.
  Airflow can draw strands through a guard that passes a rigid probe.

## What speed follows?

Use the [scripted walk and run](PLAN.md#simulator-brief-after-the-guard-fix) and an extra
[3 m/s adult treadmill run](https://pubmed.ncbi.nlm.nih.gov/37854880/). These are test cases,
not maximum human speeds. Use actual relative motion of the struck part for a reach or turn.

| Person u                                                  | Hover, c and J    | Drone at 0.5 m/s head-on, c and J |
| --------------------------------------------------------- | ----------------- | --------------------------------- |
| [Walk 1.4 m/s](https://pubmed.ncbi.nlm.nih.gov/26385330/) | 1.4 m/s, 0.1568 J | 1.9 m/s, 0.2888 J                 |
| Scripted run up to 2 m/s                                  | 2 m/s, 0.320 J    | 2.5 m/s, 0.500 J                  |
| Run 3 m/s                                                 | 3 m/s, 0.720 J    | 3.5 m/s, 0.980 J                  |

If tests eventually prove every closing speed up to C harmless in every relevant case, the
aircraft has at most **min(0.5, C − u − speed error)** m/s. A negative answer rules out
hover too. Even zero requires proved station keeping and rotor protection. C is unknown.

Why area matters. For illustration only, take a square centimetre (0.01² m²) and assume the
whole relative energy reaches it. Hover against walking gives 0.1568 / 0.0001 = 1,568 J/m².
A tenth of the area gives ten times that. Even borrowing the toy figure would give
C = √(2 × 2,500 × 0.0001 / 0.160) = 1.768 m/s, leaving 0.368 walking and −0.232 running
at 2 m/s before error. **This does not approve 0.35 m/s.** Actual contact area changes
during impact. Average pressure is normal force divided by actual contact area. Measure
local pressure peaks and transferred energy separately.

### How early to slow

For initial speed v, target w, brake b and reaction T, the gap consumed before reaching w is
D = (v + u)T + (v² − w²)/(2b) + u(v − w)/b. Use the timing above and [brake cases](BENCH.md#required-evidence-for-transition)
(T, b) = (0.716, 1.2) to (0.775, 0.9) in seconds and m/s². Rounded examples from v = 0.5 m/s.

| Target w | Walk 1.4 m/s |   Run 2 m/s |   Run 3 m/s |
| -------- | -----------: | ----------: | ----------: |
| 0.35 m/s |  1.59–1.78 m | 2.09–2.34 m | 2.93–3.28 m |
| 0.20 m/s |  1.80–2.06 m | 2.38–2.72 m | 3.34–3.83 m |
| Stop     |  2.05–2.39 m | 2.73–3.19 m | 3.86–4.52 m |

These are scenario ranges, not confidence intervals. Before approaching a possible entry, finish
slowing **outside** the full stop reserve at w. For example at 0.20 with a walker keep at least
1.574 m for a fresh stop plus all margins. Start slowing from 0.50 more than 2.056 + 1.574 =
3.630 m out plus margins. If anyone appears, stop immediately instead of aiming for a lower cap.

A verified detection range R must exceed D plus the remaining reserve, range age and all errors
and margins above. At a half-second range age a direct stop at 0.50 against 3 m/s already costs
4.518 + (3 + 0.5) × 0.50 ≈ 6.27 m before margins. Even DJI's nominal 8 m laser would leave only
about 1.73 m, front cone only, with no proved walker trigger. Side and rear have no assured R.
Never accelerate on an empty picture. Without a verified lower bound on warning distance,
a full hold or escape and a proved contact limit, keep the aircraft grounded near people.

## A second view and less overlap

**Paper comparisons only.** See the [14 recordings and alert times](PLAN.md#recorded-scenes).
Keep every flight rule above. A clear picture, a watcher or a shut door never proves absence.

### Phone and holder

The [spin](../../apps/ios/App/Drone/Apple/SpinRecorder.swift) is handheld. The
[console](../../apps/ios/App/Drone/Apple/Console.swift) samples the camera for setup and
the phone position for a walk step. No continuous holder track, fixed aim or stand is assured.
Test one rear [AR frame](https://developer.apple.com/documentation/arkit/arframe) stream,
using its time, pose and [intrinsics](https://developer.apple.com/documentation/arkit/arcamera).
Run [upper-body detection](https://developer.apple.com/documentation/vision/vndetecthumanrectanglesrequest)
locally alongside aircraft video and 20 Hz control. Keep only the newest frame. Prioritise Stop.
Keep the app in front. [Interruption](https://developer.apple.com/documentation/avfoundation/avcapturesession/interruptionreason/videodevicenotavailableinbackground),
[serious heat](https://developer.apple.com/documentation/foundation/processinfo/thermalstate-swift.enum),
missed deadlines, lost registration or a moved stand withdraw the view and stop travel.
Measure sustained delay, range and misses on each phone under full load. No guaranteed range today.

While held, always exclude a column around the phone, even behind its lens. From aircraft centre
allow measured phone-to-farthest-reach + hull radius + stand-off + [W](#how-far-both-can-travel-before-rest)
+ tracking error, drift and continued approach through recovery. With an illustrative 1 m reach,
√2 × 0.14 m hull and 0.08 m stand-off, that starts at **2.36 m hovering, 3.67 m at 0.5** for walking,
before errors and recovery. The model hand is only √(1.5² + 0.85²) = 1.72 m from the pad.
It blocks every launch. If set down, keep the device clear and expand the last holder region by
possible travel. A table locates nobody. Without a separate verified track, block launch or stop.

### Height and landing

Prefer the highest **proved** waiting position between close views. Never climb on sight or
fly over a person. Sweep the whole climb, stop and descent. These geometric counts substitute
centre height on recorded horizontal paths, even where no climb would be allowed.

| Stature m                 | 1.3 | 1.6 | 1.9 | 2.1 | 2.4 |
| ------------------------- | --- | --- | --- | --- | --- |
| Original people and poses | 3   | 3   | 1   | 1   | 0   |
| 1.1–1.2                   | 0/4 | 0/0 | 0/0 | 0/0 | 0/0 |
| 1.3                       | 4/4 | 0/4 | 0/0 | 0/0 | 0/0 |
| 1.4                       | 4/4 | 0/3 | 0/0 | 0/0 | 0/0 |
| 1.5                       | 4/4 | 0/2 | 0/0 | 0/0 | 0/0 |
| 1.6–1.7                   | 4/4 | 4/4 | 0/2 | 0/0 | 0/0 |
| 1.8                       | 4/4 | 4/4 | 0/2 | 0/2 | 0/0 |
| 1.9                       | 4/4 | 4/4 | 4/4 | 0/2 | 0/0 |
| 2.0                       | 4/4 | 4/4 | 4/4 | 0/2 | 0/2 |

Each pair counts scenes out of 14 with arms down / right hand up. Resize **all** humans
in 0.1 m steps, preserving seated transitions. The scripted hand reaches 2.10/1.76 × stature.
Only behind, side, two and the resized child below can intersect. A lateral reach could change this.
For ceilings 2.2 / 2.4 / 2.7 m, 30 cm below means the last three columns respectively.
Discard higher targets. Even 30 cm leaves just 24 cm above the simulated hull, inside DJI's
0.5 m vision minimum. Require independent ceiling proof, allowance for wash and a safe stop.

At 1.9 vs 1.3 m looking straight down, floor width grows 1.9/1.3 = 1.46× but pixels per metre
and parallax for the same baseline fall to 68%. Downward range grows 0.6 m. At 30 cm below
the ceiling, level lens fy = 0.978 loses 0.5 − 0.978 × 0.30/1 ≈ 21% of a wall view at 1 m
to ceiling. Blank ceiling can replace useful landmarks. No measured coverage or lock rate here.
Reserve a separate clear landing column and diversion before launch. Check both continuously.
A head entering under mandatory descent can still be struck. A 2.1 m hover over a 1.6 m head
would leave only 0.44 m below the hull, about 0.16 × 9.81 × 0.44 = 0.69 J in a free fall.
Never defeat forced landing. If the column cannot stay protected, stay down.

### Doors

Reserve the full door-to-centre strip at every height. Add the swept stop and uncertainty.
Only release this extra strip for verified closure or continuous watch with proved warning time
and immediate stop on loss. Ask for closure before launch. Never obstruct an exit.
Only `door` enters through one. The door-facing view signals at 5.74 s, **after** feet cross at
1.25 + 3.067 + 1.25/1.124 ≈ 5.43 s. Everyone else starts inside. In open plans treat the entire
unwatched boundary as a possible entry. If no separated route remains, use the phone scan.

Square room, 1.46 m centred openings, second opposite, third adjacent. With b = 1.46√area/2,
the union is b, 2b or 3b − 2 × 0.73² m² before margins. Lost floor access, not lost image area.

| Floor | One door |  Two | Three |
| ----- | -------: | ---: | ----: |
| 12 m² |      21% |  42% |   54% |
| 20 m² |      16% |  33% |   44% |
| 40 m² |      12% |  23% |   32% |

### Sound and light

[DJI, Chinese manual §6.5](https://dl.djicdn.com/downloads/DJI_Neo_2/UM/20260427/DJI_Neo_2_User_Manual_v1.2_zh_cn.pdf#page=83)
reports hover at 68.6 dB(A) beside and 72.5 below in an anechoic chamber. Distance and guards
are unspecified there. [Background noise masks drones](https://link.springer.com/article/10.1007/s40726-023-00285-4).
[Busy viewers miss tones](https://pubmed.ncbi.nlm.nih.gov/26658858/) and
[children miss unexpected sights](https://www.frontiersin.org/journals/cognition/articles/10.3389/fcogn.2023.1134505/full).
Neither study measures avoidance here. Offer a visible launch warning, tone and pilot vibration.
Deaf people may miss sound, anyone facing away may miss light. **Drop reliance on warnings.**
Assume nobody reacts.
