# Loss of camera position in simulation

## Deadline for losing the camera on the joined guard

**Simulation uses five seconds after the proved hold first fails, chosen by the
project coordinator, not by the owner.** Before any real flight the owner must be
asked with numbers measured on the real drone. Until then bench key `hold-time`
keeps hardware autonomy locked. The constant is `CameraOutage.graceSeconds`.
Flicker does not restart it. Cut the wait short for a net-motion alarm, hard reserve,
loss of supervision or aircraft demand. There is no separate fence trigger.

Immediate descent minimizes the three adverse outcomes in the permanent-loss
model, but pre-empts all recoveries in the two-second transient model. Five
seconds is the shortest positive choice. It allows 994.00 and 946.69 recoveries
per 1,000 temporary outages in the two bands. No longer choice adds recoveries
in this comparison. At the strongest draught band and a 1 m wall the trade is
particularly costly, with 11.46 contacts per 1,000 permanent outages at five
seconds. The estimates depend on the assumed mix of failed holds, wall distances,
visitor timing and outage duration. They do not establish safe real-world limits.

## Why slow sway still trips the position witness

The witness compares camera travel with the sum of controller speeds rounded to
0.1 m/s. It allows 0.03 m plus three sigma of both fixes, 0.09 m in all. The honest
timing part is one delay of 0.13 s times the speed, 0.005 to 0.017 m. Rounding, bias
and gain move the sum by 0.027 to 0.073 m **per second** in honest sway, so a bounded
timing term is gone within a second. First trip in seconds over 20 minutes, six
seeds, in a Python port that reproduces the Swift trip times. "–" is no trip:

| Extra allowance  | Sway 6 cm/s               | Sway 12 cm/s            | Frozen camera, 7 cm/s drift |
| ---------------- | ------------------------- | ----------------------- | --------------------------: |
| none             | 13, 6, 2, 9, 19, 15       | 17, 237, 17, 48, 48, 17 |                     1.0–1.8 |
| one 0.13 s delay | 13, 18, 2, 9, 23, 23      | 991, –, 80, 48, 48, 17  |                     1.2–1.8 |
| delay and 5 mm   | 13, 18, 2, 9, 23, 23      | –, –, 80, 49, 174, 17   |                     1.2–2.2 |
| 0.1 m            | 40, 30, 60, 34, 24, 24    | none                    |                     2.1–3.9 |
| 0.2 m            | 43, 606, 294, 47, 36, 161 | none                    |                     3.0–6.9 |
| 0.4 m            | none                      | none                    |                    5.1–12.4 |

The former rounding allowance, half a count times the time since the last anchor, had
no cap and accepted a camera that slid 23 m. It is gone: the limit is the joined 9 cm.
Only about 0.4 m cures the sway, and lets a frozen camera run five times longer. That is
a weaker check, so the witness stays as it is.

## Recorded frequency of losing position

Two selected **137 s flight prefixes** with realistic packets, tracker and
simulator 70fe4e803, guard d9b72dbfb and explorer 2db0eaff8 both lost lock.
They give 7 episodes in 2 partial flights, or 3.5 per recorded prefix. This is
a failure-selected sample. No representative full-battery frequency can be
inferred. A stale guard decision alone does not count as a tracker loss.

| Tracker and sample                                     | Flights with loss | Loss runs | Episodes after flicker grouping | Still lost at end |
| ------------------------------------------------------ | ----------------: | --------: | ------------------------------: | ----------------: |
| Current, home 6                                        |               1/1 |         3 |                               2 |                 1 |
| Current, home 8                                        |               1/1 |         5 |                               5 |                 1 |
| Re-finding experiment v5, same two recordings replayed |               2/2 |         8 |                               7 |                 0 |
| Current, eight whole batteries                         | pending tick logs |         — |                               — |                 — |
| Re-finding, eight whole batteries                      | pending tick logs |         — |                               — |                 — |

