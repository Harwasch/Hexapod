# Simulated Neo 2 doorway clearance

Historical failed-hold model. See [station keeping](Hold.md) for the current room proof.

**No finite door width passes the sustained draught proof.** An assumed
0.45 m/s step at k = 3/s pushes at 1.35 m/s² at rest. Even spending the
entire stressed 0.9 m/s² brake sideways leaves 0.45 m/s² of outward
acceleration at zero speed. With continued braking the lateral speed tends
to 0.15 m/s. A wider gap buys time. It cannot guarantee a stop on loss of
vision, even from a stationary hover. No part of the 8 cm buffer pays for wind.

## What changed

[The previous table](Clearance.md) preserves the measured inputs and the
independent checks for overlapping allowances. The open-air and unproved-space
sweep retains every previous margin and its 350 ms horizon. The guard applies
a second, independent force test at possible openings. It never sums the two
wind models. The smaller sender timeout applies to the simulated Neo and to
hardware regardless of whether a draught is present.

| Time at decision                                        | Earlier |    Now | Evidence                                                                                           |
| ------------------------------------------------------- | ------: | -----: | -------------------------------------------------------------------------------------------------- |
| Hold since last moving input                            |  250 ms | 150 ms | Our code, five to three 20 Hz periods. Sender checks the input and queued motion deadline.         |
| Tick, scheduling, transmission and physical application |  100 ms | 100 ms | Assumed combined bound including tick phase. No verified public measurement of end-to-end neutral. |
| Combined                                                |  350 ms | 250 ms | Conditional on delivery. A suspended phone cannot guarantee it.                                    |

Separately add measured receipt age once. The current speed error is still
three times the tracker's sigma with a 3 cm/s floor and the existing stricter
disagreement policy. A smaller reported value alone cannot clear a doorway.

## Straight, square approach

F's original doorway replay used the real tracker on simulated pictures.
The table uses its median and P95 receipt ages, first holding the median
capture allowance fixed, then using both P95 inputs together. These are
marginal percentiles. The four speed-error columns treat 24 cm/s as the
original bound and 10, 5 and 3 cm/s as sensitivities.

Distances are cm per side except the forward stop. The measured transverse
drift is zero. The finite columns diagnose the approach only. For age a,
the outdoor envelope uses T = a + 0.35 + v/0.9. Stop is
v(a + 0.35) + v²/1.8. Spread is stop × sin(0.15 + 0.1(a + 0.63)),
including receipt lag and both yaw tails. After a faster turn use its peak
rate in place of 0.1, with the projection saturating at a right angle.
Air and wash act over T plus 85 ms of camera lag. This adds **4.845 cm**
per side at the maximum combined 57 cm/s. Each speed-error column is its
rate times T. Step and flip are separate **alternatives** to the air column.
They diagnose reaction travel ½ k ΔU R² for k = 3/s, ΔU = 0.45 or
0.90 m/s and R = 0.085 + a + 0.25. The final columns apply to all four
speed errors. The sustained push decides every row.

