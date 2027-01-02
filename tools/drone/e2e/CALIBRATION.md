# Position limits and residual lens error

Home trace, seed 2, tracker ea9853aa5, simulator f302b3e0a. The simulated
sensor, scan, flight path, helper readings, 893 deliveries from 900 pictures
and nominal calibration supplied to the tracker were fixed. This is the
offline test from [POSITION.md](POSITION.md). No guard or control loop ran.
Use `lens_audit.py OUT TRACE_ROOT --build` through the compile queue with
`TRACE_ROOT/metre/home/trace.jsonl` SHA-256
`464949b5667be9c0f18c6b995d617867f88112fbd3a64fa1ed81026bb0e1c0cc`.

Pixel error here means the maximum inverse projection displacement,
measured in nominal live pixels at 480 × 270, focal length 264 px.
The furthest pixel centre is R = hypot(239.5, 134.5) from the centre.
For error e we increased both focal lengths by the factor R/(R−e),
shifted the centre right by e, or applied radial pull 1/(1+k·r²)
with normalized radius r and k chosen for e at R. The mix aligns the
three contributions at the bottom right so that their displacements add.
It budgets e/3 to the diagonal centre shift and e/3 to radial pull,
then adjusts the zoom to hit e exactly. This is worst alignment for that
split. Other splits, signs and scenes remain untested.

## Bench boundary

Each entry gives locks out of 893 and overruns among those locks.
A lock overruns if 3D body error exceeds the position bound at age zero.
The bench requires strictly less than one pixel. The boundary is included.

**Simulated DroneTracker · position easier than real**

| Edge px | Focal | Centre | Radial | Aligned mix |
|---|---|---|---|---|
| 0 | 851 / 0 | 851 / 0 | 851 / 0 | 851 / 0 |
| 0.25 | 850 / 0 | 853 / 0 | 850 / 0 | 851 / 0 |
| 0.5 | 852 / 0 | 851 / 0 | 852 / 0 | 852 / 0 |
| 0.75 | 852 / 0 | 852 / 0 | 851 / 0 | 852 / 0 |
| 0.99 | 853 / 0 | 851 / 0 | 850 / 0 | 851 / 0 |
| 1 | 851 / 0 | 852 / 0 | 850 / 0 | 852 / 0 |
| 2 | 851 / 0 | 849 / 0 | 851 / 0 | 851 / 0 |
| 3 | — | — | — | 852 / 0 |
| 4 | 827 / 0 | 833 / 0 | 850 / 0 | 850 / 0 |
| 6 | 834 / 0 | 833 / 0 | — | — |
| 6.5 | 833 / 0 | — | — | — |
| 6.75 | 809 / 1 | — | — | — |
| 7 | 826 / 1 | 833 / 0 | — | — |
| 7.25 | — | 829 / 0 | — | — |
| 7.5 | — | 826 / 1 | — | — |
| 8 | 828 / 82 | 824 / 6 | 832 / 0 | 824 / 0 |
| 10 | — | — | — | 826 / 0 |
| 10.5 | — | — | — | 825 / 0 |
| 10.75 | — | — | — | 827 / 0 |
| 11 | — | — | — | 826 / 1 |
| 12 | — | — | 820 / 0 | 817 / 1 |
| 12.5 | — | — | 819 / 0 | — |
| 12.75 | — | — | 819 / 0 | — |
| 13 | — | — | 820 / 1 | — |
| 14 | — | — | 817 / 3 | — |
| 16 | — | — | 749 / 10 | 818 / 117 |

## First observed overruns

The search doubles above 4 px until an overrun and bisects the
first observed transition to a bracket of at most 0.25 px.
These are the smallest **tested** failing errors. Changes in feature
selection and lock loss can make the response nonmonotonic.
The clean endpoint cannot certify the intervening errors.

**Simulated DroneTracker · position easier than real**

| Kind | Last clean px | First failing px | Over / locks | First index (0-based) | Worst error / bound, cm |
|---|---|---|---|---|---|
| focal | 6.5 | 6.75 | 1 / 809 | 42 | 9.07 / 8.86 |
| centre | 7.25 | 7.5 | 1 / 826 | 24 | 9.87 / 9.37 |
| distortion | 12.75 | 13 | 1 / 820 | 158 | 13.05 / 12.94 |
| mix | 10.75 | 11 | 1 / 826 | 24 | 8.86 / 8.84 |

The 16 settings strictly below 1 px produced **zero overruns in 13,623
locks**. Including the four settings at 1 px gives **zero in 17,028**.
These replays share one path, so they give no independent estimate of
risk on a physical aircraft.