Count runs of false `lock` during `flying`. A new episode needs at least 0.5 s
of intervening lock. For example a 0.2 s flicker splits the last loss in home 6
into two runs. In v5 replay the final episodes regained lock after 1.29 and
1.98 s respectively, followed by at least 0.5 s of lock. This is the paired
picture replay, with flight paths held fixed. It does not predict new flight
paths or serve as guard recovery evidence. To reproduce from DroneKit, use

```bash
R=~/.cache/drone-scan/out/c/refind
python3 Experiments/lock_losses.py "$R"/base/home-*/ticks.jsonl "$R"/{baseline,v5}/{6,8}.csv
```

Apply the same script to each cloud arm's `home-*/ticks.jsonl`.

## What the columns measure

Run `python3 Experiments/deadlines.py` from DroneKit. Each table uses 2,160
paired draws, 720 per wall distance. The event columns are weighted counts
per **1,000 losses**, with permanent outages except in the last column.
Distance maxima are in metres across the sampled cases. The operating
assumptions and random seeds are shared between time limits and bands.

- **Left clear air** counts actual hull incursions into the final 8 cm of
  clearance to a wall or permission edge, including crossings. It is different
  from expiry of the possible-position bound that starts the timer.
- **Contact** counts a physical wall strike before or during descent.
  **Person** counts a touchdown overlapping a sitting visitor for each
  stated visit probability. Exclude earlier wall strikes. **Exits** counts
  actual permission-edge crossings on the ranch, per 1,000 of all losses.
- **Worst outside** is maximum hull overrun of the permission edge.
  **Travel** is maximum integrated horizontal distance up to planned touchdown
  without clipping at a wall. Neither is a bound.
- **Recovered** uses a separate transient case. Give the camera a fix at
  2 s followed by 0.5 s of stable fixes. Count a recovery only if still inside,
  without wall contact and without LAND by 2.5 s. Give no credit for the rest
  of that flight. No assumed frequency of temporary outages enters the other
  columns.

**Keep the space below clear until the motors stop.** The effect of this
prompt has not been measured. If it prevents 90% of otherwise overlapping
visits independently, multiply each person column by 0.10. For five seconds
and a 1/20 visitor probability this gives 2.18 and 2.08 overlaps per 1,000
instead of 21.83 and 20.82. With no compliance the printed rates stand.
The model grants no clearance, contact or battery benefit for asking.

### Draught 0–12 cm/s

