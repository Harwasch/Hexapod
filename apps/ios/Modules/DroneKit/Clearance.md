# Simulated deliberate doorway passage before the force model

These are historical residual-speed checks. The [current draught proof](Draught.md)
adds a brake-authority requirement and shortens the Neo sender deadline.

At 0.10 m/s, a 146 cm door misses by 13 cm with the current 24 cm/s velocity
allowance and median doorway inputs. A validated 10 cm/s allowance would fit by
2 cm overall at median age, then miss by 1 cm at P95 age. At 0.15 m/s only
the 3 cm/s floor fits at median doorway inputs. At higher speeds none fits.
An 80 cm door fails every case.

## Minimum clear width

All rows use 0.9 m/s² braking. The last four columns give **whole door width
in centimetres** at each three-sigma speed error in cm/s. Contact fails.
Capture, spread, room air and wash are **per side** in cm. Stop is longitudinal
distance in cm. The jambs decide every row. Room air is the largest term in
every case, even at 24 cm/s velocity error.

| Trace | Age ms | Capture |  m/s |  Stop | Spread | Room air | Wash |  24 |  10 |   5 |   3 |
| ----- | -----: | ------: | ---: | ----: | -----: | -------: | ---: | --: | --: | --: | --: |
| Door  |     74 |   16.04 | 0.10 |  4.80 |   0.92 |    24.08 | 6.42 | 159 | 144 | 139 | 137 |
| Door  |     74 |   16.04 | 0.15 |  7.61 |   1.46 |    26.58 | 7.09 | 169 | 153 | 147 | 145 |
| Door  |     74 |   16.04 | 0.20 | 10.70 |   2.05 |    29.08 | 7.75 | 180 | 162 | 155 | 153 |
| Door  |     74 |   16.04 | 0.30 | 17.72 |   3.39 |    34.08 | 9.09 | 200 | 179 | 172 | 169 |
| Door  |     91 |   16.04 | 0.10 |  4.97 |   0.96 |    24.84 | 6.63 | 162 | 147 | 141 | 139 |
| Door  |     91 |   16.04 | 0.15 |  7.86 |   1.52 |    27.34 | 7.29 | 172 | 155 | 149 | 147 |
| Door  |     91 |   16.04 | 0.20 | 11.04 |   2.13 |    29.84 | 7.96 | 183 | 164 | 157 | 155 |
| Door  |     91 |   16.04 | 0.30 | 18.23 |   3.52 |    34.84 | 9.29 | 203 | 182 | 174 | 171 |
| Door  |     91 |   20.79 | 0.10 |  4.97 |   0.96 |    24.84 | 6.63 | 172 | 156 | 151 | 149 |
| Door  |     91 |   20.79 | 0.15 |  7.86 |   1.52 |    27.34 | 7.29 | 182 | 165 | 159 | 156 |
| Door  |     91 |   20.79 | 0.20 | 11.04 |   2.13 |    29.84 | 7.96 | 192 | 174 | 167 | 164 |
| Door  |     91 |   20.79 | 0.30 | 18.23 |   3.52 |    34.84 | 9.29 | 213 | 191 | 183 | 180 |
| Home  |     73 |    7.49 | 0.10 |  4.79 |   0.91 |    24.04 | 6.41 | 142 | 127 | 122 | 120 |
| Home  |     73 |    7.49 | 0.15 |  7.59 |   1.45 |    26.54 | 7.08 | 152 | 136 | 130 | 127 |
| Home  |     73 |    7.49 | 0.20 | 10.68 |   2.04 |    29.04 | 7.74 | 162 | 144 | 138 | 135 |
| Home  |     73 |    7.49 | 0.30 | 17.69 |   3.38 |    34.03 | 9.08 | 183 | 162 | 154 | 151 |
| Home  |     90 |    7.49 | 0.10 |  4.96 |   0.96 |    24.80 | 6.61 | 145 | 130 | 124 | 122 |
| Home  |     90 |    7.49 | 0.15 |  7.85 |   1.51 |    27.30 | 7.28 | 155 | 138 | 132 | 130 |
| Home  |     90 |    7.49 | 0.20 | 11.02 |   2.12 |    29.80 | 7.95 | 165 | 147 | 140 | 138 |
| Home  |     90 |    7.49 | 0.30 | 18.20 |   3.51 |    34.80 | 9.28 | 186 | 164 | 157 | 154 |
| Home  |     90 |    9.27 | 0.10 |  4.96 |   0.96 |    24.80 | 6.61 | 149 | 133 | 128 | 125 |
| Home  |     90 |    9.27 | 0.15 |  7.85 |   1.51 |    27.30 | 7.28 | 159 | 142 | 136 | 133 |
| Home  |     90 |    9.27 | 0.20 | 11.02 |   2.12 |    29.80 | 7.95 | 169 | 150 | 144 | 141 |
| Home  |     90 |    9.27 | 0.30 | 18.20 |   3.51 |    34.80 | 9.28 | 190 | 168 | 160 | 157 |

