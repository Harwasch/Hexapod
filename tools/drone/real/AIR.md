# Frozen scan clearance experiment

The split and candidate list are in [air_plan.py](air_plan.py). The eight TUM sequences are the local public RGB-D inventory. JB3D has no depth truth. Earlier baseline conflicts are already public, including per-sequence counts. This is a prospective comparison of new rules on previously studied data. Neither half is an unseen environment. Both the prefix and distributed scans of each recording stay together.

- Compare unchanged and a 26-neighbour exclusion against every listed rule. Sensor rules only recheck the neighbours of final known solids. The previous pictures-only study already found farther conflicts, so for pictures recheck **every** cell. Keep the simple 26-neighbour exclusion unchanged in both comparisons.
- Eligible rays must actually vote to clear after all scan vetoes. Reject any cell with a solid vote at any time when rechecking. Require the ray to pass within 3 cm of the cell centre and its return beyond the far face by at least twice the replay relative range error times slant range plus the 2 cm position bound. Range errors are 2% for depth and 8% for pictures. For depth require a complete 3×3 patch around the source reading with spread at most max(3 cm, 3% of z). App depth must already have raw confidence 2. Kinect supplies no confidence. No measured depth test for pictures.
- One eligible vote per distinct scan exposure. Measure directions from the camera centres to the voxel centre. Require a pair of eligible views separated by at least the listed angle. For pictures the pair must come from different triangulation pairs, with at least three distinct source exposures between them. Use the qualifying ray closest to the voxel centre per view, breaking ties by pixel order.
- Require zero conflicts on both time splits and both recording halves separately within a modality. Choose before reporting. Exclude any candidate with a choosing conflict, an empty retained map over a half or a clearance gap below 2°. Gap is threshold minus greatest eligible angular spread of a wrong cell meeting all other constraints. Report no challenger separately. Among eligible rules choose the greatest total hull-usable cell count, then most retained free cells, then largest angle. If that choice fails reporting, revert to simple and disclose every failure. No reselection.
- Price on the static scan map is lost cells, remaining cells touchable by the level padded hull, and passage connectivity in a synthetic rectangular lattice. A surface proxy is a 26-connected component of the repeated held-out solid cores, counted once per recording and split. Also count recordings with any retained conflict. Give exact one-sided 95% binomial bounds for retained cells as a working independence calculation. Report component and recording counts alongside. Splits overlap, so don't treat summed opportunities as independent trials.
- Planted cases are stress tests, outside the selection data. Failure there rules out a safety claim even for a zero on public data. No changes to product behaviour.

## Selection lock

On the four choosing recordings, depth `two_15` retains 2,488 prefix and 4,358 distributed cells including 1,104 and 2,338 usable by the padded hull. Zero conflicts, 8.64541° minimum angle margin. It beats `three_15` by 30 retained cells on tied hull counts. `two_5` has one conflict. **Select two views at 15° for depth.**

For pictures `three_30` retains only 8 and 28 cells, no hull placements, zero conflicts and a 13.22475° gap. `four_45` keeps 1 and 7. Every less restrictive rule has at least one conflict. **Select three views at 30° for pictures for reporting only.** It is already unusable for flight. Simple exclusion also fails on this input. There are only ten baseline depth conflicts across overlapping splits of two recordings, far too few for a stable calibration.

## Public results

Plan `9311e3ecb`, selection `59eee065f`, tracker `f1ab79924`, distance `b0046a143`. The choosing half is fr1 desk, rotation, floor and fr3 blank. The reporting half is fr1 desk2, room, XYZ and fr2 hall. Each scan was replayed without subsequent flight carving. Neither candidate sees held-out surfaces. Both telemetry modes use the same scan.

For sensor depth the frozen two-view 15° rule kept 56,590 distributed cells in reporting with zero observed conflicts. It saves 1,259 cells over simple exclusion, including 870 more touchable by the padded hull. The prefix gained nothing in this half. The closest eligible wrong cell had only 9.14° spread, 5.86° short of the cut. The less restrictive 5° rule let through three. The hall contributes 52,932 of the 56,590 retained cells and 815 of the 1,259 saved. The earlier motion capture gap still limits its witnesses.

For pictures, three views at 30° kept only one prefix and two distributed cells in reporting. No candidate with zero errors retained any complete hull placement on either half. **No useful pictures-only rule passed.** Simple exclusion alone also fails for pictures.

### Price, conflict counts and upper limits

Each row is one split over four recordings. R is the number of distinct recordings affected by that rule in **either** split of this half. S is the number of affected connected reference surfaces over the total in this split. Wrong/free counts conflicted and retained cells. Lost counts cells withheld from the current scan. Hull is the number of retained cells a padded hull could touch locally. U95 is the one-sided exact binomial upper percentage per retained cell. An empty map has no upper limit. Gap is in degrees to the closest wrong cell across both splits that met the other tests. A dash means no angular challenger or no angle test.