| Wall m | T s | Left clear air | Contact | Person 2/5 | Person 1/20 | Person 1/50 | Exits | Worst outside m | Travel m | Recovered |
| ------ | --: | -------------: | ------: | ---------: | ----------: | ----------: | ----: | --------------: | -------: | --------: |
| all    |   0 |           0.00 |    0.00 |     154.11 |       19.26 |        7.71 |  0.00 |            0.00 |     0.78 |      0.00 |
| all    |   5 |           0.11 |    0.01 |     174.67 |       21.83 |        8.73 |  0.01 |            0.04 |     1.01 |    994.00 |
| all    |  10 |           0.76 |    0.31 |     193.04 |       24.13 |        9.65 |  0.07 |            0.27 |     1.46 |    994.00 |
| all    |  20 |           3.01 |    2.26 |     235.65 |       29.46 |       11.78 |  0.31 |            1.01 |     2.37 |    994.00 |
| all    |  30 |           4.67 |    3.64 |     282.94 |       35.37 |       14.15 |  0.53 |            1.77 |     3.27 |    994.00 |
| 1      |   0 |           0.00 |    0.00 |     138.78 |       17.35 |        6.94 |  0.00 |            0.00 |     0.67 |      0.00 |
| 1      |   5 |           0.33 |    0.04 |     161.25 |       20.16 |        8.06 |  0.04 |            0.04 |     0.96 |    994.12 |
| 1      |  10 |           2.29 |    0.92 |     181.53 |       22.69 |        9.08 |  0.21 |            0.27 |     1.35 |    994.12 |
| 1      |  20 |           9.04 |    6.79 |     225.28 |       28.16 |       11.26 |  0.92 |            1.01 |     2.26 |    994.12 |
| 1      |  30 |          13.88 |   10.79 |     279.13 |       34.89 |       13.96 |  1.58 |            1.77 |     3.17 |    994.12 |
| 2.5    |   0 |           0.00 |    0.00 |     154.97 |       19.37 |        7.75 |  0.00 |            0.00 |     0.75 |      0.00 |
| 2.5    |   5 |           0.00 |    0.00 |     171.55 |       21.44 |        8.58 |  0.00 |            0.00 |     1.01 |    993.71 |
| 2.5    |  10 |           0.00 |    0.00 |     189.52 |       23.69 |        9.48 |  0.00 |            0.00 |     1.46 |    993.71 |
| 2.5    |  20 |           0.00 |    0.00 |     240.88 |       30.11 |       12.04 |  0.00 |            0.00 |     2.37 |    993.71 |
| 2.5    |  30 |           0.12 |    0.12 |     285.38 |       35.67 |       14.27 |  0.00 |            0.00 |     3.27 |    993.71 |
| 5      |   0 |           0.00 |    0.00 |     168.58 |       21.07 |        8.43 |  0.00 |            0.00 |     0.78 |      0.00 |
| 5      |   5 |           0.00 |    0.00 |     191.22 |       23.90 |        9.56 |  0.00 |            0.00 |     0.99 |    994.17 |
| 5      |  10 |           0.00 |    0.00 |     208.08 |       26.01 |       10.40 |  0.00 |            0.00 |     1.38 |    994.17 |
| 5      |  20 |           0.00 |    0.00 |     240.78 |       30.10 |       12.04 |  0.00 |            0.00 |     2.21 |    994.17 |
| 5      |  30 |           0.00 |    0.00 |     284.32 |       35.54 |       14.22 |  0.00 |            0.00 |     3.07 |    994.17 |

### Draught 12–45 cm/s

| Wall m | T s | Left clear air | Contact | Person 2/5 | Person 1/20 | Person 1/50 | Exits | Worst outside m | Travel m | Recovered |
| ------ | --: | -------------: | ------: | ---------: | ----------: | ----------: | ----: | --------------: | -------: | --------: |
| all    |   0 |           3.43 |    2.24 |     149.33 |       18.67 |        7.47 |  0.39 |            1.43 |     2.78 |      0.00 |
| all    |   5 |           5.79 |    3.93 |     166.53 |       20.82 |        8.33 |  0.67 |            1.95 |     3.02 |    946.69 |
| all    |  10 |           6.40 |    4.38 |     186.06 |       23.26 |        9.30 |  0.72 |            1.95 |     3.02 |    946.69 |
| all    |  20 |           6.46 |    4.49 |     229.86 |       28.73 |       11.49 |  0.72 |            1.95 |     3.02 |    946.69 |
| all    |  30 |           6.79 |    4.82 |     277.38 |       34.67 |       13.87 |  0.78 |            1.95 |     3.40 |    946.69 |
| 1      |   0 |          10.17 |    6.67 |     134.32 |       16.79 |        6.72 |  1.17 |            1.43 |     2.41 |      0.00 |
| 1      |   5 |          16.88 |   11.46 |     155.28 |       19.41 |        7.76 |  1.92 |            1.95 |     3.00 |    951.50 |
| 1      |  10 |          18.71 |   12.79 |     175.87 |       21.98 |        8.79 |  2.08 |            1.95 |     3.00 |    951.50 |
| 1      |  20 |          18.88 |   13.12 |     220.20 |       27.53 |       11.01 |  2.08 |            1.95 |     3.00 |    951.50 |
| 1      |  30 |          19.04 |   13.46 |     274.17 |       34.27 |       13.71 |  2.08 |            1.95 |     3.17 |    951.50 |
| 2.5    |   0 |           0.12 |    0.04 |     150.08 |       18.76 |        7.50 |  0.00 |            0.00 |     2.63 |      0.00 |
| 2.5    |   5 |           0.50 |    0.33 |     161.43 |       20.18 |        8.07 |  0.08 |            0.17 |     2.86 |    938.33 |
| 2.5    |  10 |           0.50 |    0.33 |     182.02 |       22.75 |        9.10 |  0.08 |            0.17 |     2.86 |    938.33 |
| 2.5    |  20 |           0.50 |    0.33 |     234.27 |       29.28 |       11.71 |  0.08 |            0.17 |     2.86 |    938.33 |
| 2.5    |  30 |           1.33 |    1.00 |     278.60 |       34.83 |       13.93 |  0.25 |            0.17 |     3.40 |    938.33 |
| 5      |   0 |           0.00 |    0.00 |     163.58 |       20.45 |        8.18 |  0.00 |            0.00 |     2.78 |      0.00 |
| 5      |   5 |           0.00 |    0.00 |     182.87 |       22.86 |        9.14 |  0.00 |            0.00 |     3.02 |    950.25 |
| 5      |  10 |           0.00 |    0.00 |     200.28 |       25.04 |       10.01 |  0.00 |            0.00 |     3.02 |    950.25 |
| 5      |  20 |           0.00 |    0.00 |     235.12 |       29.39 |       11.76 |  0.00 |            0.00 |     3.02 |    950.25 |
| 5      |  30 |           0.00 |    0.00 |     279.38 |       34.92 |       13.97 |  0.00 |            0.00 |     3.17 |    950.25 |