| Age ms | Capture | v m/s |  Stop |  Body | Buffer | Spread | Drift |   Air |  Wash | Error 24 | Error 10 | Error 5 | Error 3 |  Step |  Flip | Tail | Min door |
| -----: | ------: | ----: | ----: | ----: | -----: | -----: | ----: | ----: | ----: | -------: | -------: | ------: | ------: | ----: | ----: | ---: | -------: |
|     74 |   16.04 |  0.10 |  4.80 | 11.16 |   8.00 |   1.05 |  0.00 | 27.90 |  7.44 |    12.84 |     5.35 |    2.68 |    1.61 | 11.29 | 22.58 |    ∞ |     None |
|     74 |   16.04 |  0.15 |  7.61 | 11.16 |   8.00 |   1.66 |  0.00 | 30.40 |  8.11 |    14.18 |     5.91 |    2.95 |    1.77 | 11.29 | 22.58 |    ∞ |     None |
|     74 |   16.04 |  0.20 | 10.70 | 11.16 |   8.00 |   2.34 |  0.00 | 32.91 |  8.77 |    15.51 |     6.46 |    3.23 |    1.94 | 11.29 | 22.58 |    ∞ |     None |
|     74 |   16.04 |  0.30 | 17.72 | 11.16 |   8.00 |   3.87 |  0.00 | 37.90 | 10.11 |    18.18 |     7.57 |    3.79 |    2.27 | 11.29 | 22.58 |    ∞ |     None |
|     91 |   16.04 |  0.10 |  4.97 | 11.16 |   8.00 |   1.09 |  0.00 | 28.67 |  7.65 |    13.25 |     5.52 |    2.76 |    1.66 | 12.25 | 24.50 |    ∞ |     None |
|     91 |   16.04 |  0.15 |  7.86 | 11.16 |   8.00 |   1.73 |  0.00 | 31.17 |  8.31 |    14.58 |     6.08 |    3.04 |    1.82 | 12.25 | 24.50 |    ∞ |     None |
|     91 |   16.04 |  0.20 | 11.04 | 11.16 |   8.00 |   2.43 |  0.00 | 33.67 |  8.98 |    15.92 |     6.63 |    3.32 |    1.99 | 12.25 | 24.50 |    ∞ |     None |
|     91 |   16.04 |  0.30 | 18.23 | 11.16 |   8.00 |   4.02 |  0.00 | 38.67 | 10.31 |    18.58 |     7.74 |    3.87 |    2.32 | 12.25 | 24.50 |    ∞ |     None |
|     91 |   20.79 |  0.10 |  4.97 | 11.16 |   8.00 |   1.09 |  0.00 | 28.67 |  7.65 |    13.25 |     5.52 |    2.76 |    1.66 | 12.25 | 24.50 |    ∞ |     None |
|     91 |   20.79 |  0.15 |  7.86 | 11.16 |   8.00 |   1.73 |  0.00 | 31.17 |  8.31 |    14.58 |     6.08 |    3.04 |    1.82 | 12.25 | 24.50 |    ∞ |     None |
|     91 |   20.79 |  0.20 | 11.04 | 11.16 |   8.00 |   2.43 |  0.00 | 33.67 |  8.98 |    15.92 |     6.63 |    3.32 |    1.99 | 12.25 | 24.50 |    ∞ |     None |
|     91 |   20.79 |  0.30 | 18.23 | 11.16 |   8.00 |   4.02 |  0.00 | 38.67 | 10.31 |    18.58 |     7.74 |    3.87 |    2.32 | 12.25 | 24.50 |    ∞ |     None |

## Lasting residual after braking

A constant residual speed w after station keeping adds w × t after
the brake checkpoint. It has no finite displacement bound for unbounded
time even with zero rotor drag. A pair of stuck zeros never earns clearance.
The guard refuses exposed translations and launch. It keeps the old angle
veto. An outward command cannot be proved against the stated maximum push,
even with both signs correct, no overshoot and perfect sensors. The independent
review plant also drifts at neutral. Losing the camera or link would remove
any guarantee of continuing corrective commands.

On 944f3550e the original 45 cm/s residual hit the 87, 100 and 120 cm frames at
0.780, 0.925 and 1.145 seconds. At 30 and 15 cm/s it hit the 87 cm frame
at 1.165 and 2.335 seconds. The new tests keep the residual active through
the entire exposure. A forced mid-door start remains hazardous regardless
of whether the guard would have allowed entry.

## Why braking decides

U is the change in air velocity relative to the wind already balanced by the
controller. Count actual initial drift once. A full change from −0.45 to
+0.45 before compensation adapts is 0.90 m/s. The simulated dynamics use
dv/dt = k(U − v) + control. For zero initial drift an abrupt step moves
U × (R − (1 − exp(−kR))/k) before braking. At 350 ms, 0.45 m/s and 3/s,
that is 6.00 cm. Dropping beneficial damping gives the more conservative
8.27 cm. At 250 ms that upper bound is 4.22 cm, before adding age.

The guard bounds the speed norm over all directions by dropping damping.
It starts at the larger measured speed or possible command speed, adds
rate error and wash once, then adds p = k_max × |ΔU| acceleration over R.
For starting bound s, travel is at most sR + pR²/2 + (s + pR)²/(2(b − p))
**only if b > p**, where b is the total available brake. Require the entire
ball inside the already checked stop sweep after body, capture at receipt,
height discrepancy and buffer. For a single step, finite authority needs
k < 2/s. For a reversal it needs k < 1/s. Equality has no positive margin.
The reserve covers up to 3/s by refusing the exposed stop. Even k = 1/s
cannot guarantee a reversal. More thrust, a measured bound on the duration
of the mismatch or an independently proven escape path would change this
calculation.

## Evidence and limits