#### Choosing with sensor depth

| Rule     | Split  | Wrong/free | Lost  | Hull  | U95 %   | R   | S    | Gap ° |
| -------- | ------ | ---------- | ----- | ----- | ------- | --- | ---- | ----- |
| current  | prefix | 6/4,267    | 0     | 2,005 | 0.27734 | 2   | 2/32 | —     |
| current  | blocks | 4/6,978    | 0     | 3,960 | 0.13113 | 2   | 2/34 | —     |
| simple   | prefix | 0/2,454    | 1,813 | 1,072 | 0.12200 | 0   | 0/32 | —     |
| simple   | blocks | 0/3,932    | 3,046 | 2,013 | 0.07616 | 0   | 0/34 | —     |
| two_5    | prefix | 0/2,740    | 1,527 | 1,297 | 0.10927 | 1   | 0/32 | -1.35 |
| two_5    | blocks | 1/4,617    | 2,361 | 2,549 | 0.10271 | 1   | 1/34 | -1.35 |
| two_15   | prefix | 0/2,488    | 1,779 | 1,104 | 0.12033 | 0   | 0/32 | 8.65  |
| two_15   | blocks | 0/4,358    | 2,620 | 2,338 | 0.06872 | 0   | 0/34 | 8.65  |
| three_15 | prefix | 0/2,488    | 1,779 | 1,104 | 0.12033 | 0   | 0/32 | 8.65  |
| three_15 | blocks | 0/4,328    | 2,650 | 2,338 | 0.06919 | 0   | 0/34 | 8.65  |
| three_30 | prefix | 0/2,454    | 1,813 | 1,072 | 0.12200 | 0   | 0/32 | 23.65 |
| three_30 | blocks | 0/4,121    | 2,857 | 2,134 | 0.07267 | 0   | 0/34 | 23.65 |
| four_45  | prefix | 0/2,454    | 1,813 | 1,072 | 0.12200 | 0   | 0/32 | 38.65 |
| four_45  | blocks | 0/3,980    | 2,998 | 2,027 | 0.07524 | 0   | 0/34 | 38.65 |

#### Choosing with pictures only

| Rule     | Split  | Wrong/free | Lost  | Hull | U95 %    | R   | S    | Gap °  |
| -------- | ------ | ---------- | ----- | ---- | -------- | --- | ---- | ------ |
| current  | prefix | 24/1,233   | 0     | 58   | 2.72657  | 3   | 3/32 | —      |
| current  | blocks | 35/1,883   | 0     | 101  | 2.45689  | 3   | 2/34 | —      |
| simple   | prefix | 7/588      | 645   | 32   | 2.22439  | 1   | 1/32 | —      |
| simple   | blocks | 10/693     | 1,190 | 32   | 2.43536  | 1   | 1/34 | —      |
| two_5    | prefix | 0/142      | 1,091 | 0    | 2.08757  | 2   | 0/32 | -11.78 |
| two_5    | blocks | 3/247      | 1,636 | 0    | 3.10904  | 2   | 2/34 | -11.78 |
| two_15   | prefix | 0/52       | 1,181 | 0    | 5.59822  | 1   | 0/32 | -1.78  |
| two_15   | blocks | 1/137      | 1,746 | 0    | 3.41572  | 1   | 1/34 | -1.78  |
| three_15 | prefix | 0/49       | 1,184 | 0    | 5.93060  | 1   | 0/32 | -1.78  |
| three_15 | blocks | 1/129      | 1,754 | 0    | 3.62448  | 1   | 1/34 | -1.78  |
| three_30 | prefix | 0/8        | 1,225 | 0    | 31.23440 | 0   | 0/32 | 13.22  |
| three_30 | blocks | 0/28       | 1,855 | 0    | 10.14657 | 0   | 0/34 | 13.22  |
| four_45  | prefix | 0/1        | 1,232 | 0    | 95.00000 | 0   | 0/32 | —      |
| four_45  | blocks | 0/7        | 1,876 | 0    | 34.81637 | 0   | 0/34 | —      |

#### Reporting with sensor depth

