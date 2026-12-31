# Can we pass an 80 cm door?

**No.** At 0.1 m/s the simulated guard needs 170 cm of proved clear width.
The earlier 85 cm estimate is not a limit. Two unproved targets give **80 cm**
and **76 cm** on paper, both keeping the full wind allowance. Neither survives
the required fault test. With lasting flow and no hold,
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

**Earlier targets at 0.1.** Count age once. R = 0.074 + 0.250 = 0.324 s.
2 × (10.5 + 8 + 3 + 2.037 speed + 18.330 wind + 0.183 heading) = **84.10 cm**.
Even then 80 cm leaves only 40 − 23.72 = 16.28 cm per side for wind.

## A. Measure the two gaps

Use the nearest solid part on **each** side through the full depth, including
hinges and the door leaf. For centre-to-jamb distances L and R, width W = L + R
and offset e = (L − R)/2. The smaller gap is W/2 − |e|. A common map shift
cancels. Errors in W/2 ± e are exactly the individual gap errors when derived
from the same pair. Bound each gap once. With one jamb and a stored width,
the inferred gap can inherit the **full** width error. G355–359 already asks
for proved free space. There is no separate width charge to refund. Twice P
protects against either sign of offset. Keep global mission and obstacle checks.

Proposed [bench targets](BENCH.md#below-85-cm) replace only the local estimates.

- **Position 1.5 cm per gap.** At 50 cm depth, one pixel costs 50/264 = 0.19 cm
  (480 px, W66, `Sources/Simulated/Render.swift` 114). At the jamb, 0.02 rad
  bearing error alone costs 50[tan(atan(40/50) + 0.02) − 0.8] = 1.67 cm.
  At 0.01 it costs 0.83 cm, leaving about 0.48 after one pixel for depth,
  lens, camera offset and registration. Measure the joint error.
  This needs an independent relative measurement below S133's 3 cm floor.
- **Heading 0.02 rad through rest.** Two vertical image lines alone give neither
  scale nor the door normal. Fit the plane with metric depth or known corners
  and multiple views. Across 80 cm, 1.6 cm differential depth consumes the
  whole angle (atan(1.6/80)). Reserve room for later yaw. Project travel
  separately from the error in the current gap.
- **Speed 3 cm/s.** Over Δ seconds the error of a position difference used
  for current speed can reach 2ε/Δ + AΔ/2 for per-fix varying error ε and
  acceleration bounded by A. At Δ = 0.5, ε = 1.5 already costs 6 cm/s.
  For example, fixed bias, ε ≤ 0.25 cm and residual A ≤ 8 cm/s²
  give 1 + 2 = 3. Include clock error. A gust breaks that assumption. Require
  independent speed evidence or reject. Keep both measured stops.
- **Age saves zero.** Seeing a jamb does not reset the older stamp (G198).
  The earlier single 74 ms charge still needs its own timing proof.

### When the edges disappear

Assume a centred camera, 80 cm gap, 12 cm frame depth (W115–117) and
10.5 cm from centre to rear (separate bench target). The near pair leaves the
simulated picture at 0.55 × 80 = 44 cm. From that exposure the centre must
travel **66.5 cm** at every speed for the rear to clear, **74.5** for the buffer.
Add any forward camera offset. If the far pair stays visible to 44 cm from
the exit, 54.5 cm remain. Even perfect fixes to the entrance leave 22.5 cm.
At 0.10 / 0.20 / 0.30 m/s these last two cases take 5.45 / 2.725 / 1.817 s
and 2.25 / 1.125 / 0.75 s. A stop can extend the wait indefinitely.

After d blind cm at constant v, t = d/(100v). Even in calm air allow
1.5 + 3t + d sin(0.02) cm, treating speed error separately from heading.
At 66.5 cm that gives **22.78 / 12.80 / 9.48 cm**. For a new lasting
45 cm/s flow from rest without hold add 45[t − (1 − exp(−kt))/k] cm.
Count elapsed time since exposure once, then price the remaining stop.
A stale fix cannot carry the pass (0.5 s freshness, G144–145,184).

- Before losing the pair, locate textured edges or corners on the far wall
  relative to both jambs. Keep measuring against them with range and parallax.
  A blank wall needs independent range and still gives no side fix.
  A floor line or lintel alone cannot locate motion along it. Its ends or fixed marks can.
- Pitch toward the sill or lintel to keep a jamb end in view. Pitch alone
  gives no guarantee of seeing both sides. A side view can follow one
  jamb, with range, yaw and a proved opposite edge. At 40 cm standoff the
  ideal sideways view spans ±40/(2 × 0.55) = ±36.4 cm along the path.
  Check occlusion, rotated hull, sideways braking and the unseen path ahead.
  Turn before entry. No saving assumed for that manoeuvre.
- Keep total gap error ≤1.5 cm through rear clearance **and any stop**.
  Starting at 1 cm, calm propagation alone spends the last 0.5 in
  0.5/(3 + 100v sin(0.02)) = 156 / 147 / 139 ms. Include age and disturbances
  in the check. Without continuous coverage, stop before entering.

## B. Calm hover and a person's check

**Zero credit together.** A quiet reading rules out only motion above
the measurement error at that spot and time. Hold can hide steady air. A measured 4 cm/s sideways adds D(0.04) = 1.76 cm
today and fails the 0.1 rad direction check at 0.1 m/s (G388).
An accurate check rules out open windows, other open doors and running fans
only where checked, at that instant. Include the far room. An unseen window,
heating starting later or the aircraft's wash returning off the jambs can
still matter. Two passes can have identical answers and approach video.
Start flow just after the last observation in only one. Neither observation
bounds that difference. Hardware keeps ≥45 cm/s (`Sources/DroneKit/Drone.swift` 144–150).

**Required [lasting attack](../../apps/ios/Modules/DroneKit/Box.md#lasting-flow-decides-the-wind-allowance).**
Replayed T348–421 arithmetic at 5 ms. Start at the adverse position error
with 5 cm/s hidden by rounding, camera 150 ms old, then 700 ms to respond.
Keep actual flow at 45 cm/s. At the hover test wall the free distance to
hull contact is 8.01 + (5 + allowance) × 0.651664 cm. For allowances
**45 / 30 / 20 cm/s**, first contact times in seconds are

- k = 1, lost hold, wall **1.615 / 1.345 / 1.150**, diagonal corner **2.050 / 1.695 / 1.445**.
- k = 3, lost hold, wall **1.190 / 0.965 / 0.810**, corner **1.570 / 1.260 / 1.050**.
- k = 3, half brake (0.6 m/s²), wall **1.275 / 0.975 / 0.810**, corner **1.895 / 1.375 / 1.075**.
  At k = 1 that brake avoids contact for 45 and 30 but hits the 20 wall at 1.315 s.

Even granting the whole brake sideways, k = 3 needs 1.35 m/s² to hold.
At 1.2 the speed tends to 45 − 120/3 = 5 cm/s. With no hold it tends to
45 for either k. **Any finite clearance eventually fails** beside a wall.
Even with true initial speed zero, stopping in the opening at the proposed
80 / 76 cm widths leaves 28 / 26 cm to contact. At k = 3 with lost hold
the wall is hit in 0.935 / 0.890 s, the corner in 1.205 / 1.140 s.

The deciding bench number is the **maximum additional sideways travel**
from new flow and wash through a safe stop or touchdown, including loss
of hold while braking. Keep initial motion and its error separate.
At 0.1 the earlier targets need it below 16.28 cm for an 80 cm door.
At 30 or 20 cm/s the reserve would be 12.22 or 8.15 cm over 0.4073 s.
Replacing 18.33 in the earlier sum gives 72 or 64 whole cm. **Reject both.**
Even a calm start cannot bound a later peak.

## C. Keep the stop and test a stronger brake

G312–324,347–359,385–393 require clear air to stop. At 0.1 the braking
part alone costs 2[(u + 45)v/b + 100v² sin(θ)/(2b)] = **11.69 cm**
of width today, **8.02 cm** with A on the earlier targets. The rest
includes reaction even if we intend to fly through. From halfway through the
rear needs 6 + 10.5 = 16.5 cm more, or 1.65 s at 0.1, far longer than
the proposed 0.407 s stop. A clear exit and retreat at entry cannot
guarantee either after a person enters, radio fails or hold is lost.
Reversal itself requires stopping. Give no credit without continuous
proof from every intermediate state, including switch delay, independent
control on loss and a safe response to Stop.

Instead test **b ≥ 2.4 m/s²** under simultaneous crossflow. This halves
the braking terms, saves 4.01 cm at 0.1 and leaves a 3.45 cm forward
stop. It still fails the k = 3 half-brake attack. No claim that the Neo 2
can deliver this.

## First passing whole centimetre

Use floor(2H) + 1. Today uses the first table. **A alone** keeps today's
hull and timings but assumes a separate local proof. B alone changes nothing. The last four columns start
from the earlier 85 cm targets so their extra savings are visible.

- Earlier H = 10.5 body + 8 buffer + P + uT + 45T + D sin(θ), in cm.
  T = 0.324 + v/b, D = 100v(0.324 + v/(2b)). P = 3, u = 5, θ = 0.05,
  b = 1.2. Sources and assumptions above. Tilt is in the hull, cross drift zero.
- A substitutes 1.5, 3 and 0.02. B keeps 45. C substitutes 2.4.
  At 0.1, A+B gives 2 × (10.5 + 8 + 1.5 + 1.222 + 18.330 + 0.073)
  = **79.25**. With C the last three become 1.097 + 16.455 + 0.069,
  giving **75.24**. Every replacement needs [bench evidence](BENCH.md#below-85-cm).
- Checked the unmodified guard at 0.01 m/s intervals using T's room,
  recording G358's half width and travel. For each supported set of
  pose, speed error and brake inputs, tested full speed at the first
  whole cm and refusal one cm below. Applied the differences for hull,
  timing, angle and P below the floor on paper only. Only **Today**
  reports current permissions. Blind seconds cover the 66.5 cm example.

**Limits.** Over this speed range 169 cm or less never passes today's
matched case. Feeding A's P and u to today's guard still needs 120 cm
at 0.10 (S133 floor and G352 angle). Even fresh fixes at both floors,
with the simulated profile and v tending to zero, have a lower limit of
2 × (√392 + 8 + 3 + 48 × 0.35) ≈ 95.20 cm.
The combined targets cannot reach 75 cm in the tested speed range.
For 80 cm, earlier + A needs v below about 0.10918 m/s. With C the
cutoff rises to 0.21449 m/s. Slowing toward zero
still leaves 71.104 cm under those assumptions. Body and buffer alone
exclude ≤37 cm with the 10.5 cm envelope, or ≤33.1 cm even taking the
quoted frontal width literally. No width here certifies flight under
unbounded hold loss.

|  m/s | Blind s | Today | A alone | Earlier + A | Earlier + B | Earlier + A+B | Earlier + A+B+C |
| ---: | ------: | ----: | ------: | ----------: | ----------: | ------------: | --------------: |
| 0.10 |   6.650 |   170 |     115 |          80 |          85 |            80 |              76 |
| 0.11 |   6.045 |   172 |     116 |          81 |          85 |            81 |              76 |
| 0.12 |   5.542 |   173 |     117 |          81 |          86 |            81 |              77 |
| 0.13 |   5.115 |   174 |     118 |          82 |          87 |            82 |              77 |
| 0.14 |   4.750 |   176 |     118 |          83 |          88 |            83 |              77 |
| 0.15 |   4.433 |   177 |     119 |          84 |          89 |            84 |              78 |
| 0.16 |   4.156 |   179 |     120 |          85 |          90 |            85 |              78 |
| 0.17 |   3.912 |   180 |     121 |          85 |          91 |            85 |              79 |
| 0.18 |   3.694 |   181 |     122 |          86 |          92 |            86 |              79 |
| 0.19 |   3.500 |   183 |     122 |          87 |          92 |            87 |              79 |
| 0.20 |   3.325 |   184 |     123 |          88 |          93 |            88 |              80 |
| 0.21 |   3.167 |   185 |     124 |          89 |          94 |            89 |              80 |
| 0.22 |   3.023 |   187 |     125 |          90 |          95 |            90 |              81 |
| 0.23 |   2.891 |   188 |     126 |          90 |          96 |            90 |              81 |
| 0.24 |   2.771 |   190 |     127 |          91 |          97 |            91 |              82 |
| 0.25 |   2.660 |   191 |     127 |          92 |          98 |            92 |              82 |
| 0.26 |   2.558 |   192 |     128 |          93 |          99 |            93 |              82 |
| 0.27 |   2.463 |   194 |     129 |          94 |         100 |            94 |              83 |
| 0.28 |   2.375 |   195 |     130 |          94 |         100 |            94 |              83 |
| 0.29 |   2.293 |   197 |     131 |          95 |         101 |            95 |              84 |
| 0.30 |   2.217 |   198 |     132 |          96 |         102 |            96 |              84 |
