# Can we pass an 80 cm door?

**No.** At 0.1 m/s the simulated guard needs 170 cm of proved clear width.
Even the combined targets below need 85 cm. With lasting flow and no hold,
no finite gap guarantees a stop. Notice the door, ask before extending the
mission and stay on this side until the whole crossing and stop are proved.

## Straight pass today

Level, centred, square to the frame, clear overhead. Both speeds match the request.
The real tracker supplied separate medians on simulated door pictures.
Expect larger errors on some frames. Speeds are m/s. Entries
are **cm per side** until the last two rows.

| Add once                    |          0.1 |          0.2 |          0.3 | Source and calculation                                  | What could lower it           |
| --------------------------- | -----------: | -----------: | -----------: | ------------------------------------------------------- | ----------------------------- |
| Body over all headings      |      19.7990 |      19.7990 |      19.7990 | Assumed hull, √(14² + 14²), W69 G287–293                | Measure guarded sweep         |
| Tilt                        |            0 |            0 |            0 | Level fixture, 6 sin(tilt), T64–68 G290–293             | Already zero                  |
| Buffer                      |            8 |            8 |            8 | Fixed, G199,353                                         | Keep                          |
| Position P                  |        16.04 |        16.04 |        16.04 | Measured allowance, 3σ, F64 S133–134                    | Track both jambs              |
| Transverse stop             |            0 |            0 |            0 | Matched readings, max D(cross speed), T299–304 G314–324 | Already zero                  |
| Speed error during age      |       1.7886 |       1.7886 |       1.7886 | u × a, F57,66 S134                                      | Fresher fix or better speed   |
| Speed error during reaction |      10.2481 |      10.2481 |      10.2481 | u × R, S138–147                                         | Verify repeated age and delay |
| Speed error during braking  |       2.0142 |       4.0283 |       6.0425 | u × v/b, S147 W72                                       | Bound speed and brake         |
| Wind during age             |         3.33 |         3.33 |         3.33 | Assumed 45 × a, W73 S147                                | Fresher fix                   |
| Wind during reaction        |        19.08 |        19.08 |        19.08 | 45 × R, W73 S147                                        | Verify repeated age and delay |
| Wind during braking         |         3.75 |         7.50 |        11.25 | 45 × v/b, W72–73 S147                                   | Prove braking under flow      |
| Heading spread              |       0.8904 |       1.9402 |       3.1493 | D(v) sin(0.15 + 0.1R), assumed angle, G296,352,488–491  | Bound yaw through rest        |
| **Half width**              |  **84.9402** |  **91.7542** |  **98.7275** | Sum before rounding                                     |                               |
| **Full width**              | **169.8805** | **183.5084** | **197.4549** | Twice the unrounded sum                                 |                               |
| **First passing whole cm**  |      **170** |      **184** |      **198** | Contact fails, T18–24                                   |                               |