| Rule     | Split  | Wrong/free | Lost   | Hull   | U95 %   | R   | S    | Gap ° |
| -------- | ------ | ---------- | ------ | ------ | ------- | --- | ---- | ----- |
| current  | prefix | 6/17,540   | 0      | 14,323 | 0.06750 | 2   | 1/49 | —     |
| current  | blocks | 16/70,092  | 0      | 51,588 | 0.03467 | 2   | 3/45 | —     |
| simple   | prefix | 0/13,441   | 4,099  | 11,458 | 0.02229 | 0   | 0/49 | —     |
| simple   | blocks | 0/55,331   | 14,761 | 42,830 | 0.00541 | 0   | 0/45 | —     |
| two_5    | prefix | 0/13,632   | 3,908  | 11,540 | 0.02197 | 1   | 0/49 | -4.14 |
| two_5    | blocks | 3/58,484   | 11,608 | 44,606 | 0.01326 | 1   | 1/45 | -4.14 |
| two_15   | prefix | 0/13,441   | 4,099  | 11,458 | 0.02229 | 0   | 0/49 | 5.86  |
| two_15   | blocks | 0/56,590   | 13,502 | 43,700 | 0.00529 | 0   | 0/45 | 5.86  |
| three_15 | prefix | 0/13,441   | 4,099  | 11,458 | 0.02229 | 0   | 0/49 | 5.86  |
| three_15 | blocks | 0/56,490   | 13,602 | 43,633 | 0.00530 | 0   | 0/45 | 5.86  |
| three_30 | prefix | 0/13,441   | 4,099  | 11,458 | 0.02229 | 0   | 0/49 | 20.86 |
| three_30 | blocks | 0/55,698   | 14,394 | 43,058 | 0.00538 | 0   | 0/45 | 20.86 |
| four_45  | prefix | 0/13,441   | 4,099  | 11,458 | 0.02229 | 0   | 0/49 | —     |
| four_45  | blocks | 0/55,414   | 14,678 | 42,875 | 0.00541 | 0   | 0/45 | —     |

#### Reporting with pictures only

| Rule     | Split  | Wrong/free | Lost  | Hull | U95 %    | R   | S    | Gap ° |
| -------- | ------ | ---------- | ----- | ---- | -------- | --- | ---- | ----- |
| current  | prefix | 5/362      | 0     | 0    | 2.88208  | 2   | 2/49 | —     |
| current  | blocks | 8/2,376    | 0     | 0    | 0.60670  | 2   | 4/45 | —     |
| simple   | prefix | 1/267      | 95    | 0    | 1.76432  | 1   | 1/49 | —     |
| simple   | blocks | 0/1,710    | 666   | 0    | 0.17504  | 1   | 0/45 | —     |
| two_5    | prefix | 0/5        | 357   | 0    | 45.07197 | 0   | 0/49 | 0.24  |
| two_5    | blocks | 0/18       | 2,358 | 0    | 15.33175 | 0   | 0/45 | 0.24  |
| two_15   | prefix | 0/3        | 359   | 0    | 63.15969 | 0   | 0/49 | 10.24 |
| two_15   | blocks | 0/7        | 2,369 | 0    | 34.81637 | 0   | 0/45 | 10.24 |
| three_15 | prefix | 0/3        | 359   | 0    | 63.15969 | 0   | 0/49 | 10.24 |
| three_15 | blocks | 0/6        | 2,370 | 0    | 39.30378 | 0   | 0/45 | 10.24 |
| three_30 | prefix | 0/1        | 361   | 0    | 95.00000 | 0   | 0/49 | 25.24 |
| three_30 | blocks | 0/2        | 2,374 | 0    | 77.63932 | 0   | 0/45 | 25.24 |
| four_45  | prefix | 0/0        | 362   | 0    | —        | 0   | 0/49 | —     |
| four_45  | blocks | 0/2        | 2,374 | 0    | 77.63932 | 0   | 0/45 | —     |

U95 uses the 95th percentile of Beta(wrong + 1, free − wrong), or 100% when every cell is wrong. For zero errors this reduces to 1 − 0.05^(1/n) as a fraction. These estimates assume independent, equally observable trials. Nearby cells share depth and pose errors, and many have no later witnesses. They are optimistic limits on the observed conflict metric. The 26-connected surface proxy can join the floor to walls or fragment one object. For zero affected reporting surfaces the analogous upper limits are 5.93% on 49 prefix components and 6.44% on 45 distributed components. With zero affected reporting recordings out of four, the upper limit is **52.71%** per recording under independent sampling. None is a certified collision rate.

### Reproduce locally

Use the same trusted Python environment as the [private reader](PRIVATE.md). Keep each invocation in the queue separately.

```sh
d="$HOME/.cache/drone-scan"
export HEAVY_CPUS=4 HEAVY_MEM=7G OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
r=$(mktemp -d "$d/tmp/air.XXXXXXXX")
"$d/bin/compile" timeout -k 5 1120 "$d/real-env/bin/python" -IB tools/drone/real/air_tum.py choose > "$r/choose"
"$d/real-env/bin/python" -IB tools/drone/real/air_report.py "$r/choose"
"$d/bin/compile" timeout -k 5 1120 "$d/real-env/bin/python" -IB tools/drone/real/air_tum.py report > "$r/report"
"$d/real-env/bin/python" -IB tools/drone/real/air_report.py "$r/choose" "$r/report"
"$d/bin/compile" timeout -k 5 1120 "$d/real-env/bin/python" -IB tools/drone/real/test_room.py --compiled
```