### Assumed inputs

Cycle through a square room, a two-wall corner and a single ranch edge at
1, 2.5 or 5 m from the centre. Other sides of the latter two are effectively
open. Use random heading and uniform speed in each band. Cycle the earlier
working, weak and lost hold models at k = 1 and 3 per second and weight
the groups at 95/4/1 percent. Wind persists throughout descent. Height is
uniform 0.8–1.8 m, cancellation delay 0.35 s, descent delay 0.25 s and
descent rate 0.35 m/s. Reserve is 30–400 s away. No initial command, yaw,
vertical draught, radio loss or height feedback in this calculation.

At 20 Hz give the speed a common ±9% scale error, phase-shifted sinusoidal
bias up to 0.025 m/s per axis, uniform ±0.015 noise and 0.1 m/s rounding
including zero. Sum signed readings on each horizontal axis for two seconds.
An average outside ±0.09 m/s on one axis can trigger an earlier descent.
The expiry sphere includes the floor and closest edge. The model samples it
every 50 ms. The guard also refines the instant of failure. Real maps and
mission controls may exhaust clearance sooner.

Given a visitor, arrival is uniform from 30 s before to 60 s after loss,
independent of policy. The person sits for 120 s at the aircraft's horizontal
location on arrival (the starting point before loss). Count a 0.35 m person
plus the 0.207 m hull. Multiply conditional risk by each presence probability.
This deliberately tests a person directly beneath the flight. No real aircraft,
human detection or contact probabilities are validated here.

## Earlier comparison before the joined guard

**The fence trigger cuts the worst observed excursion from 14.00 to 1.29 m,
but increases landings on people for every stay duration tested.** Across the same
2,000 outages it prevented 14 exits and added 49, 39 and 10 person overlaps for
short, two-minute and permanent stays. It added 48, 45 and 6 pet overlaps. It
prevented no overlaps and made no difference to airborne wall contacts.

Keep the sustained drift exception separate for review. I recommend against
adding a blind LAND solely because the possible position crosses the fence.
The bound can expire over a stationary visitor even with working hold.
The exception in 494b258d9 also permits an unverified landing and cannot
guarantee containment. Neither policy resolves the case of a person who
stays under a working hover until reserve. **Keep the pad clear.**

## What was compared

These are paired, assumed stress cases, independent of the real tracker and the
[full harness gate](GATE.md). From DroneKit run

