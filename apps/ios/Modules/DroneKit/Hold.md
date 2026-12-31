# Simulated station keeping

Doorways remain closed. The simulated response model is conditional on an
operating onboard hold. It gives no hardware permission.

## What is assumed

[DJI's specifications](https://www.dji.com/uk/neo-2/specs?set_region=GB)
list 10.7 m/s wind resistance (level 5). Claimed vertical and horizontal
hover accuracy is ±0.10 and ±0.30 m with vision, ±0.50 and ±1.50 m with
satellites. Those are manufacturer claims. They provide no measured step
response, simultaneous brake and hold authority, or maximum excursion.
The new [station-hold bench test](../../../../docs/drone/BENCH.md) remains
unpassed. Hardware retains its 0.45 m/s minimum and all locks.

Assume a fixed drag coefficient k in [0, 3]/s and signed air speed U
within ±0.45 m/s on the disturbance axis. The simulator integrates the
perturbation v separately from the commanded velocity. It uses
`v' = k(U(t) − v) − clamp(k U(t−L), ±A)`. The assumed nominal delay L
is 0.35 s and authority A is 6 m/s². At k = 3 that can cancel 2 m/s of
steady air, 5.35 times below the stated wind speed. The guard sizes for
0.70 s and 3 m/s² together. Even halved authority exceeds 1.35 m/s²
for a step from rest and 2.70 m/s² for the full change on reversal.
The 0.9 m/s² stressed stick brake is separate. The assumed combined
capability needs direct measurement. This is an ideal delayed air estimate
in simulation. Neither camera velocity nor controller velocity measures
the wind directly.

For constant k with no saturation, let q solve `q' = k(U − q)` from rest.
Then v equals q(t) minus q(t−L). The displacement relative to the initial
reference is the integral of q over the trailing L seconds. Because
|q| ≤ 0.45, displacement from **any** time to any later time is at most
2 × 0.45 × L = 0.63 m, including reversals and arbitrarily long hover.
A steady step from still air uses at most half. A varying k, clipping,
an incorrect delayed estimate or failed hold invalidates this argument.
The simulation can remove the hold and leave the weaker servo alone.

The continuing trim has its own bounded position integral. Simulation
filters a bounded bias and restores offset x by `x' = bias − x / 0.15`.
The assumed 0.06 m/s input floor covers the simulated background input.
Surface wash contributes up to 0.12 m/s separately. The offset remains
within 0.15 times the input bound from the reference, so reserve twice
that excursion between arbitrary times. Guard B is the largest observed
speed on either stream plus the larger of 3σ and 0.03 m/s, floored at
0.06 m/s. It requires a second of neutral, varying samples, no more than
0.10 m movement, agreement, ages ≤150 ms, gaps ≤200 ms and changes on both streams within 300 ms. No reduction
for correlated samples. This observed upper envelope alone cannot bound
future wind. After 4 s or 0.5 m use B = 0.45 again. The older 16-block
room-air diagnostic never grants permission.

The horizontal wind term is the larger of 0.45 times the complete stop
horizon and 0.63 + 0.30 B. Keep wash, capture, velocity error, attitude,
cross drift and buffer separate. Use the original full vertical reserve.
Before witnessing hold the old metre halo remains for translation. On
launch and after witnessing hold, prove one continuous clear box containing
the enlarged sweep, at least 2.50 m across and at least a metre wider
than the original sweep on each horizontal axis. The spare span can sit
away from a single wall. Every explicitly mapped opening stays closed.
A generic FreeSpace cannot identify an unlabelled wide opening in a large
room. Such a map cannot establish absence of a jet.

## Opposing drift

Only allow a small horizontal cardinal request (≤0.15 m/s), with no yaw
and both new measurements opposing it within 0.1 rad at >3 to ≤10 cm/s.
Require settled, observed hold. Keep all ordinary stopping, freshness,
mission and map checks. A separate isotropic reach adds the two unsigned
travel lengths, with both signs possible, full 3D body corner, buffer,
capture, larger velocity error, measured drift, lag, response, weak
brake, both servo tails, wash, trim and gust. Check the entire pulse
against the confirmed boundary, ceiling and free space. No further pulse
can follow until the neutral observation qualifies again.

A physical guarantee of increasing clearance from the first instant is
impossible with inward velocity and a delayed response. Protect that
inward excursion independently. The **commanded centreline** must have a
continuously increasing certified horizontal clearance. Find the largest
proved centred square at the protected height to within 0.13 mm. Require
an expanded square at the endpoint, growing its half-width by the entire
distance. It contains every interpolated square. This excludes lateral
moves, corners, stops in unobserved air and reversals in open space.
Hold loss in simulation asserts the aircraft's landing demand. Disagreement,
expired data and drift excess remove the reduction. Excess drift or a
velocity conflict on a tracked camera fix requires another observed hover.
Without one the guard commands ordinary landing after two seconds.
Neither neutral nor
a landing demand physically contains a failed aircraft in an unlimited jet.

## Room comparison

Full horizontal × vertical box in cm for a straight flight. The stop length
adds to the forward dimension. The final room probe includes the extra
observed span. It may be offset. F's metre.md measured the **real tracker on
simulated pictures**. The joined first-query median across mixed speeds was
207.56 × 170.18 cm. Rows below are matched calculations, using home medians
73 ms age, 7.49 cm capture, 24.09 cm/s velocity allowance, 0.03° tilt,
0.83 cm height discrepancy and 1.18 cm/s transverse speed as a proxy for
hover speed. B = 25.27 cm/s is illustrative. Use 12 cm/s wash throughout,
no prior yaw, 0.9 m/s² braking here and the joined 1.2 m/s² in its column.

|  m/s |        Joined |    Measured B |        Full B | Room probe, full B | Stop cm |
| ---: | ------------: | ------------: | ------------: | -----------------: | ------: |
| 0.10 | 153.5 × 125.8 | 238.2 × 141.5 | 250.1 × 141.5 |      252.9 × 141.5 |     4.8 |
| 0.30 | 181.0 × 148.8 | 259.9 × 177.5 | 271.7 × 177.5 |      294.5 × 177.5 |    17.7 |
| 0.60 | 224.7 × 183.3 | 296.0 × 231.5 | 307.9 × 231.5 |      360.6 × 231.5 |    45.4 |

The matched cap includes the transverse component. These are requested
boxes, before the direction veto. In particular 1.18 cm/s across 0.10 m/s
is 0.117 rad. It still blocks translation unless the retreat conditions
hold. The matched inputs combine medians, not a single observed frame.

### Short simulated trials

The 4 × 5 × 2.5 m room test starts at flight height with a known map.
A synthetic pair follows the commanded motion with 150 ms visual delay,
50 ms controller delay, 100 ms command delivery, 75 ms command lag,
220 ms servo response and 0.9 m/s² braking. It uses F's median error
allowances and a 0.6 cm/s peak oscillating lateral speed. It crosses 2 m
at requested 0.10, 0.30 and 0.60 m/s in 21.85, 8.55 and 5.75 s including
1.5 s hover. These are guard tests without a tracker or explorer in the
loop. They do not establish a scan or a crossing on the real tracker.

A separate 480-case search placed one wall within 10 cm either side of
refusal on both profiles. The 233 issued corrections retained at least
4.51 cm beyond the buffer through the ten-second attack. The search
includes wrong signs, delayed interruption, reversal and saturated trim.
It is a one-axis test. The old independent after-controller residual
remains a failure case. An uncorrected 45 cm/s drift still hits the
single wall at 3.15 s.

The simulated plant was also **forced** halfway into a 146 cm doorway
with no recovery commands. Loss means the backup servo remains but its
landing demand goes unanswered. Speeds below are normal to the jamb at
first detected contact. No passage permission was issued.

| Flow, k       | Hold              | Double delay, half authority | Lost at onset     | Lost at 350 ms    |
| ------------- | ----------------- | ---------------------------- | ----------------- | ----------------- |
| 0.45 m/s, 3/s | clear 8 s         | clear 8 s                    | 4.39 s, 0.099 m/s | 4.14 s, 0.098 m/s |
| 2 m/s, 1/s    | 2.87 s, 0.049 m/s | 1.00 s, 0.717 m/s            | 1.29 s, 0.753 m/s | 1.09 s, 0.795 m/s |

At a single wall 1.45 m away, a separate simulated trial obeyed LAND
100 ms after the first delivered loss indication. With double delay and
half authority, losing hold at onset, 350 ms and 700 ms gave three safe
landings under 0.45 m/s flow. The same three trials at 2 m/s hit the
wall at 0.969, 0.986 and 1.064 m/s respectively. The landing demand
cannot contain this exposure.

In the earlier negative controls, 862 of 2,400 forced passages hit with
only the weak brake. All 305 permitted isolated-limit trials with an
unlimited post-controller residual hit within eight seconds. That plant
violates the bounded hold assumption. The 1,600 marked-opening trials
issued zero permissions. The separate 1,600 short closed-loop reviewer
episodes had zero contacts, with 300 moving commands total.

## Doorways

**None.** The opening veto decides every row. The 63 cm reversal dominates
the hypothetical radial sum. No row buys a passage. F's prescribed door
path used the real tracker on simulated images. P50 and P95 age/capture
pairs are 74 ms / 16.04 cm and 91 ms / 20.79 cm. Use a square approach,
no cross drift, 0.9 m/s² brake, the same illustrative 1.18 cm/s hover
speed and the listed rate allowance. Terms are per side in cm. The width
is twice the sum before the room and opening tests, rounded at the end.

|  ms |  m/s | Rate cm/s | Body | Buffer | Capture | Heading | Rate growth | Wash | Gust | Trim | Width cm | Passage |
| --: | ---: | --------: | ---: | -----: | ------: | ------: | ----------: | ---: | ---: | ---: | -------: | ------- |
|  74 | 0.10 |        24 | 11.2 |    8.0 |    16.0 |     1.0 |        12.8 |  7.4 | 63.0 |  7.6 |    254.2 | none    |
|  74 | 0.10 |        10 | 11.2 |    8.0 |    16.0 |     1.0 |         5.4 |  7.4 | 63.0 |  3.4 |    230.8 | none    |
|  74 | 0.10 |         5 | 11.2 |    8.0 |    16.0 |     1.0 |         2.7 |  7.4 | 63.0 |  1.9 |    222.4 | none    |
|  74 | 0.10 |         3 | 11.2 |    8.0 |    16.0 |     1.0 |         1.6 |  7.4 | 63.0 |  1.8 |    220.2 | none    |
|  74 | 0.15 |        24 | 11.2 |    8.0 |    16.0 |     1.7 |        14.2 |  8.1 | 63.0 |  7.6 |    259.4 | none    |
|  74 | 0.15 |        10 | 11.2 |    8.0 |    16.0 |     1.7 |         5.9 |  8.1 | 63.0 |  3.4 |    234.5 | none    |
|  74 | 0.15 |         5 | 11.2 |    8.0 |    16.0 |     1.7 |         3.0 |  8.1 | 63.0 |  1.9 |    225.6 | none    |
|  74 | 0.15 |         3 | 11.2 |    8.0 |    16.0 |     1.7 |         1.8 |  8.1 | 63.0 |  1.8 |    223.1 | none    |
|  74 | 0.20 |        24 | 11.2 |    8.0 |    16.0 |     2.3 |        15.5 |  8.8 | 63.0 |  7.6 |    264.8 | none    |
|  74 | 0.20 |        10 | 11.2 |    8.0 |    16.0 |     2.3 |         6.5 |  8.8 | 63.0 |  3.4 |    238.3 | none    |
|  74 | 0.20 |         5 | 11.2 |    8.0 |    16.0 |     2.3 |         3.2 |  8.8 | 63.0 |  1.9 |    228.8 | none    |
|  74 | 0.20 |         3 | 11.2 |    8.0 |    16.0 |     2.3 |         1.9 |  8.8 | 63.0 |  1.8 |    226.1 | none    |
|  74 | 0.30 |        24 | 11.2 |    8.0 |    16.0 |     3.9 |        18.2 | 10.1 | 63.0 |  7.6 |    275.8 | none    |
|  74 | 0.30 |        10 | 11.2 |    8.0 |    16.0 |     3.9 |         7.6 | 10.1 | 63.0 |  3.4 |    246.2 | none    |
|  74 | 0.30 |         5 | 11.2 |    8.0 |    16.0 |     3.9 |         3.8 | 10.1 | 63.0 |  1.9 |    235.6 | none    |
|  74 | 0.30 |         3 | 11.2 |    8.0 |    16.0 |     3.9 |         2.3 | 10.1 | 63.0 |  1.8 |    232.5 | none    |
|  91 | 0.10 |        24 | 11.2 |    8.0 |    20.8 |     1.1 |        13.3 |  7.6 | 63.0 |  7.6 |    265.0 | none    |
|  91 | 0.10 |        10 | 11.2 |    8.0 |    20.8 |     1.1 |         5.5 |  7.6 | 63.0 |  3.4 |    241.1 | none    |
|  91 | 0.10 |         5 | 11.2 |    8.0 |    20.8 |     1.1 |         2.8 |  7.6 | 63.0 |  1.9 |    232.6 | none    |
|  91 | 0.10 |         3 | 11.2 |    8.0 |    20.8 |     1.1 |         1.7 |  7.6 | 63.0 |  1.8 |    230.3 | none    |
|  91 | 0.15 |        24 | 11.2 |    8.0 |    20.8 |     1.7 |        14.6 |  8.3 | 63.0 |  7.6 |    270.3 | none    |
|  91 | 0.15 |        10 | 11.2 |    8.0 |    20.8 |     1.7 |         6.1 |  8.3 | 63.0 |  3.4 |    244.8 | none    |
|  91 | 0.15 |         5 | 11.2 |    8.0 |    20.8 |     1.7 |         3.0 |  8.3 | 63.0 |  1.9 |    235.8 | none    |
|  91 | 0.15 |         3 | 11.2 |    8.0 |    20.8 |     1.7 |         1.8 |  8.3 | 63.0 |  1.8 |    233.2 | none    |
|  91 | 0.20 |        24 | 11.2 |    8.0 |    20.8 |     2.4 |        15.9 |  9.0 | 63.0 |  7.6 |    275.7 | none    |
|  91 | 0.20 |        10 | 11.2 |    8.0 |    20.8 |     2.4 |         6.6 |  9.0 | 63.0 |  3.4 |    248.7 | none    |
|  91 | 0.20 |         5 | 11.2 |    8.0 |    20.8 |     2.4 |         3.3 |  9.0 | 63.0 |  1.9 |    239.1 | none    |
|  91 | 0.20 |         3 | 11.2 |    8.0 |    20.8 |     2.4 |         2.0 |  9.0 | 63.0 |  1.8 |    236.3 | none    |
|  91 | 0.30 |        24 | 11.2 |    8.0 |    20.8 |     4.0 |        18.6 | 10.3 | 63.0 |  7.6 |    286.8 | none    |
|  91 | 0.30 |        10 | 11.2 |    8.0 |    20.8 |     4.0 |         7.7 | 10.3 | 63.0 |  3.4 |    256.7 | none    |
|  91 | 0.30 |         5 | 11.2 |    8.0 |    20.8 |     4.0 |         3.9 | 10.3 | 63.0 |  1.9 |    246.0 | none    |
|  91 | 0.30 |         3 | 11.2 |    8.0 |    20.8 |     4.0 |         2.3 | 10.3 | 63.0 |  1.8 |    242.8 | none    |

## Reproduce

Use `DRONE_HOLD_MUTATIONS=1 python3 apps/ios/Modules/DroneKit/draught_mutations.py`
inside the shared compile slot to exercise the ten station-keeping mutations.

Cloud container, from the repository root, including 240,000 retreat
trials with at least 100,000 permissions and the earlier failed-hold
counterexamples extended to 800,000 trials.

```sh
DRONE_FULL_DRAUGHT=1 swift test --package-path apps/ios/Modules/DroneKit -c release --jobs 2 --disable-sandbox --no-parallel --scratch-path "$PWD/.swift-scratch/DroneKit" --filter 'station|[Hh]old|fullDraftHalfway|reviewClosedLoop|reviewDraft|reviewSingleWall|[Dd]raught'
```
