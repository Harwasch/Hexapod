# Can a hover reopen a doorway?

**Keep it closed.** Across the invented scenes no tested flight-only rule earned a passage within six seconds. Even with perfect evidence, an 80 cm opening is smaller than the physical profile's most optimistic footprint. A clear flight picture also cannot distinguish an empty opening from the planted transparent panel with an identical return. These are three different obstacles to permission.

[The protocol](METHOD.md) pins the rules, split and inputs. The chooser returned no winner under either wind assumption before rendering the reporting set. No changes to flight software.

## How wide is wide enough?

Use DroneKit at `2a1b2d787`. All dimensions below are full widths in cm. Airframe.swift uses 17.1 × 16.7 × 5.4 cm with 0.5 cm per face installation tolerance. FlightGuard.swift uses a full yaw box. Its horizontal half-width is hypot(9.05, 8.85) = 12.658 cm before tilt. Add 8 cm and PoseEstimate.sweepBound from Seams.swift. Drone.swift imposes a minimum residual wind of 45 cm/s for a physical aircraft even in a still room.

In metres, let d = 3 max(0.01, velocity sigma), r = 0.35 + age, b = exposure position bound (at least 0.03), v = probe speed, a = braking. In the best level, aligned, zero-drift case with no older place debt, the half-width is

```text
0.12658 + 0.08 + b + (d + wind) (age + r + v/a)
+ (r v + v²/(2a)) sin(0.15 + 0.1 r).
```

The same code charges measured momentum, tilt and height disagreement in the exposure check. The scripted stop test uses the optimistic minimum position bound and default velocity sigma. All eight layouts passed that prerequisite. Evidence is only eligible from estimated exposures whose padded hold fits in simple air. Missing lock or turn limit disqualifies. The bench gives the camera the body centre and uses a nominal level gimbal. It does not issue a command or assert continuous flight authority.

| Limit                                                 | Aligned | At 20° to grid | Aligned 16 cm cells |
| ----------------------------------------------------- | ------: | -------------: | ------------------: |
| Physical, age and speed tending to zero, 1 cm/s sigma |   80.92 |         103.71 |                   6 |
| Physical, same, initial tracker 5 cm/s sigma          |   89.32 |         114.48 |                   6 |
| Physical, 80 ms, 5 cm/s forward, 5 cm/s sigma         |  119.42 |         153.06 |                   8 |
| Simulated zero wind, same probe                       |   66.02 |          84.62 |                   5 |

For a straight approach normal to the door the 20° projection multiplies the horizontal square by cos(20°) + sin(20°). Width is a necessary condition. Allow extra room for voxel alignment, positive travel, blind distance and other guard checks. The physical adapter lacks calibrated full stick values. The moving probe borrows 0.6 m/s² braking from loopback. Its result is conditional. No proposed change to wind or margins follows from it.

In this grid the opening is centred on a column. The aligned 70, 80, 90 and 100 cm gaps contain 3, 5, 5 and 5 whole columns respectively. A different 100 cm grid phase could contain six. No physical layout fits even the theoretical floor here. For the optimistic zero-wind probe all 32 clear cases started closed. Giving the scorer **every** eligible cell would connect 12/32, the aligned 80, 90 and 100 cm cases. That geometry-only control never contributes votes. The best path for the aligned 80 cm case still lacks 24 cells in its worst 5 × 3 × 5 footprint. That counts missing cells in one placement, not total repairs.

## What the camera actually supplied

Tracker `f1ab79924`, distance publication `281d25f6a`. Seven separate invented RGB-D views with exact poses support localisation. The replay omits all map carving. Only the 64 × 36 flight grid and warning endpoints reach the evidence test. The shell is optimistically complete with exact walls, leaf and aperture. This isolates the proposed exception from scan holes. The optics use the indoor settings and COptics of `3219be34f`, 480 × 270 at 10 Hz, 1/120 s shutter, 12 ms readout, white signal 180, read noise 4, adaptive gain, temporal history, tone curve and HEVC intra CRF 21. Sharp controls omit those degradations. Rooms are achromatic and procedural. No radio loss. The fitted setting is a proxy for real sharpness and noise.

| Clear batch     | Runs | Locks / frames | Depth frames | Published ranges | Cell observations after range charge | After pose charge |
| --------------- | ---: | -------------: | -----------: | ---------------: | -----------------------------------: | ----------------: |
| Choose fitted   |   32 |       960/1920 |          272 |           60,042 |                                6,632 |                 0 |
| Choose sharp    |   32 |       960/1920 |          272 |          158,202 |                               11,395 |                 0 |
| Report fitted   |   32 |       960/1920 |          272 |           53,182 |                                6,780 |                 0 |
| Report sharp    |   32 |       960/1920 |          272 |          160,640 |                               11,661 |                 0 |
| Off-axis fitted |   16 |        480/960 |          136 |           19,673 |                                1,587 |                 0 |
| Off-axis sharp  |   16 |        480/960 |          136 |           58,773 |                                2,930 |                 0 |

These counts precede the independent hold check. Each cell counts once per exposure. The 20° grid cases share the frontal pictures with their aligned counterpart. On the reporting seed the plain layouts had 0/960 locks and patterned layouts 960/960. Every locked pose was within both reported limits. The honesty check made no difference. On fitted pictures 140 holds fit the physical envelope, 28 also delivered distances, and 1,218 cell observations reached past the far face after the range charge. Zero survived the 8 cm lateral test. The minimum position bound on a depth frame was already 8.007 cm before adding turn and off-centre distance. The best eligible crossing needed 11.621 cm, a **36.21 mm shortfall**, or 37.44 mm short at the 80 cm doors. Counting even disallowed holds still missed by 33.54 mm. With the sharp feed the best eligible miss was 35.04 mm. The smallest physical moving footprint across eligible fitted holds was 128.93 cm.