Inputs come from F’s original metre audit, “Observed versus allowed”, using
the real DroneTracker on simulated images. Door uses the prescribed doorway
path. Home uses the original flight for comparison. For each trace the first
two groups isolate median and P95 receipt age at the median capture allowance.
The third combines marginal P95s as a stress case. It is not a joint percentile.
Use the measured tracker allowance, never the smaller ground-truth miss.
The 24 cm/s scenario rounds the original tracker allowance for comparison.
The other columns need independently validated tracker evidence. Nothing here
credits a future tracker or establishes closed-loop passage.

Assume a level, square, centred crossing, no retained turn, no cross drift,
a 224 cm lintel, ample confirmed mission and no controller disagreement. The
guard retains the full interrupted stop. The stressed brake also applies to
the original recorded queries, whose median first-box width is 229 cm.
The earlier 205 cm figure used 1.2 m/s². Neither establishes a minimum passage width.

For age a, speed v and speed uncertainty u in SI units, use

```text
T = a + 0.10 + 0.25 + v / 0.9
stop = v × (a + 0.35) + v² / 1.8
spread = stop × sin(0.15 + 0.1 × (a + 0.35))
half = swept body + 0.08 + max(capture, 0.03) + spread + (0.45 + 0.12 + u) × T
width in cm = floor(200 × half) + 1
```

The body contributes approximately 11.16 cm per side, including the
installation tolerance, heading interval and tilt allowance. The guard uses
full precision. `PassageTests.swift` checks the first passing centimetre and
the adjacent failure against FlightGuardCore with the measured speeds already
at the requested rate. A reduced stick command fails the passing check.

## Overlap audit

- **Capture and buffer.** The 3 cm floor replaces a smaller capture allowance.
  It is absent as a separate addition when the tracker reports more. The
  8 cm stand-off remains once after the entire uncertain body clears the
  obstacle. A pose displaced toward a jamb consumes capture error even when
  actual and reported velocities agree. No part of the buffer was assigned
  to camera error.
- **Air and wash.** The guard tests the measured velocity and command paths
  separately. It adds one full room-air and one wash term to each path.
  A hover measurement can contain wash and controller response, but it never
  replaces the full emergency proof. The simulator's obstacle response inspired
  the wash assumption. It supplies no evidence for cancelling external wind
  against it. A jet and a nearby surface can both push toward the opposite
  jamb. The joint worst case is unmeasured.
- **Timing.** Capture concerns the fix at receipt. Age ends at the decision.
  `StickInput` can emit motion at 249 ms and becomes neutral at 250 ms.
  An in-flight command can still arrive after sender expiry. The 100 ms
  allowance must cover remaining scheduling and delivery through physical
  neutral. The axial and radial effects occur simultaneously on different
  axes. The repeated radial age was removed previously. These tests found
  no further duplicate arithmetic. Physical overlap remains a bench question.

## Can a fresh draft use less space?

[DJI lists 160 g](https://www.dji.com/uk/neo-2/specs?set_region=GB) with the
digital transceiver. The 0.45 m/s allowance bounds vehicle residual speed,
not the incident air velocity. [NASA’s drag equation](https://www1.grc.nasa.gov/beginners-guide-to-aeronautics/drag-equation/)
needs relative flow, density, area and drag coefficient. A conservative
acceleration bound also needs rotor and controller forces, and minimum mass.

If the true initial lateral residual is zero and net lateral acceleration
never exceeds A, integrate min(A × t, 0.45). With H = 0.35 s and
r = min(H, 0.45 / A), the bound is A × r² / 2 + 0.45 × (H − r).
For example, an assumed 0.32 N net force limit at exactly 0.160 kg gives
A = 2 m/s² and 10.69 cm during reaction. Neither that force ceiling nor
zero initial residual is established. Even from zero, the bound approaches
15.75 cm as A increases. A pre-existing 0.45 m/s residual can consume the
entire 15.75 cm. Keep the full allowance through reaction and braking.
The airflow and link-loss trials in BENCH.md must establish any future credit.