At `82e91e35a` in [DroneKit](../../apps/ios/Modules/DroneKit), G and S are
`FlightGuard.swift` and `Seams.swift` in `Sources/DroneKit`. W is
`Sources/Simulated/World.swift`, T `Tests/DroneSimulatedTests/BoxTests.swift`.
F is the door column in `~/.cache/drone-scan/out/f/metre.md` lines 51–67
([recorded inputs](../../apps/ios/Modules/DroneKit/Box.md#L174-L178)).

- Measured age a = 0.074 s (older report, G198), u = 24.17 cm/s (3σ).
  R = a + 0.250 to neutral + 0.100 assumed delivery = 0.424 s (S152–153).
  Assumed brake b = 1.2 m/s². Both rates run for a + R + v/b, counting age twice.
  G353 adds only the increase over the stationary margin. S133–138 floor
  camera position and speed allowances at 3 cm and 3 cm/s.
- First stop D(v) = 100(vR + v²/(2b)) cm (G312–313). At 0.1 it is
  4.24 + 0.417 = **4.657 cm forward**. At 0.2 and 0.3 it is 10.147 and 16.470.
  At 0.1 the heading term is 4.657 sin(11.02°) = 0.89 cm. At 0.05 rad it falls to 0.23 cm.
  The body covers rotation. Spread covers sideways travel. Both measured
  stops must fit (G385–393). Height mismatch affects only Y (G325–327).
- Checked G358's actual half widths with T296–313 extended locally to 0.2.
  All passed at full speed and refused one cm less. Even as v approaches
  zero the formula tends to 2 × (19.799 + 8 + 16.04 + 69.17 × 0.498) = 156.57 cm.

## What could change

First passing whole cm. **Alone** changes one input at 0.1. The other columns
apply each row on top of the previous one. These are [bench targets](BENCH.md#doorway-evidence),
with no credit today.

| Change                                   | Alone |    0.1 |    0.2 |     0.3 |
| ---------------------------------------- | ----: | -----: | -----: | ------: |
| Today, including a calm hover outside    |   170 |    170 |    184 |     198 |
| Across-door P ≤ 3 cm                     |   144 |    144 |    158 |     172 |
| u ≤ 5 cm/s                               |   148 |    122 |    132 |     143 |
| Total heading error ≤ 0.05 rad           |   169 |    121 |    130 |     139 |
| Guarded body projects ≤ 10.5 cm each way |   152 |    102 |    111 |     120 |
| Neutral and delivery together ≤ 250 ms   |   156 |     92 |    101 |     110 |
| Prove age belongs only once              |   160 | **85** | **93** | **102** |

**Air.** Suppose hover shows 4 cm/s sideways. D(0.04) adds 1.76 cm.
If it persists alongside 0.1 m/s forward, the direction check refuses
(21.8° exceeds 0.1 rad, G388). Even still air measured in front cannot
rule out a jet inside. Save **zero**. A new 45 cm/s step at k = 1/s adds at most
½ × 45 × 0.5073² = 5.79 cm over the first stop. It keeps pushing.
At k = 3/s it needs 135 cm/s² to hold still. Even 120 leaves 5 cm/s
outward. The [lasting attack](../../apps/ios/Modules/DroneKit/Box.md#lasting-flow-decides-the-wind-allowance)
remains mandatory. Hardware keeps ≥45 cm/s (`Sources/DroneKit/Drone.swift` 144–150).

**Frame.** For a 480 px image, f = 0.55 × 480 = 264 px (W66, `Sources/Simulated/Render.swift` 114).
Aim midway between the inner edges. Straight on, side error = distance × midpoint error / f. Two pixels at
1 m cost 0.76 cm, leaving 2.24 cm for range, yaw, calibration and tracking.
Both edges of an 80 cm gap leave view inside 0.55 × 80 = 44 cm.
At 0.1 m/s that leaves 4.4 s to the frame. Even 5 cm/s of unseen error
can add 22 cm. Track features beyond the door until the rear clears.
Replace P only across the door. Keep the global pose for mission limits.

**Speed.** At 0.1, 24.17 × 0.5813 = 14.05 cm. A validated 5 × 0.5813
gives 2.91 cm. A rounded zero alone can hide 5 cm/s on one axis
(`Neo2/Observations.swift` 84–87). Validate the combined estimate independently.

**Propeller clearance.** [DJI's guarded size](https://www.dji.com/neo-2/specs) with
transceiver is quoted as 17.1 wide × 16.7 long × 5.4 cm high
(`02306f026:docs/drone/BENCH.md` 82–86). Bare tip span is unverified.
Allowing an assumed 0.5 cm per face gives a full corner radius of
hypot(9.05,8.85,3.20) = 13.06 cm, or 157 cm alone. For 0.05 rad yaw the level projection is
9.05 cos(0.05) + 8.85 sin(0.05) = 9.48 cm. The proposed 10.5 leaves
1.02 cm for tilt and flex. Verify the entire sweep.
The real profile is a placeholder (`Neo2/Neo2Drone.swift` 51–55).

**All targets at 0.1.** Count age once. R = 0.074 + 0.250 = 0.324 s.
2 × (10.5 + 8 + 3 + 2.037 speed + 18.330 wind + 0.183 heading) = **84.10 cm**.
Even then 80 cm leaves only 40 − 23.72 = 16.28 cm per side for wind.
