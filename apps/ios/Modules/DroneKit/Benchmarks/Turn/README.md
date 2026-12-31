# Can a turn replace an unproved hold?

**No.** In the public guard test at 281 s, the centre is 1.28 m above launch.
With 150 ms age, position sigma 0.0606 m, speed sigma 0.14 m/s and wind allowance
0.45 m/s, the guard needs half-extents 1.0253 m horizontally and 0.8873 m vertically.
The map proves only 0.85 m and 0.72 m. These inputs reproduce the reported deficit
without the cloud flight log. Neutral is the fallback when no move is proved.
The guard has no spare distance to assign to yaw.

## Worst direction

- The 167 × 171 × 54 mm body sweeps a 119.51 mm horizontal radius about its centre.
  The joined profile uses 197.99 mm before tilt and uncertainty for both motions.
- A pivot offset by e adds up to 2e sin(|angle|/2) through a half-turn, or 2e
  for a full sweep. The simulated pivot is centred. The 0–90 mm offsets below
  are stress inputs, unrelated to the optical centre. Hardware offset is unknown.
- In [the simulator](../../Sources/Simulated/SimulatedDrone.swift), wash adds
  zero yaw-dependent velocity by construction. Physical wash is unmeasured.
  The horizontal stick filter retains a body-frame command for a 75 ms time
  constant. Yaw rotates that residual even with exactly neutral translation.
- The tracker can change its position estimate and its uncertainty under pure
  rotation. This affects which air the guard can certify. It is distinct from
  physical centre drift. See the measured differences below.

[Paired reach test](../../Tests/DroneKitTests/HoverTurnTests.swift), seed 281,
10,000 random wall normals, 0–1 mm spare gap beyond the larger hover reach.
The test compares maximum support towards each wall over 65 × 10 ms. It isolates
the simulator's lag and velocity filters with matching k = 1 and 3 multiples of
the (0.34, 0, −0.12) m/s gust, ±0.04 rad/s yaw and up to 0.03 m/s residual input.
The k = 3 gust exceeds the profile's 0.45 m/s allowance. This is a forced-command
comparison, without feedback, proximity forces, noise or a simulated contact response.

| Compared with its matched hover      | Farther / 10,000 | Largest addition |
| ------------------------------------ | ---------------: | ---------------: |
| Centred, zero residual               |                0 |                0 |
| Centred, residual command            |            2,765 |         1.154 µm |
| Worst pivot direction, zero residual |            5,010 |         1.714 mm |

The offset case crossed 2,200 boundaries. Even an arbitrarily small positive
addition breaks the universal claim. A turn can change the next observation
only after it has begun. Cutting yaw on that observation cannot undo the first motion.

## Rate, smear and lock

[TurnRates.swift](TurnRates.swift) runs the joined tracker and simulated camera on a
prescribed path in home 2, seed 2. Each trial starts with a spin and pad views,
climbs to 1.28 m, settles for a second and checks lock before yaw. The scored
10 s have 100 pictures at 480 × 270, with a fixed centre and level gimbal.
The dim trial switches light at yaw onset. No codec or radio is involved.
Each entry gives indoor (1/120 s) then dim (1/30 s). Error is peak 3D centre
error on locked pictures. Bound is the peak reported position bound at 150 ms.

| rad/s | Peak smear, px | Locks / 100 | Peak error, mm |       Bound, mm |
| ----: | -------------: | ----------: | -------------: | --------------: |
|     0 |          0 / 0 |    100 / 98 |    2.27 / 6.48 | 103.32 / 110.18 |
| 0.040 |    0.17 / 0.66 |    100 / 98 |   6.46 / 10.38 | 116.74 / 129.27 |
| 0.054 |    0.22 / 0.90 |    100 / 98 |   7.80 / 11.04 | 120.09 / 132.05 |
| 0.100 |    0.42 / 1.67 |    100 / 98 |   7.12 / 14.61 | 121.41 / 142.84 |
| 0.200 |    0.84 / 3.37 |    100 / 98 |   7.92 / 15.37 | 122.16 / 145.39 |
| 0.217 |    0.92 / 3.67 |    100 / 98 |   9.05 / 14.36 | 122.26 / 140.72 |
| 0.400 |    1.72 / 6.88 |    100 / 98 |  15.99 / 23.78 | 124.68 / 162.08 |

The tracker [samples patches](../../../DroneTrack/Sources/CTracking/Patch.hpp)
every two pixels. A one-pixel blur budget is a design choice. The worst angular
gain of the centred pinhole is f(1 + r²) = 551.22 px/rad at f = 264 px and
r² = (240² + 135²)/f². One pixel divided by gain and exposure gives **0.218 rad/s
indoors or 0.0544 rad/s dim**. These rates also fit the guide's 4% image-width
flow budget at 10 Hz (19.2 px). No second safety factor enters that calculation.
The guard does not receive shutter duration. Neither these optics limits nor
0.04 rad/s are measured lock thresholds. At 0.04 the peak reported bound grew
by 13.42 mm indoors and 19.10 mm dim relative to hover. Differences of maxima
are evidence against equal uncertainty, never a worst-case allowance.

The existing proved fallback retains its 0.04 rad/s command cap. Its revolution
budget counts absolute commanded and observed angles separately, including
reversals. It reserves 0.04725 rad at the 0.05 rad/s observed-rate cutoff for
sample age, command expiry and both yaw filters. Only a commanded move with
disjoint position bounds or proof of the original missing air can renew it.
**Merge check** — zero translation during yaw must never count towards neutral
hover evidence. Check the turn axis too, and account for measured rotation.

From the DroneKit directory, run each test separately through the shared queue.

```sh
HEAVY_CPUS=4 ~/.cache/drone-scan/bin/compile swift test -j 4 --filter hoverTurn
HEAVY_CPUS=4 ~/.cache/drone-scan/bin/compile bash Benchmarks/Turn/run
```