```bash
source ~/hw-tools/swift/env.sh
~/.cache/drone-scan/bin/compile timeout -k 5 285 python3 Experiments/losses.py
```

Every policy replays the same 2,000 loss events (seed 20261231). Use the same
arrival and location in all three occupancy scenarios. A sitting person or
sleeping pet stays fixed under the aircraft's position at budget expiry for
**2–30 s / 120 s / forever**, in that order in every person and pet cell.
Each column counts overlaps at touchdown across **all** losses in its group.
These are alternative stays, so do not add them together. A prior wall contact
ends a run without a touchdown. Count exits only on the ranch. Mean excursion
includes zeroes. Worst excursion is the largest observed hull overrun in metres.
Wait is the mean time from budget expiry to the LAND request, excluding descent.

- **Immediate** requests LAND at the first tick when the horizontal drift bound
  reaches the nearest wall or permission edge.
- **Reserve** waits for hard reserve.
- **Search** allows three more seconds of tilt and slow yaw, capped by reserve.
- **Drift** waits for one continuous second of reported motion and exhausted
  clearance, or reserve. This is the sustained drift experiment for 494b258d9.
- **Drift + fence** adds LAND at the first possible permission-edge crossing.
  Only the ranch has a separate confirmed edge in these draws. Indoors the
  clearance limit is a wall. If every wall also marks a permission edge, the
  proposed trigger gives the Immediate row instead.

## Paired counts by hold

Working hold has 668 draws, weak and lost have 666 each. The all rows are the
original stress mix. The split is deliberately close to even to expose failures.

| Policy        | Hold    | Air |      Person |         Pet | Exits | Mean m | Worst m | Wait s |
| ------------- | ------- | --: | ----------: | ----------: | ----: | -----: | ------: | -----: |
| Immediate     | working |   0 | 114/123/123 | 134/148/148 |     0 |  0.000 |    0.00 |   0.00 |
| Immediate     | weak    |  31 |    74/80/80 |    34/35/35 |    11 |  0.004 |    0.47 |   0.00 |
| Immediate     | lost    |  94 |    19/20/20 |       6/6/6 |    41 |  0.027 |    1.29 |   0.00 |
| Immediate     | all     | 125 | 207/223/223 | 174/189/189 |    52 |  0.010 |    1.29 |   0.00 |
| Reserve       | working |   0 |    0/28/123 |    0/31/148 |     0 |  0.000 |    0.00 | 216.61 |
| Reserve       | weak    | 425 |       0/0/0 |       0/0/0 |   100 |  2.629 |   77.79 | 211.95 |
| Reserve       | lost    | 442 |       0/0/0 |       0/0/0 |    99 |  4.542 |  112.97 | 203.90 |
| Reserve       | all     | 867 |    0/28/123 |    0/31/148 |   199 |  2.388 |  112.97 | 210.83 |
| Search        | working |   0 | 104/123/123 | 116/148/148 |     0 |  0.000 |    0.00 |   3.00 |
| Search        | weak    |  74 |    20/24/24 |       4/4/4 |    42 |  0.019 |    0.98 |   3.00 |
| Search        | lost    | 145 |       0/0/0 |       0/0/0 |    63 |  0.083 |    2.48 |   3.00 |
| Search        | all     | 219 | 124/147/147 | 120/152/152 |   105 |  0.034 |    2.48 |   3.00 |
| Drift         | working |   0 |    3/29/123 |    2/33/148 |     0 |  0.000 |    0.00 | 212.40 |
| Drift         | weak    |  52 |    59/66/66 |    24/25/25 |    20 |  0.073 |   14.00 |  10.77 |
| Drift         | lost    | 100 |    12/13/13 |       4/4/4 |    46 |  0.036 |    1.57 |   0.30 |
| Drift         | all     | 152 |  74/108/202 |   30/62/177 |    66 |  0.036 |   14.00 |  74.63 |
| Drift + fence | working |   0 |   41/58/123 |   44/72/148 |     0 |  0.000 |    0.00 | 140.30 |
| Drift + fence | weak    |  52 |    64/70/70 |    29/30/30 |    11 |  0.004 |    0.47 |   7.16 |
| Drift + fence | lost    | 100 |    18/19/19 |       5/5/5 |    41 |  0.027 |    1.29 |   0.15 |
| Drift + fence | all     | 152 | 123/147/212 |  78/107/183 |    52 |  0.010 |    1.29 |  49.29 |

