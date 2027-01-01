# Flying in a room with people

People may be there. **Real autonomy stays locked.** The Neo 2 must stop for them with its own
sensors under [our controls](BENCH.md#braking-for-people), even when the phone misses them.
DJI says its vision system cannot detect walkers. This aircraft may fail the test.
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
- Keep people and pets out of the 3D model, even when still. Mask them in the phone spin, preview,
  depth and final files before fusion or upload. Withhold uncertain frames. Keep detection local.
  Mark their space and anything hidden behind them as unknown for travel. Never save a person as
  a permanent obstacle. Only fresh observations of free air can reopen it. Time alone cannot.

## What can give warning

The phone sees one live camera view. Its earlier LiDAR spin cannot watch the room. Look for partial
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
room even if the aircraft passes every open approach.

## How far both can travel before rest

[Doorway replay](../../apps/ios/Modules/DroneKit/Clearance.md) used the real tracker on simulated
pictures. Age since receipt was 74 ms median, 91 ms at the 95th percentile. [Desktop tracking](../../apps/ios/Modules/DroneTrack/README.md)
took up to 43.62 ms in seeded replays. Neither measures phone detection or aircraft response.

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

### Which controls keep braking?

| Route                                                                                                                       | Evidence and decision                                                                                                                                                                                                         |
| --------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [Our iPhone](../../apps/ios/Modules/DroneKit/Sources/DroneKit/Neo2/Neo2Drone.swift)                                         | Bluetooth pairs. Wi-Fi carries DUML sticks over UDP with WLM QoS at 20 Hz. No DJI guarantee of Brake, alert or hold here. Prove all three on this route.                                                                      |
| [DJI Fly on Wi-Fi](https://support.dji.com/help/content?customId=01700043608&lang=en&paperDocType=ARTICLE&re=AU&spaceId=17) | DJI documents phone joysticks. No separate promise for mobile sticks or proof settings persist into our session.                                                                                                              |
| DJI remote with transceiver                                                                                                 | Normal or Cine with working vision and Brake selected is the documented baseline. Bypass can steer around. Sport, FPV Manual and Easy ACRO disable avoidance. Check goggles separately.                                       |
| Palm, gesture, tracking or return                                                                                           | No general stop guarantee. Spotlight follows the setting, ActiveTrack and orbit can bypass, return can climb. Landing protection is separate. Never force through an obstacle.                                                |
| [DJI developer products](https://developer.dji.com/)                                                                        | No Neo 2 on the [Mobile SDK list](https://developer.dji.com/doc/mobile-sdk-tutorial/en/) or documented custom flight SDK route found. Other models' virtual sticks, a simulated flight or a DJI Fly stop cannot qualify ours. |

## Accidental contact

**Proposal, not decided.** Limiting harm is the last layer. It never permits contact.
Stop on sight, hold, alert, keep away and leave braking on. No speed, distance, hold or restart
rule changes. Even a perfect [bench result](BENCH.md#accidental-contact) cannot unlock flight.

[DJI lists](https://www.dji.com/uk/neo-2/specs?set_region=GB) 160 g with transceiver. Assume both guards fitted.
The weight line omits guard status. [Manual p. 97](https://dl.djicdn.com/downloads/DJI_Neo_2/UM/20251210/DJI_Neo_2_User_Manual_v1.2_en.pdf#page=97)
lists the pair at 8.1 g. If extra, 168.1 g raises energy 5.1% and spring peaks 2.5%. Weigh before testing.

Use m = 0.160 kg. Head-on speed c = v + 1.4 m/s. For a vertical fall from rest through h metres
to contact, v = √(2 × 9.81h), ignoring drag and thrust. Walking is perpendicular, so c = √(v² + 1.4²).
Kinetic energy is ½mv² in the room and ½mc² relative to the walker. Neither measures injury.

| Travel or fall | v m/s | c m/s | Room J | Walker frame J | Peak N at c |
| -------------- | ----: | ----: | -----: | -------------: | ----------: |
| Fly            |   0.1 |   1.5 | 0.0008 |         0.1800 |      19–190 |
| Fly            |   0.2 |   1.6 | 0.0032 |         0.2048 |      20–202 |
| Fly            |   0.3 |   1.7 | 0.0072 |         0.2312 |      22–215 |
| Fly            |   0.4 |   1.8 | 0.0128 |         0.2592 |      23–228 |
| Fly            |   0.5 |   1.9 | 0.0200 |         0.2888 |      24–240 |
| Fall 1.5 m     |  5.42 |  5.60 | 2.3544 |         2.5112 |      71–709 |
| Fall 2 m       |  6.26 |  6.42 | 3.1392 |         3.2960 |      81–812 |

Assume a square hit on a heavy target and an ideal spring of combined stiffness k = 1–100 kN/m.
Peak = c√(mk), contact time = π√(m/k), about 4–40 ms. These examples cannot bound real peaks.

[arXiv 2602.05922, Tables I–II, 2026-02-05](https://arxiv.org/pdf/2602.05922#page=6) reports mean frontal
peaks of 84.4–230.4 N against a wall, 250–410 g at 3–4 m/s, rotors off, four trials per setup.
Mean durations were 17.2–41.4 ms. Our falls are faster and our level hits slower. No direct scaling.
The paper cites 65 N for the face. [ISO/TS 15066:2016](https://www.iso.org/standard/62996.html) covers industrial robots.
[Table A.2](https://www.diag.uniroma1.it/~deluca/pHRI_elective/ISO_TS_15066_2016_en.pdf#page=29) lists 65 N for quasi-static jaw force only. Face contact is prohibited (§5.5.5.3).
No transient limit applies. The model spans 65 N in level flight and exceeds it for both falls.
Neither source establishes safety for eyes, hair, fingers, children or running propellers.

US reference only. [FAA](https://www.faa.gov/faq/do-faa-rules-and-regulations-apply-commercial-uas-or-drone-operations-conducted-indoors-only) says Part 107 does not apply wholly inside a home.
[14 CFR 107.110](https://www.ecfr.gov/current/title-14/chapter-I/subchapter-F/part-107/subpart-D/section-107.110) requires Category 1 aircraft to stay ≤0.55 lb fully loaded with no exposed rotating parts that would lacerate skin.
Mass fits. Laceration protection with guards remains unproved. [107.120](https://www.ecfr.gov/current/title-14/chapter-I/subchapter-F/part-107/subpart-D/section-107.120) Category 2 compares injury severity
with a rigid object transferring 11 ft·lbf (14.9 J). Injury must be less severe. Energy alone cannot qualify it.

## If the Neo 2 fails

Research only. Nothing purchased. No verified substitute. Both laser options see all around
horizontally but have gaps above and below. Quoted sizes alone cannot clear a passage.
Compare the [80 cm test door and 146 cm opening](../../apps/ios/Modules/DroneKit/Clearance.md)
with a [224 cm lintel and 250–290 cm indoor ceilings](../../apps/ios/Modules/DroneKit/Sources/Simulated/World.swift).
At 8 cm each side, 64 cm is the most width left in the narrow door before yaw, drift or error.
Even the small Neo fails the present doorway proof. Check guarded height through climb and stop too.

| Aircraft                                                                                                    | Sensing                                                                                 | Indoor size with guards and mass                                                                                                 | Custom control and live picture                                                                                                                                                       | US price and availability                                                                                                                                   | Main risk                                                        |
| ----------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------- |
| [Sunray-150 LiDAR](https://www.yivadrone.com/products/sunray-150/)                                          | [MID-360](https://www.livoxtech.com/mid-360/specs), 360° around, −7° to +52° vertically | Indoor guards supplied. Listed 21 × 21 × 10 cm, about 1,080 g. Verify guards and laser included in size.                         | Onboard Linux, PX4, ROS/MAVROS. Front camera listed, app stream unconfirmed.                                                                                                          | [Quote only](https://yivadrone.com/pricing/), US supply unconfirmed                                                                                         | Blind low down. Planner may detour. No proved independent brake. |
| [Mavic 3E](https://enterprise.dji.com/mavic-3-enterprise/specs)                                             | All six directions by stereo, infrared below                                            | [Guarded](https://app-store.dji.com/product/dji-mavic-3-propeller-guard) 63.4 × 54.9 × 10.85 cm, about 1,031 g. Wide rooms only. | Android controller, SDK sticks and [live frames](https://developer.dji.com/api-reference-v5/android-api/Components/IMediaDataCenter/ICameraStreamManager.html). Needs a phone bridge. | [Remaining stock $4,599](https://www.dslrpros.com/collections/dji-mavic-3-enterprise-series) plus $49 guards                                                | Guarded sensing unverified. Almost no spare width broadside.     |
| [SU17 LiDAR](https://www.foxtechuav.com/indoor-research-drone-3d-lidar-quad-vision-320-wheelbase-su17.html) | Same MID-360 plus four positioning cameras                                              | Indoor, about 2.3 kg guarded. 44.2 × 38.8 × 17.4 cm **without** guards. Guarded span unknown.                                    | Onboard ROS velocity commands. RTSP H.264 1080p25 claimed, app link untested.                                                                                                         | [Kit $8,299](https://www.foxtechrobot.com/su17-smart-indoor-drone-for-research-and-development-with-lidar-and-visual-positioning.html), US stock unverified | Heavy. Built-in fault landing gives no obstacle stop.            |

[Android stick docs](https://developer.dji.com/api-reference-v5/android-api/Components/IVirtualStickManager/IVirtualStickManager.html)
include Mavic 3E from firmware 7.01.10.03, unlike the [older list](https://developer.dji.com/api-reference-v5/Components/IVirtualStickManager/IVirtualStickManager.html).
Use normal sticks for avoidance. Advanced requires velocity on all axes and yaw rate.
DJI gives 58 g per guard side. A [dealer](https://www.terrestrialimaging.com/products/dji-mavic-3-propeller-guard)
claims continued sensing and 232 g added, which would exceed 1,050 g takeoff weight. Verify both.
Exclude [Mini 4 Pro](https://store.dji.com/product/dji-mini-4-pro-360-propeller-guard?vid=148791)
because DJI says its guards disable braking. A [Matrice 4 dealer](https://www.dronefly.com/products/dji-matrice-4-series-propeller-guard)
reports the same. [Skydio R10](https://www.skydio.com/r10/faq) has guards but the
[real-time control interface](https://www.skydio.com/developer-tools) lists X10D.

### Recommendation

If Neo 2 fails, investigate the Sunray-150 LiDAR first for its small frame and programmable onboard computer.
Before seeking a loan, verify guarded size, live frames, low targets and an onboard stop under custom commands.
If any is missing, keep autonomy locked and use the phone scan.
