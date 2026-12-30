# Scan preview verification

From the repository root, using the installed Swift environment without downloads:

```bash
. ~/hw-tools/swift/env.sh
mkdir -p .tmp-codex
export TMPDIR="$PWD/.tmp-codex"
HEAVY_CPUS=2 heavy swift test --package-path apps/ios/Modules/LiveSplat --jobs 2 --disable-sandbox
HEAVY_CPUS=2 heavy swift test --package-path apps/ios/App --jobs 2 --disable-sandbox
```

For focused iteration, add `--filter 'CoverageColourTests|ScanGuidanceTests|ScanCoverage'` to the
LiveSplat command. Keep only these packages' two `.build` directories. Remove
`.tmp-codex` after testing; do not commit it. On restricted runners, SwiftPM's
`--cache-path`, `--config-path`, `--security-path` and compiler module caches can
also point inside that temporary directory.

## Linux evidence

- The coverage tests check neutral grey, exact camera colour, the eased transition,
  world coordinates across negative boundaries, duplicate frames, interruptions,
  depth edges, table growth and preservation of earlier clears. They check the
  Swift-to-Metal uniform layout and compare the shader source with the portable rule.
- `ScanGuidanceTests` checks all three motion levels. Only severe blur gets a hint.
- AppSupport runs synthetic wall sweeps with real admission timing at 30 and 60 fps.
  It checks ordinary walking, fast movement, occlusion, low-confidence samples
  and two short visits separated by tracking loss.
- Preference and App wiring tests: independent Preview/colour choices, default on,
  persisted off, stale keys ignored, shared active renderer and scan continuity.
- Existing tests: voxel hashing/fusion/eviction, radii, coverage/replay, Gaussian
  normals/covariance/projection/sort, lifecycle, reversible quality and PLY validation.
  Five-minute synthetic references assert flat allocated arrays and report mean CPU
  time for 128 samples/keyframe. Only physical iOS devices enforce the 8 ms budget.
  They do not measure full GPU work or RSS.
- App's existing capture admission test runs five minutes of synthetic 60 Hz input
  with exactly 4,500 admissions. Linux and Simulator log the mean time per frame.
  Physical iOS devices also enforce the 0.5 ms admission target.

## Replay a walk

From `apps/ios/scripts/ScanReplay` run the following with the local Swift environment.

```bash
heavy swift run -j 4 -c release ScanReplay --room
heavy swift run -j 4 -c release ScanReplay /path/to/bundle
heavy swift run -j 4 -c release ScanReplay --check-mesh /path/to/bundle
```

The first command generates and removes a synthetic room with compressed depth and
confidence planes. The second reads a directory with `frames.jsonl` and its referenced
planes, or a parent containing `bundle/`. No video decoding is needed. The app codec
supports raw half and single precision depth as well as HXDP. The nominal shutter for
missing exposure metadata is 1/250 s.

All three rules see the same depth-derived samples. Each row reports two counts
of distinct 5 cm world voxels and the fully clear shares for each count. The first
includes every voxel seen so far. The second includes a voxel once its 10 cm
overlay cell has any observation within 4.5 m, even at the border, at a poor angle
or during blur. The first point in each voxel determines its overlay cell.

- Old uses the original angular bins and distance weighting.
- Phase 2 preserves the 75° and 3 px gates, a third of a second of dwell and
  the 280 ms maximum gap.
- New runs the live Swift rule. Both overlay rules count fully faded cells.
  Replay also checks every earned clear, including pending fades, for at least
  one sharp interior sample within range.

The comparison approximates surface area. It cannot recover the old ARKit mesh
tessellation, scheduling or motion between stored poses.

With `--check-mesh`, replay also needs the original `session.jsonl` and `session.bin`.
It aligns mesh time to frame zero, decodes each committed PLY and checks previously
clear world positions at each journal update and at the end. It fails if no
changed geometry overlaps a clear cell. This checks fixed coordinates across
mesh changes. Tracking drift can still move a physical surface into another cell.

### Walk tint

Run `heavy swift run -j 4 -c release ScanReplay --tint` for synthetic 256 × 192
depth at 12 Hz. The scenes cover the cabinet walk, a fixed camera centre turning
through 360°, the same turn on a 10 cm radius in a 2.5 m square room, and a
60 cm sideways pass in front of panels at 4.25 m and 4.75 m.

This comparison uses the phone's 10 cm cells. Colour is the earned share of all
seen cells. Step and lean are mutually exclusive shares of the final coloured cells.
The 80% clock uses that same final denominator and includes publication and fade.
The replay checks colour against the frozen rule on every frame. Publication
counts assume successful uploads. CPU time covers depth sampling and observation,
excluding sensor simulation, checks and GPU work. The 200k run preloads coloured
cells outside the walk and reports only the new walk's shares.

## Apple and phone checks

Linux excludes the Apple implementations. On a Mac run the package Metal tests,
including pipeline creation, a negative-coordinate depth mask through the fade,
sensor orientation, target formats and the original fusion and sort checks.
Build the app and run the fixture UI tests. A steady scan should have no hint.

On a phone check portrait and landscape alignment, depth edges and noise, normal
walking, fast pans, loop closure, mesh replacement, tracking loss, starting a new
scan, style changes, still capture and stopping during a draw. Check that a clear
surface stays clear throughout revisits. Profile a long walk for memory growth,
frame rate, GPU time, thermals and recording drops. Compare the replay with real
captures before tuning thresholds.
