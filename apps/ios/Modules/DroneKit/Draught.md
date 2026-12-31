# Simulated Neo 2 doorway clearance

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

Distances are cm per side except the forward stop. The finite columns
diagnose the approach **only**. For age a, let R = a + 0.25 and T = R + v/0.9.
Stop is vR + v²/1.8. Spread is stop × sin(0.15 + 0.1R). Wash uses the
assumed maximum 12 cm/s over T. Each error column is its rate times T.
The measured transverse speed is zero. Step and flip are alternatives,
each an upper bound on the additional reaction travel ½ k ΔU R². They
use k = 3/s and respectively 0.45 and 0.90 m/s change. The last two columns
apply to **all four** speed-error choices. Continuing push defeats the brake
in every row. A finite sum ending at neutral would miss that failure.

| Age ms | Capture | v m/s |  Stop |  Body | Buffer | Spread | Drift | Wash | Error 24 | Error 10 | Error 5 | Error 3 | Step |  Flip | Lateral brake | Min door |
| -----: | ------: | ----: | ----: | ----: | -----: | -----: | ----: | ---: | -------: | -------: | ------: | ------: | ---: | ----: | ------------: | -------: |
|     74 |   16.04 |  0.10 |  3.80 | 11.16 |   8.00 |   0.69 |  0.00 | 5.22 |    10.44 |     4.35 |    2.18 |    1.31 | 7.09 | 14.17 |             ∞ |   Closed |
|     74 |   16.04 |  0.15 |  6.11 | 11.16 |   8.00 |   1.11 |  0.00 | 5.89 |    11.78 |     4.91 |    2.45 |    1.47 | 7.09 | 14.17 |             ∞ |   Closed |
|     74 |   16.04 |  0.20 |  8.70 | 11.16 |   8.00 |   1.58 |  0.00 | 6.55 |    13.11 |     5.46 |    2.73 |    1.64 | 7.09 | 14.17 |             ∞ |   Closed |
|     74 |   16.04 |  0.30 | 14.72 | 11.16 |   8.00 |   2.67 |  0.00 | 7.89 |    15.78 |     6.57 |    3.29 |    1.97 | 7.09 | 14.17 |             ∞ |   Closed |
|     91 |   16.04 |  0.10 |  3.97 | 11.16 |   8.00 |   0.73 |  0.00 | 5.43 |    10.85 |     4.52 |    2.26 |    1.36 | 7.85 | 15.70 |             ∞ |   Closed |
|     91 |   16.04 |  0.15 |  6.37 | 11.16 |   8.00 |   1.17 |  0.00 | 6.09 |    12.18 |     5.08 |    2.54 |    1.52 | 7.85 | 15.70 |             ∞ |   Closed |
|     91 |   16.04 |  0.20 |  9.04 | 11.16 |   8.00 |   1.66 |  0.00 | 6.76 |    13.52 |     5.63 |    2.82 |    1.69 | 7.85 | 15.70 |             ∞ |   Closed |
|     91 |   16.04 |  0.30 | 15.23 | 11.16 |   8.00 |   2.79 |  0.00 | 8.09 |    16.18 |     6.74 |    3.37 |    2.02 | 7.85 | 15.70 |             ∞ |   Closed |
|     91 |   20.79 |  0.10 |  3.97 | 11.16 |   8.00 |   0.73 |  0.00 | 5.43 |    10.85 |     4.52 |    2.26 |    1.36 | 7.85 | 15.70 |             ∞ |   Closed |
|     91 |   20.79 |  0.15 |  6.37 | 11.16 |   8.00 |   1.17 |  0.00 | 6.09 |    12.18 |     5.08 |    2.54 |    1.52 | 7.85 | 15.70 |             ∞ |   Closed |
|     91 |   20.79 |  0.20 |  9.04 | 11.16 |   8.00 |   1.66 |  0.00 | 6.76 |    13.52 |     5.63 |    2.82 |    1.69 | 7.85 | 15.70 |             ∞ |   Closed |
|     91 |   20.79 |  0.30 | 15.23 | 11.16 |   8.00 |   2.79 |  0.00 | 8.09 |    16.18 |     6.74 |    3.37 |    2.02 | 7.85 | 15.70 |             ∞ |   Closed |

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

## Reproduce in the cloud container

From the repository root on the pushed branch, in a Swift 6.2 Linux container,
run the 240,000-case search, the brake grid, the controller check and the
deliberate passage tests with one command.

```sh
DRONE_FULL_DRAUGHT=1 swift test --package-path apps/ios/Modules/DroneKit -c release --jobs 2 --disable-sandbox --no-parallel --scratch-path "$PWD/.swift-scratch/DroneKit" --filter 'Draught|draftChange|infiniteStop|forceLaw|pushAtEither|shorterSender|noPassageWhen|excessiveHover|explicitOpening|sustainedPush|deliberateDoor'
```