## Expected events per 1,000 losses

For planning, assume **95% working, 4% weak, 1% lost** conditional on losing
camera position. Working hold is the normal case. These shares are assumptions
without field measurements. Also show a more reliable and a more stressed mix.
Each estimate is the sum of each group's event rate times its assumed share,
multiplied by 1,000. Mean distances and waits use the same shares. A maximum
cannot be averaged this way, so the worst observed excursion stays visible.
Values below 0.0005 m round to 0.000 m.

With 95/4/1 hold, the fence trigger raises two-minute person overlaps from
45.40 to 86.97 per 1,000 losses while exits fall from 1.89 to 1.28. With
working hold and permanent visitors, all five policies eventually overlap
the same 123 people and 148 pets. Waiting helps only if the visitor leaves,
the aircraft moves clear or some other intervention occurs.

| Policy        | Working / weak / lost % |    Air |               Person |                  Pet | Exits | Mean m | Worst m | Wait s |
| ------------- | ----------------------- | -----: | -------------------: | -------------------: | ----: | -----: | ------: | -----: |
| Immediate     | 95/4/1                  |   3.27 | 166.86/180.03/180.03 | 192.70/212.67/212.67 |  1.28 |  0.000 |    1.29 |   0.00 |
| Reserve       | 95/4/1                  |  32.16 |    0.00/39.82/174.93 |    0.00/44.09/210.48 |  7.49 |  0.151 |  112.97 | 216.30 |
| Search        | 95/4/1                  |   6.62 | 149.11/176.37/176.37 | 165.21/210.72/210.72 |  3.47 |  0.002 |    2.48 |   3.00 |
| Drift         | 95/4/1                  |   4.62 |    7.99/45.40/179.08 |    4.35/48.49/212.04 |  1.89 |  0.003 |   14.00 | 202.22 |
| Drift + fence | 95/4/1                  |   4.62 |   62.42/86.97/179.41 |  64.39/104.27/212.36 |  1.28 |  0.000 |    1.29 | 133.57 |
| Immediate     | 99/0.9/0.1              |   0.56 | 169.98/183.40/183.40 | 199.06/219.82/219.82 |  0.21 |  0.000 |    1.29 |   0.00 |
| Reserve       | 99/0.9/0.1              |   6.41 |    0.00/41.50/182.29 |    0.00/45.94/219.34 |  1.50 |  0.028 |  112.97 | 216.56 |
| Search        | 99/0.9/0.1              |   1.22 | 154.40/182.61/182.61 | 171.97/219.40/219.40 |  0.66 |  0.000 |    2.48 |   3.00 |
| Drift         | 99/0.9/0.1              |   0.85 |    5.26/43.89/183.20 |    3.29/49.25/219.69 |  0.34 |  0.001 |   14.00 | 210.38 |
| Drift + fence | 99/0.9/0.1              |   0.85 |   61.66/86.93/183.26 |  65.61/107.12/219.75 |  0.21 |  0.000 |    1.29 | 138.96 |
| Immediate     | 80/15/5                 |  14.04 | 154.62/166.82/166.82 | 168.59/185.58/185.58 |  5.56 |  0.002 |    1.29 |   0.00 |
| Reserve       | 80/15/5                 | 128.90 |    0.00/33.53/147.31 |    0.00/37.13/177.25 | 29.95 |  0.622 |  112.97 | 215.28 |
| Search        | 80/15/5                 |  27.55 | 129.06/152.71/152.71 | 139.82/178.15/178.15 | 14.19 |  0.007 |    2.48 |   3.00 |
| Drift         | 80/15/5                 |  19.22 |   17.78/50.57/163.15 |    8.10/45.45/183.18 |  7.96 |  0.013 |   14.00 | 171.55 |
| Drift + fence | 80/15/5                 |  19.22 |   64.87/86.65/164.50 |   59.60/93.36/184.38 |  5.56 |  0.002 |    1.29 | 113.32 |