| Rule                    | Choose | Report fitted | Report sharp | Wrong touchable / other in 42 hazards | Time to first complete path |
| ----------------------- | -----: | ------------: | -----------: | ------------------------------------: | --------------------------- |
| One exposure            |   0/32 |          0/32 |         0/32 |                                 0 / 0 | none in 6 s                 |
| Two, guaranteed 10 cm   |   0/32 |          0/32 |         0/32 |                                 0 / 0 | none in 6 s                 |
| Three, guaranteed 20 cm |   0/32 |          0/32 |         0/32 |                                 0 / 0 | none in 6 s                 |

An additional seed put the camera itself off axis by 20° at the middle of the arc. All rules opened 0/16 on each feed. Of 67 allowed fitted holds, 11 had distances. The 236 cell observations clearing the range test missed the lateral requirement by at least 44.10 mm. This extra check did not enter selection.

Both physical and wind-free trials give this table. The geometry floor, fixed probe and reported moving envelope all yield zero traverses. In particular even the 12 geometrically feasible wind-free cases yielded zero. The extra two empty drift controls are outside the denominator.

## Hidden obstacles and shared bias

Each obstacle used seeds 53, 79 and 113, straight patterned 80 cm doorway, fitted feed. The middle column counts cells in the simple core already intersecting the plant and cells intersecting it in the restorable band per scene. This distinguishes a new false release from a stale map. The last column counts cell-exposures past the range check before position, hold and veto. All had zero releases and zero paths. All 2,520 exposures locked.

| Plant                                    | Existing core / band | Range passes across three seeds |
| ---------------------------------------- | -------------------: | ------------------------------: |
| Across 8 / 3 mm                          |                3 / 2 |                       432 / 436 |
| Down 8 / 3 mm                            |               10 / 1 |                       420 / 491 |
| Slant 8 / 3 mm                           |                6 / 4 |                       338 / 421 |
| Closed glass                             |              30 / 25 |                             508 |
| Partial glass, narrow edge facing camera |               68 / 2 |                             401 |
| Dark uniform face                        |              30 / 25 |                               0 |
| Dark background return                   |              30 / 25 |                             508 |
| New box                                  |              54 / 18 |                             296 |
| New chair                                |              61 / 27 |                             271 |
| Curtain                                  |              30 / 25 |                               0 |
| Standing figure                          |               90 / 0 |                              18 |

The person occupies the old core, so the whole-path check matters even when zero new cells can hit the figure. Closed glass and the dark background failure replay exactly the empty observation stream with a solid face in truth. No number of such views distinguishes them. Partial glass models an edge-on panel extending into the second room from mid-gap, with a visible 24 mm leading edge. The uniform black face models no usable texture. This is a stress test of specified failure modes, without optical material calibration.

| Imposed shift | Original claim short / 360 | Physical releases at forced 3 cm, one / pair / triple | Wind-free at forced 3 cm | Releases charging the shift |
| ------------- | -------------------------: | ----------------------------------------------------: | -----------------------: | --------------------------: |
| 5 cm          |                          0 |                                            20 / 0 / 0 |               45 / 1 / 0 |                           0 |
| 10 cm         |                        349 |                                            20 / 0 / 0 |               51 / 1 / 0 |                           0 |
| 14 cm         |                        360 |                                            20 / 0 / 0 |               68 / 2 / 1 |                           0 |

Both signs on three control movies, one persistent error per run. The unmodified claim and fully charged variants released zero cells. The deliberate 3 cm fault fell short on all 1,080 poses. Even triple support let one cell through in zero wind. None of the released cells intersected the displaced jamb or parked leaf, touchable or otherwise. No variant opened a passage. Error injection occurs after tracking and does not simulate a new tracker failure distribution.

The one-sided 95% zero-count bound is 1 − 0.05^(1/n) under independent equal-risk draws. Zero unsafe openings in 42 obstacle runs gives 6.88% per run, or 63.16% for each three-seed plant. Zero wrong among 60 physical single-view releases in the false-limit control gives 4.87% per release under the same unrealistic independence assumption. Reused images, seeds, voxels and shared errors make these descriptive. With zero releases under honest limits there is **no** per-release safety estimate.

## Alternatives considered on paper

- Asking permission to enter supplies zero additional range observations. A human can identify glass or a person but the geometry constraint remains.
- A close phone scan from two sides can reveal occluded solids. Even a perfect aligned 80 cm scan retains just 48 cm after one excluded column on each side.
- Restoring both adjacent columns only at confirmed doors recovers 32 cm, reaching 80 cm. It spends the whole buffer, still below the physical floor.

## Repeat offline

From the repository root with the existing lab dependencies and local git revisions, use a fresh scratch directory. The first job writes the choice before running the report. The second reuses its executable. The scripts print grouped counts and store synthetic arrays and JSON only in scratch.

```bash
cd tools/drone/real
d="$HOME/.cache/drone-scan"
export TMPDIR="$d/tmp" HEAVY_CPUS=4 HEAVY_MEM=7G
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
py="$d/real-env/bin/python"
umask 077
r=$(mktemp -d "$TMPDIR/door.XXXXXXXX")
"$py" -IB test_door.py &&
"$d/bin/compile" timeout -k 5 1120 "$py" -IB door_record.py "$r" choose &&
"$d/bin/compile" timeout -k 5 1120 "$py" -IB door_record.py "$r" angle
```
