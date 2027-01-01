# Opening phone scan · first review

## The simulated starts were too kind

At `10bcb90d0`, [both loops](../../tools/drone/e2e/Sources/Sortie/World.swift) give the explorer
[12 mm plus 1 mm/s](../../apps/ios/Modules/DroneKit/Sources/Simulated/Spin.swift) for sweep and low
views, 60 mm for ranch walking views. [SpinCapture](../../apps/ios/App/Drone/Spin.swift) left
`positionBound` nil. [Survey.observe](../../apps/ios/Modules/DroneExplore/Sources/DroneExplore/Volume.swift)
skipped every ray. Mesh samples close cells but prove neither air nor pad support.

[Swift replay](../../tools/drone/phone-scan/LaunchMap.swift), seeds 1–18, home layout seed modulo 8.
Each pair counts **clear shafts / free cells** across 18 maps. Use the factory audit’s 1.32 m
vertical sweep with 8 cm margin. Count 16 cm cells marked free in its bounding box, excluding
any permission granted solely by the pad exception.

| Site    | Simulator | Only bound removed | Checked | Views registered |
| ------- | --------- | ------------------ | ------- | ---------------- |
| Homes   | 18 / 2592 | 0 / 0              | 0 / 0   | 8                |
| Factory | 18 / 3240 | 0 / 0              | 0 / 0   | 1                |
| Ranch   | 18 / 2592 | 0 / 0              | 0 / 0   | 0                |

Removing the 2,988 bounds cost **54/54 shafts**. Checked keeps the simulated mesh, outline and
pad. It runs fixed views through SpinCapture at 96 × 54, treats positive returns as confident,
drops synthetic clear ranges and walking views, and adds a downward placement picture at 2.05 m.
At most one view per scan registered. A separate textured floor pair with a 50 cm step and
1 cm injected slip gave a 1.25 m bound and **0 → 10** free cells.

The earlier factory audit used the same spin code. It recorded 36 clear shafts but only
16 simulated lifts (1 factory, 15 ranch). Twelve factory scans had 12–19 landmarks at best.
The tracker still needs 24 in five regions in each of three agreeing views.

## How a LiDAR view earns a bound

[SpinRegistration](../../apps/ios/App/Drone/SpinRegistration.swift) matches directly to the
placement picture without using pose to choose patches. Require 24 distinctive mutual matches
in five of twelve regions per image. Compare their measured 3D points. Reject any separation
above both uncertainty radii combined. Each radius includes two depth sigmas and a pixel
diagonal at the far end. The phone’s 2% sigma remains an assumption.

For each pair, separation **plus** both radii bounds rigid correction at that point.
Let B be the RMS of those bounds, L² a lower bound on mean squared distance to any rotation
axis through the centroid, R the largest centroid distance to camera or endpoint. Translation
at the centroid and rotation about it add in mean square. Cauchy–Schwarz gives **B √(1 + R²/L²)**
for the view. Insufficient, inconsistent or out-of-range evidence leaves the bound nil.

This assumes calibrated, correctly matched, rigid surfaces. Shared bias, tap error, mesh drift
and lateral clearance remain unproved. Moving matches can veto a frame. Unmatched motion,
glass transmitting a background and mirrors showing a virtual surface can escape detection.

## Proposed picture-only scan and optional LiDAR

1. Keep gravity-aligned world tracking, time, pose, intrinsics and sharp luma through placement.
   Make depth, confidence and mesh optional. Restart on tracking reset. Step sideways about
   0.5 m, pause midway and return, keeping the subject in view. Keep multiple frames per
   heading. Look down, across the shaft and up. Finish low at pad heading. A turn gives no range.
2. ARKit metres are provisional. Reprojection cannot detect uniform scale error. Film a ruler
   beside the pad on both passes. Compare reconstructed and known length intervals, including
   measurement error. Carry worst-case scale through baselines and ranges. Fit poses and points
   jointly, then check held-out tracks against placement. Unbounded scale or pose means no clearance.
3. Reuse `165ab6ec4` stereo with near and far baselines, two agreeing pairs, reverse checks and
   edge warnings. Propagate disparity and pose errors, retaining shared bias. Fit floor and wall
   patches only on measured points. Require repeated floor support under the tap and footprint.
   Planes never clear air. Ask for removable texture on a blank wall and another sideways pass.
4. Both phones emit `SpinScan.Keyframe` with `DepthView` into one explorer. LiDAR adds returns.
   Disagreement blocks the nearer possible obstacle and stops clearing behind it. Extend live-only
   warnings to spin. Keep marks outside voting. Preserve erosion, independent clear-range witnesses,
   pad and sweep checks. Unknown stays closed.

Reproduce this table on Linux with Swift 6.2.

```sh
HEAVY_CPUS=4 ~/.cache/drone-scan/bin/compile timeout 800 bash tools/drone/phone-scan/run.sh
```