## How the hull ended 14 m outside

Trial 1616 (zero-based) starts 1.030 m from the ranch edge at 1.188 m
height. The last fix is at t = 0. The aircraft knows the area, last pose,
uncertainties and rounded readings. It gets no further position, pad proof
or intervention. It cannot observe the following simulated truth directly.
A 0.11955 m/s draught with k = 3/s acts along (0.80148, −0.59802). Weak
hold cancels half the forcing after 0.35 s.

1. The observed X/Z speeds start at (0, 0) m/s. From 0.30 through 1.00 s
   they read (0.1, 0). At 1.05 s they become (0, 0) through reserve. Only
   0.75 s of samples are nonzero. The one-second drift test never fires.
   True speed tends to (0.04791, −0.03575) m/s. Both components fit the zero
   bin even though the horizontal speed is 0.05977 m/s.
2. The peak reading remains charged. The possible radius is 0.317 m plus
   0.73119 m/s times elapsed seconds. At 0.95 s it is 1.012 m. At 1.00 s
   it is 1.048 m, beyond the permission edge. The true hull is still 0.775 m
   inside. A person arrives there and stays 8.827 s in the short case.
3. Immediate and Drift + fence command LAND at 1.00 s. Search commands it
   at 4.00 s. Descent takes another 3.643 s. All three touch down inside
   the area, 0.219 or 0.398 m from the visitor, within the combined 0.557 m
   radius. **All three land on the person in this draw**, even for the
   shortest of the three tested occupancy scenarios.
4. Drift and Reserve remain aloft. The hull first crosses at 17.163 s.
   At 120 s it is 4.927 m outside. Reserve arrives at 305.703 s with
   13.823 m already outside. Touchdown at 309.347 s adds another 0.175 m,
   reaching 13.998 m. Both miss the visitor, even if the visitor stays.

This trace explains why a possible crossing is useful warning information
but cannot prove the pad is empty. It also shows why issuing LAND at the
crossing cannot guarantee containment during descent.

## Simulation assumptions and limits

- Cycle room, corner and ranch edge, working/weak/lost hold, and k of 1 or 3 per
  second. Start stationary in a constant draught of 0.1–0.45 m/s at a random
  heading. Integrate v′ = k(U − v), subtracting 100%, 50% or 0% of kU after
  0.35 s. Keep the same drift during 0.25 s actuation and 0.35 m/s descent
  from 0.8–1.8 m. Reserve arrives 30–400 s after loss.
- Model the horizontal slice of the clearance budget at 20 Hz, with 0.207 m
  hull, 0.08 m margin, 0.03 m initial error, rounded speeds and a 0.45 m/s
  future gust. Use the nearest wall or edge. Apply an extra three seconds
  after expiry in the middle case for a small tilt and 0.2 rad/s turn.
  All outages persist. Give no credit for finding features, human response
  or intervention by aircraft sensors. The search assumes centred yaw.
- In two draws in five, a pet (0.20 m radius) or person (0.35 m) arrives at
  expiry. No later arrivals. The short-stay case favours waiting.
  Overlap at touchdown misses side impacts with people and the effect of height.
- The Drift policy requires a reported horizontal speed of at least 0.09 m/s
  for one continuous second before acting at or after expiry. The simple
  simulator supplies perfect timing and a constant wind direction. It checks
  both rounded speed axes every 50 ms through trigger or reserve. The guard
  also checks direction, sample gaps and whether it has refused movement.
  Real telemetry, vertical clearance, other drift laws and partial recovery
  could all change the ranking.

## End-of-flight decisions