## What the planted counterexamples rule out

**No tested rule has zero wrong cells across public and invented scenes.** Neither the sensor selection nor the simple exclusion qualifies as a safety proof. The proposals below are limited to an additional restriction on today's map.

The original nine probes again assigned 9/9 expected labels. Eight are sensor cases. They deliberately contradict a background return far from any solid in the scan. In the actual scratch replay, all eight remained falsely free under simple exclusion and all five sensor candidates because those rules retain distant air. They were reference shift, thin surface, moved face, edge mixing, corner hit, darkness, ambiguous return and the unexplained control. The ninth is a stereo overestimate. Simple and the first three picture candidates retained it. Three views at 30° and four at 45° withheld it.

The new tests use two passes of four views spanning 64°, a 16 cm target cube and an adjacent column except for the arriving box. They score a planted occupied cell directly, even if an object is too narrow for the normal two screened depth witnesses. The distance grid is supplied to the unmodified scan logic. The pictures experiments inject the same error into hypothetical overlapping triangulation pairs with the replay's larger uncertainty. They test the rule conditional on that failure, without estimating how often matching makes it.

| Occupied target                       | Depth current / simple / 2 at 15° | Pictures current / simple / 3 at 30° |
| ------------------------------------- | --------------------------------- | ------------------------------------ |
| 18 mm post                            | 0 / 0 / 0                         | 0 / 0 / 0                            |
| 8 mm cable                            | 1 / 0 / 1                         | 1 / 0 / 1                            |
| Glass returning the wall behind       | 1 / 0 / 1                         | 1 / 0 / 1                            |
| Dark face returning the wall behind   | 1 / 0 / 1                         | 1 / 0 / 1                            |
| Shared 14 cm shift across both passes | 1 / 0 / 1                         | 0 / 0 / 0                            |
| Box enters previously empty space     | 1 / 1 / 1                         | 1 / 1 / 1                            |

One means the rule still calls the occupied cell free. Even four views at 45° retain every incorrect current clearance in these six tests. The post and pictures drift were already withheld by the original scan. The darker luma is immaterial to these range-only rules. Repeated consistent readings cannot distinguish an unobserved foreground from a true empty path. A box arriving later also needs live revalidation.

### Passage test

Two invented bays are connected by a 16 cm doorway or a 128 cm long passage. Nominal widths 80, 100 and 120 cm give 5, 6 and 7 fully contained lateral cells. Continuous walls, two parallel camera tracks with both viewing directions and ideal centre rays supply optimistic coverage. A four-neighbour search moves a complete 4×4 horizontal footprint over two identical clear height layers, from wholly inside one bay to wholly inside the other. This is the minimum level yaw envelope with 8 cm margin. The test excludes turns, acceleration, live uncertainty and braking. The existing free map is an ideal empty interior. The comparison tests loss of connectivity from each rule, with hypothetical successful pairs for pictures. It does not model reconstruction yield.

Each triplet shows connectivity at 80 / 100 / 120 cm in that order. A 1 means connected.

| Rule             | Depth door | Depth passage | Pictures door | Pictures passage |
| ---------------- | ---------- | ------------- | ------------- | ---------------- |
| Current          | 111        | 111           | 111           | 111              |
| Simple           | 011        | 011           | 011           | 011              |
| Two at 5°        | 111        | 111           | 111           | 111              |
| Two at 15°       | 111        | 111           | 111           | 111              |
| Three at 15°     | 111        | 111           | 111           | 111              |
| Three at 30°     | 111        | 111           | 010           | 000              |
| Four at 45°      | 111        | 111           | 010           | 000              |

The non-monotone picture result is sensitive to track placement relative to the lattice. The tracks move with the opening centre. Requiring the hull to go all the way to within one cell of each back wall further reduces picture connectivity. One favourable alignment cannot establish a minimum door width.

### Suggested DroneExplore test

For a conservative sensor fallback, compute the simple 26-neighbour mask after all spin observations in Survey, before transferring scan clearance to the route planner or guard. Withhold every adjacent cell as unknown on both grids, including air previously opened on an earlier key. Keep the actual solid votes intact. An experimental alternative could keep the angular witness data in Survey.observe next to the existing blocked and withheld sets, with the two-view decision at scan finalisation. The cable, common drift and background-return failures rule out relying on the angular exception alone.

The regression should send identical keys in different orders, include a late solid neighbour and duplicate one view with many rays. Assert the fine and coarse queries both withhold the suspect space and the padded hull cannot pass. Test the 80 cm bottleneck and the live arrival of the box too. Require independent foreground evidence or a live check before restoring questionable cells. For pictures-only, even the simple fallback has distant errors and cannot serve as a guard. No product code changed.
