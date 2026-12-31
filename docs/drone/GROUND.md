# Simulated landing picture

## What reaches the guard

Create one `LandingCheck` per spin and sortie. During a vertical takeoff,
`learn` accepts only an independently ranged, locked view near launch with
the same picture, pose and depth time. A level climb provides no such view.
No approach frame becomes the baseline. `assess` uses one newly decoded
frame, a camera fix at that frame, telemetry age, the aircraft profile and
the explorer map. Send only `assessment.view` to that tick's guard and replay.
An omitted frame supplies nil. See [CONTRACT](BENCH.md#contract).

On approach the target is the launch square in spin X/Z. For a short, nearly
vertical look the target is the current body column. Both require a locked
camera estimate with the exact picture stamp. The matcher consumes neither
a pitch command nor a simulator pose. It adds the historic registration
bound to the aged three-sigma pose radius and refuses above 12 cm or a
24-pixel search radius in the reference. It projects the uncertainty prism
and checks the whole enclosing native rectangle, including the last partial
block. One plane homography, one subpixel translation and 144 distributed
anchors are used for the whole image. An ambiguous second registration,
unobserved depth or local lack of texture vetoes the comparison.

The pinned bench combines the tracker and its additive registered
`LandingView` initializer with the specified guard revision. The byte-exact
initializer is unchanged. `FlightGuard.step` still requires that the current
view covers the aircraft, plus its own checks of the shaft, motion and lock.
A full image of a pad ahead of the aircraft therefore cannot authorize a
later blind descent. There is no change to real flight authorization.

### Shape

The phone model in `Simulated/Spin.swift` multiplies optical range by
`1 + 0.012 * noise`, with noise between −1 and 1. Only this source supplies
the explicit hard bound. For each downward ray the interval extends by
`abs(ray.y) * 0.012 / (1 - 0.012)` plus its full position bound. Every 16 cm
cell needs direct support at two distinct exposure times. Only endpoints
whose horizontal uncertainty stays in the cell count. Intersect ranges under
the level-cell assumption, rejecting conflicts and a raw span over 10 cm.
Test adjacent cell slopes and full relief with the worst interval error.
Missing support stays missing. The simulation assumes a locally level surface
inside each cell. It cannot detect relief that lies between rays. A caller
without a hard range bound uses three-sigma depth and the capture bound on
each reference ray. A blocked shaft vetoes both paths. An unknown shaft
requires a complete independent free-space sweep to the support error band.

## Field of view

`Observations.swift` decodes pitch in tenths of a degree and ages it out after
0.5 s. This does not establish calibrated extrinsics. The real profile has
uncalibrated intrinsics and a −30° lower stop. Even its placeholder lens misses
the plumb point at all four heights. There is no hardware proof.

The simulated camera is centred with normalized focal lengths 0.55 and
0.977778. Each entry below gives the nearest visible forward distance in
metres. A negative value reaches behind the plumb point. These are ideal
level views before pixel borders, yaw and error expansion.

| Camera height | −45° | −50° | −55° | −84.8° |
| ---: | ---: | ---: | ---: | ---: |
| 2.0 m | 0.647 | 0.458 | 0.279 | −0.803 |
| 1.0 m | 0.323 | 0.229 | 0.139 | −0.402 |
| 0.5 m | 0.162 | 0.115 | 0.070 | −0.201 |
| 0.3 m | 0.097 | 0.069 | 0.042 | −0.120 |

At −50° and 1.2 m, a 1.30 m square aligned with the aircraft fits when
its centre is 0.925–2.189 m ahead before margins. The centre directly below
is never visible on a −45° to −55° approach. Use the actual clipped polygon
in `assessment.coverage`. Only a full comparison has a clear time. The
polygon's timestamp records geometric visibility alone.

### Blind descent

The supplied ideal minimum heights imply these **unobserved** intervals at
the pinned simulator's nominal 0.42 m/s down to body-centre height 0.06 m.

| Position case | Last possible height | Time to contact |
| --- | ---: | ---: |
| Ideal | 1.03 m | 2.31 s |
| Good | 1.15 m | 2.60 s |
| Typical | 1.25 m | 2.83 s |
| Poor | 1.52 m | 3.48 s |

These are examples, not fixed gates. `LandingVisibility.minimumHeight` uses
the current rotation, lens border, offset and expanded square. For example,
at 0.10 s age, 0.01 m position sigma, 0.05 m/s speed sigma and 0.45 m/s
wind, the pinned guard radius is already 0.647 m before map errors. At
−84.8° this needs at least 1.61 m even before extra margins. Yaw can
increase it. The gap from the last comparable frame through projected
touchdown is `now - view.time + (height - 0.06) / descentSpeed` at constant
positive speed. No earlier view means unknown. A stall or slower descent
lengthens the gap. Never use this estimate to refresh evidence or to force
a landing.