All times are guard clock assumptions. A tick can overshoot by one sampling interval.
Hard reserve is the larger of 15 s and 20% of profile endurance. Time to reserve can
only decrease. It preempts every hold, including Stop, reentry and lost position.
Ordinary LAND needs a tracked camera and pad evidence as defined in
[CONTRACT](../../../../../docs/drone/BENCH.md#contract). Missing proof means neutral
sticks and help on a latched landing. A person's **Land here** is a single press.
No rule here overrides a protective confirmation on the basis of bottom sensing.

| Path                                             | Action and upper bound                                                                                                                      | Evidence or authority                                                                                                           |
| ------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| Explorer LAND or done                            | Revocable until proved. One 3 s lateral look, one 1 s steep look, no restart from flicker.                                                  | Full proof and room to brake, inside confirmed area                                                                             |
| No route                                         | Stop translation. Search in place at up to 0.04 rad/s until a route or return threshold.                                                    | Both yaw histories, stationary sweep, two speed sources                                                                         |
| Battery threshold                                | Recheck the proved return every tick. Fall back to asking by hard reserve.                                                                  | Whole route plus inspection and descent priced before reserve                                                                   |
| Outside                                          | Brake and prove reentry before route refusal or explorer LAND. If trapped ask by reserve.                                                   | Independent fresh reports, checked inward path. Only recovery may request a proved landing when trapped.                        |
| Stop                                             | Latch immediately and stay neutral. Ask by reserve.                                                                                         | Ordinary pad evidence or independent emergency                                                                                  |
| Person Land, seeking                             | Only a proved diversion while affordable. Otherwise ask by reserve.                                                                         | Current shaft at diversion target, ordinary pad proof for LAND                                                                  |
| Locked, timeout, bad wish                        | Neutral. Lock immediately, takeoff timeout at 8 s, bad planner input after 2 s. Ask by reserve.                                             | Ordinary pad evidence                                                                                                           |
| Camera lost, readings live                       | Level, neutral except height hold, ask on expiry. LAND 5 s after expiry, or sooner on net motion over 2 s. Resume after 0.5 s stable fixes. | Last proved clearance, confirmed area, rounded speed, new draught and pose error. Unproved ground allowed. Flag driftEmergency. |
| Failed neutral hold, camera good                 | After 8 s of net movement above the rounding on both channels, ordinary LAND, including unproved.                                           | Movement refused, reports ≤0.2 s apart, projected descent no longer fits. Flag driftEmergency.                                  |
| Dead readings or lost radio                      | LAND after 2 s of invalid readings. Motion freshness remains 0.5 s.                                                                         | Independent emergency, even unproved                                                                                            |
| App silent                                       | Neutral after 0.25 s, LAND at 3 s even after Stop. Nobody can press any more.                                                               | Independent emergency, even unproved                                                                                            |
| Aircraft demand, unattended flight, hard reserve | LAND immediately, retry at most once per second without progress.                                                                           | Independent emergency, even unproved                                                                                            |
| Land here                                        | Act on the press, including protected confirmation or override after acknowledgement.                                                       | Person accepts site                                                                                                             |
| Protected confirmation                           | Require fresh request ≤0.5 s and prior acknowledgement.                                                                                     | Current proof, bounded 4 s low confirmation or person                                                                           |
| Stalled descent                                  | After acknowledgement and 3 s continuous stall, override only with current proof.                                                           | Eligible profile, stationary, no pending confirmation                                                                           |
| Ground                                           | Finish after ≥3 independent reports over ≥0.5 s and plausible descent.                                                                      | Grounded, motors off, low height and speed                                                                                      |

The loss deadline and the net-motion rule are **unverified LAND authorities**.
Neither promises that the aircraft stays inside the area when station keeping
has failed. Braking after our own last command is not counted as net motion:
the two-second window starts when that stop is over, while the deadline runs.
A height veto alone does not count as lost position. It blocks movement, and
the kept hold pays the whole height disagreement on every side.