[Faessler, Franchi and Scaramuzza, sections III and VII](https://arxiv.org/pdf/1712.02402)
report coefficients from 0.236 to 0.544/s on their 610 g quadrotor.
[Hrishikeshavan's shroud experiment](https://drum.lib.umd.edu/items/ba54733c-f18a-40b9-94a6-2bf6fdf86987)
found up to 80% additional drag in edgewise gusts. Multiplying 0.544 by 1.8
suggests an **assumed** nominal 1/s. Neither experiment measured a Neo 2.
The 3/s stress ceiling and 0.45 m/s internal draught are design assumptions.

[DJI lists 0.160 kg](https://www.dji.com/uk/neo-2/specs?set_region=GB)
with the transceiver. Assume four non-overlapping 70 mm discs and air density
1.225 kg/m³. A = 0.01539 m². In [ideal hover momentum theory, p. 11](https://www.easa.europa.eu/sites/default/files/dfu/vrs_-_d-1.1_-_vrs_knowledge.pdf#page=11),
vi = √(mg/(2ρA)) ≈ 6.45 m/s. Turning all disc flow to body lateral speed
gives k ≤ ρAvi/m = g/(2vi). Even allowing twice that mass flow gives
k ≤ g/vi ≈ 1.52/s for this mechanism alone. Shrouds, fuselage, recirculation
and control transients fall outside that idealised estimate.

FlightGuard treats a missing metre of horizontal air around any translated
stop as possible jambs. Unknown cells count. This can reject ordinary walls
and narrow corridors. Maps can veto wider openings through
`DraughtSpace.crossesOpening`. The geometric test cannot identify an
unmarked jet in a fully clear hall. The existing full outdoor proof remains
mandatory. No wish or hover estimate gives credit against either stop.

A neutral hover monitors horizontal speed and acceleration from both sensors.
Excess from either revokes calm, latches `strongDraught` for the sortie
and lets the phone suggest “Close the window”. The separate
`noDraughtStop` means the brake proof fails even in apparently calm air.
Noise or residual commanded motion can trigger a refusal. Stabilised wind
may be invisible to both sensors. Real autonomy needs the new
[`draught` bench evidence](../../../../docs/drone/BENCH.md#required-evidence-for-draught)
as well as all previous keys. Hardware keeps at least 0.45 m/s residual.

## Observed limits in simulation

- With a forced start centred in a 146 cm doorway, a 2 m/s step at k = 1/s
  reached the jamb after 1.28 s at 0.809 m/s with the simulated controller.
  Giving the entire brake to the lateral axis after the sender and delivery
  interval gave contact after 1.128 s at 0.827 m/s, about 0.055 J of
  lateral kinetic energy. A separate 650 ms pulse missed in both plants.
- In the ideal full-brake grid with 0.01/s increments and 600 s of continued
  flow, the largest k without contact was 2/s for a 0.45 m/s change and
  1/s for a reversal. Those equality cases lack positive holding margin.
  A single-step reserve sized at 1/s failed all eight rate and age cases
  when forced at 3/s. The seeded 2,400-case force attack issued no crossing
  commands. Forced crossings gave 862 contacts. Of the 823 comparisons with
  a finite individual force bound, none exceeded that bound.
- At a single wall 1.5 m away the independent plant could move away in
  still air. An imposed 0.45 m/s residual defeated retreat and produced
  contact at 3.15 s. The 1,600 paired trials granted zero marked openings.
  Without the opening, 382 isolated-limit cases were permitted. All 382
  cleared the brake checkpoint and crossed a limit under eight seconds of
  continuous imposed drift without further control. This remains an
  **unresolved safety failure** for unbounded residuals outside openings.
  The test reports these crossings separately. A passing software test
  does not certify containment or authorise a flight.
- In the original 1,600 closed-loop cases with calm air or brief pulses,
  there were zero contacts. The count of moving commands dropped from
  29,014 to 353. The metre exclusion and latched refusal have a substantial
  cost. The tests measure decisions on simulated inputs, not scan coverage.

## Reproduce in the cloud container

From the repository root on the pushed branch, in a Swift 6.2 Linux container,
run the 240,000 force cases, 480,000 paired opening and isolated-limit cases, the brake grid and the
deliberate passage tests with one command.

```sh
DRONE_FULL_DRAUGHT=1 swift test --package-path apps/ios/Modules/DroneKit -c release --jobs 2 --disable-sandbox --no-parallel --scratch-path "$PWD/.swift-scratch/DroneKit" --filter 'fullDraftHalfway|reviewClosedLoop|reviewDraft|reviewSingleWall|[Dd]raught|draftChange|infiniteStop|forceLaw|pushAtEither|shorterSender|noPassageWhen|excessiveHover|explicitOpening|sustainedPush|deliberateDoor'
```

Run individual safety mutations from the repository root with
`~/.cache/drone-scan/bin/compile timeout 285 python3 apps/ios/Modules/DroneKit/draught_mutations.py`.
The script compiles a temporary copy for each change and checks the named
test fails at an assertion.
