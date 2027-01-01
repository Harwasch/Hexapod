# Room survey 4 · simulation only

Four paired real simulations at 120 s maximum with one separate perfect-parts pair on home 5. No contact in ten flights. Baseline G f96bfdf7d, revised G df4eec563, F 40ac3ce00, guard de17454c9, tracker 723170cf7, distances b0046a143, simulator f302b3e0a, ground 829b2b1cb. Both builds use the same trace instrumentation, walls own, scan person follow and landing answer yes after four seconds. Home numbers are distinct layouts. The real pilot receives no simulator truth. In the all arm F supplies the perfect components. Patch ranges stay in the judge. No hardware, cloud job or rule changes.

## What changed in flight

Read each pair as baseline → revised. The main number is percent of reachable 3D area clipped to the confirmed starting room, with the one-pixel test at each patch. Close is F's original horizontal close score filtered at 0.5 m. The blur columns count visible patch observations.

| Arm and home | Sharp 3D %    | Raw 3D %      | Sharp close % | Blur at 0.5 m % | Blur at range % | Metres        | Moving s      | Hover s      | Refused s    |
| ------------ | ------------- | ------------- | ------------- | --------------- | --------------- | ------------- | ------------- | ------------ | ------------ |
| real 1       | 0 → 1.15      | 0 → 1.90      | 0 → 0         | 35.1 → 72.8     | 15.9 → 41.5     | 1.65 → 4.15   | 3.8 → 17.15   | 41.1 → 80.4  | 17.15 → 19.3 |
| real 3       | 2.81 → 4.87   | 2.89 → 5.07   | 0 → 1.81      | 35.3 → 32.5     | 14.2 → 12.6     | 1.89 → 2.31   | 1.3 → 2.15    | 58.6 → 71.2  | 26.6 → 36.5  |
| real 5       | 1.25 → 0.16   | 1.80 → 0.39   | 1.11 → 0      | 43.1 → 47.2     | 28.9 → 31.6     | 2.73 → 2.80   | 6.65 → 8.0    | 64.05 → 67.2 | 45.55 → 41.0 |
| real 7       | 0 → 1.07      | 0 → 1.11      | 0 → 0         | 20.6 → 30.6     | 15.6 → 7.3      | 2.15 → 3.33   | 4.5 → 12.45   | 109.8 → 34.7 | 2.5 → 69.6   |
| all 5        | 88.14 → 86.55 | 89.24 → 88.24 | 44.44 → 43.70 | 74.4 → 69.9     | 59.3 → 64.2     | 11.19 → 13.77 | 31.65 → 38.25 | 85.2 → 78.6  | 0 → 0        |

[Time by reason](room-witnesses/seconds.csv) includes the other aircraft states. Refusals take priority over movement. Both real baselines 1 and 3 and revised 3 landed before cutoff. The other flights were truncated. A cutoff with no contact is still an unfinished flight.

| Real home | Survey dips     | Band exposures / affected cells | Zero votes / also no repeat | First pad gap s | Peak height m | Peak horizontal distance m | Time with a return gap % |
| --------- | --------------- | ------------------------------- | --------------------------- | --------------- | ------------- | -------------------------- | ------------------------ |
| 1         | 35 → 1 lost fix | 2/6 → 5/9                       | 6/5 → 6/5                   | 13.3 → 34.9     | 1.27 → 1.33   | 0.43 → 0.42                | 66.6 → 39.5              |
| 3         | 7 → 15          | 0/0 → 0/0                       | 0/0 → 0/0                   | 7.0 → 5.5       | 1.28 → 1.30   | 0.13 → 0.14                | 32.5 → 45.2              |
| 5         | 6 → 15          | 0/0 → 0/0                       | 0/0 → 0/0                   | 6.9 → 7.3       | 1.28 → 1.30   | 0.07 → 0.12                | 61.2 → 60.3              |
| 7         | 1 → 1           | 8/96 → 2/24                     | 75/7 → 22/1                 | 13.9 → none     | 1.28 → 1.31   | 0.40 → 0.38                | 90.8 → 0.7               |

Peak values use the first six seconds after the first offer or until its replacement, whichever is earlier. The higher target was 1.42 m in all four real flights. None attained that in the measurement window. Gap time uses the last active current, pad or route failure while flying before return, including masked intervals. The cell columns include the minimum quote during return. A cell can enter the larger box for only one tick. The paired change combines the new bearings, first approach and disabling the hold. It does not isolate height or distance. The altitude trial alone cannot justify a higher launch policy.

- **1.** Baseline pad loss preceded the dips and return at 32.9 s. Revised got its first picture at 21.5 s. The pad failed at 34.9 s and the box repeatedly grew and shrank. One lost fix at 71.816 s produced no fit statistics. It reached three pictures and stayed in survey.
- **3.** Both flights ran into spin and mesh constraints, then weak region spread forced return at 72.1 and 87.8 s. Revised had 186–236 matches in just 5–7 regions at the dips. It spent 27.45 s refused for an unproved hover place.
- **5.** Baseline had 27 s of height mismatch. In the revision all 15 dips faced left at level pitch, 417–463 matches across 12 regions. RMS was 1.323–1.351 px. Return moved from 63.8 to 90.5 s. Neither flight finished a planned picture. More survey time did not improve the file.
- **7.** The revised survey avoided the earlier pad trap but hit six tracker regions at 42 s and requested return at 51.05 s. New bands at 66.232 and 66.618 s reached 24 cells of the minimum quote. The guard refused 53.95 s for noWayHome. Do not treat the improvement in the survey gap column as successful recovery.
- **5 all.** Mode 2 did not end early in either flight. Original mode 2 finished 16 views at 95.2 s, got one detail picture and rejected the remaining detail legs on proof from 106.7 s. Revised reached 15/16 by cutoff. It skipped node 4 once and node 8 twice on capture timeout and node 6 on proof. The raised corner exceeded the 9 cm sweep tolerance, dropping wall-sweep time from 35.8 s to zero. This is a pace regression. Neither case established a need for a wall hint.

[Joint looks](room-witnesses/looks.csv) count choices separately from successful observations. Of 16/21/12/0 real proof looks, only eight in home 1 framed the centre in any delivered image with confidence ≥0.75 within 2.5 s or until the next choice. None of those eight saw any positive depth in the qualifying pictures. Four ordinary travel offers also targeted gaps. No measured airborne closure was recovered by these choices. The angle check predicts endpoint support. It cannot keep a window open. In home 3 the first pad look needed about 1.85 radians at a maximum of 0.25 rad/s, or 7.4 s. A current-box failure interrupted it after 0.1 s. Many such gaps disappear as the hull changes. The existing time limit can cut off even uninterrupted long turns.

## What the tracker saw

The [dip ledger](room-witnesses/dips.csv) counts transitions below 0.75, including a separate returning flag. The [picture ledger](room-witnesses/weak.csv) also keeps the following weak images, one per delivered stamp. A long weak interval can be one dip or a sequence of crossings while the explorer waits for consecutive strong fixes. The [episode ledger](room-witnesses/episodes.csv) counts that recovery separately.

| Home | Stamp s | Confidence | Pitch ° | Yaw °  | Matched points | 4×3 regions | Wall m | Luma  | Centre    |
| ---- | ------- | ---------- | ------- | ------ | -------------- | ----------- | ------ | ----- | --------- |
| 1    | 25.617  | 0.749735   | −35.38  | −15.50 | 130            | 10          | 3.72   | 112.0 | oak floor |
| 3    | 62.926  | 0.689920   | +17.71  | −20.15 | 208            | 6           | 2.11   | 115.4 | plaster   |
| 3    | 69.508  | 0.688079   | +18.41  | −20.57 | 208            | 6           | 2.14   | 113.3 | plaster   |
| 3    | 70.608  | 0.686063   | +18.41  | −20.57 | 205            | 6           | 2.13   | 113.5 | plaster   |

Wall distance is horizontal along the camera heading. Centre range uses the optical ray to the first object. The simulator supplies decoded brightness (mean Y on 0–255), contrast and glare, with no calibrated lux reading. The first four flights had no glare at survey dip onsets and saturated the tracker's contrast term at 1. Estimated landmark projections are thinned 8×6 bearings and 4×3 bins. Actual support comes from the tracker fit at the same stamp. A good prediction cannot authorize a move.

The fit uses min(0.96, support/50, regions/8, 0.05/error) × quality. In home 1 the 35 survey crossings looked down at the floor at −34.2° to −35.4° during pad recovery. At 25.617 s the factor was 0.96 × 0.780974, with reprojection RMS 1.324 px. Even full retention and contrast give at most 0.96/(1 + 0.16 RMS²). The crossing is at RMS 1.323 px. In home 3 six occupied regions capped confidence at 0.75 × 0.919893 = 0.690 even with 208 matches. The explorer predicted 11 regions. Home 5 had 12 actual regions throughout its six survey crossings, pitch −11.5° to +11.8°. Home 7's single crossing had 156 matches in 12 regions. Low support count alone explains none of these four baselines.

## Admission and camera choice

The simulated room switch stays off in ordinary use. In mode 2 a missing cell must project inside the middle 80% of both axes. Remove its whole 4×3 region and demand at least 12 independent bearings across seven remaining regions. Rank feasible angles by spread, count, tilt and turn. Sample the path to that angle and recheck the picture on every command. A failed current box allows no turn. A failed way home allows no translation. If a bearing cannot do both jobs, use another target or a supported survey look. A gap still open after the return proof recovers can bias the choice of a regular station. The existing three-attempt limit per cell within 32 cm applies. No planning hint produces a vote.

Try an extra 16 cm of height at launch, rehearse a level approach before looking down and try bearings offset up to 0.60 rad plus farther stations. Each candidate still has to pass the forward, reverse, home, braking, precision, budget, camera and landmark checks. When repeated searches fail on the same unsupported wall for 12 s despite a proved return, the phone can read `roomHint`, for example “Add a print on the left wall”. Directions are relative to launch. A persistent blind current bearing retains the shorter recovery timeout. Proof loss alone cannot start the wall timer. The moving hold and its still control require an explicit speed. Neither was retuned.

## Depth evidence

[Closure pixels](room-witnesses/closures.csv) and [ray alternatives](room-witnesses/rays.csv) are from the disposable judge. The complete depth handoff is in `out/depth/room-plan4`. One row identifies the first contributing sample for a previously free cell per band closure. Direct hits are excluded. Repeated solid votes reset progress. A ray in a conflicting image is counted in mixed and earns no clearing vote. Reopening needs three effective observations. Keep pad entries separate from temporary expansions of the current box.

For surface distance D and projected cell distance t, clearance needs D(1−2r) − b > t with bound b and frame relative error r. At fixed errors a centred ray with positive margin is a geometric opportunity. It still needs a measured, unoccluded, sampled crossing. For a flat floor at height zero, the least downward tangent to the 8 cm sphere gives a stronger impossibility test. With camera height Y, cell height h and centre distance d, set α = asin((Y−h)/d) − asin(0.08/d). When Y > h + 0.08 the best possible margin is bounded above by Y(1−2r)/sin(α) − b − √(d²−0.08²). An earlier surface only shortens that distance. These tests freeze the recorded errors and use true geometry only in the judge.

- **Home 1 baseline.** At 13.224 s the floor pixel (21,26) with 18.44 and 9.07 cm baselines put (−5,2,−6) in the band. Slant 2.062 m, b 0.116 m and r 8.27% give 45.7 cm of band. From (−0.284,1.252,0.283) m, yaw −20.55°, pitch −34.44° would leave 22.5 cm past the centre. All six pad blockers had positive centre margin. Only two had even one subsequent survey depth picture framing that centre, none three. Five had no repeat closure. The other saw competing evidence in one picture.
- **Homes 3 and 5 baseline.** The active pad events reached 23 and two distinct spin-band cells respectively. No new airborne band closure entered the active corridor. Tightening the box can move these cells out of the check without changing their state.
- **Home 7 baseline.** Seven of eight pad cells reopened. Cell (0,2,−5) closed at 15.519 s and got one vote at 15.830 s. From (−0.264,1.262,0.295) m, +18.72°/−38.80° had 18.6 cm margin. The separate expanded current-box check included 75 band cells with zero votes. No centre ray to these 75 cleared at the closing errors. Even the upper tangent failed on 31 at the exposure, 70 from 16 cm higher and 12 from 32 cm left and 32 cm back. Those offsets are geometric probes only. Greater height can hurt on a low target.
- **Historical home 3, mode 1.** The archived 34.013 s exposure had b 10.8 cm and r 8.9%, or 28.6 cm at one metre. At the recorded camera position (−0.163,1.255,−0.101), the ground beyond (0,2,−3) and (2,2,−1) allowed centre margins of 8.6 and 10.3 cm at yaw/pitch +39.0°/−65.7° and +92.1°/−56.6°. No clearing vote arrived. The old log lacks pair IDs and pixels. These two sightlines use saved truth positions and the same home geometry. The measured pixel list comes from the new flights.

## Scoring

Ordinary indoor light, 1/120 s at 2,112 px focal length. Use 17.6 × (speed/range + angular rate), including gimbal motion, with total speed bounding lateral speed. The 4 Hz judge compares 0.5 m and true range on the **same visible patch observations**, including already paired areas. It keeps independent first bearings for raw and sharp pairs and checks the raw replay against F. A different first witness can change which second angle qualifies. [Scores](room-witnesses/scores.csv) retain the original frame-level half-metre scores. [Audit](room-witnesses/audit.csv) gives the paired patch scores. The two blur percentages have different denominators.

A separate file manifest keeps only delivered 10 Hz survey pictures passing the one-pixel limit at 0.35 m, the nearest eligible subject. Tracking can still use other pictures. This is a simulated selection manifest. There is no media export in this harness. It uses the assumed exposure and centre model, without rolling-shutter or lens-edge effects.

## Remaining surfaces

The first-version cloud summary (005215afa) gives 81%, 88%, 89%, 89% 3D on homes 3, 4, 7, 8 with 62%, 58%, 36%, 30% battery left. There are no per-patch records, ticks or last search reasons for those flights in the supplied notes. Those percentages cannot identify the missed surfaces or distinguish an exhausted queue from a failed admission.

The following is an offline geometry experiment with the two original proposals on each fixed extended spin, using the start-room scorer. Mode 1 uses its proposed triangle of band sweeps and fills in the remainder. Mode 2 uses the 16 nominal wall looks. Both then replan detail until empty. The table omits flight, admission, motion pictures, blur, battery and map updates. It cannot reconstruct a flown trajectory. Mode 1 need not get the proposed triangle in flight. Home 7 is the open yard with no ceiling.

| Home | Mode | Proposed views | First → final 3D % | Missing wall m² | Ceiling | Floor | Objects | Door area | One bearing | Occluded by objects |
| ---- | ---- | -------------- | ------------------ | --------------- | ------- | ----- | ------- | --------- | ----------- | ------------------- |
| 3    | 1    | 75             | 95.33 → 95.47      | 1.38            | 0       | 0.12  | 2.67    | 0         | 0.79        | 1.65                |
| 3    | 2    | 33             | 87.74 → 93.34      | 2.65            | 0.24    | 0.16  | 3.07    | 0         | 1.61        | 3.09                |
| 4    | 1    | 85             | 96.82 → 96.84      | 1.12            | 0       | 0     | 2.81    | 0         | 0.89        | 1.38                |
| 4    | 2    | 47             | 90.26 → 94.82      | 2.01            | 1.14    | 0.08  | 3.21    | 0         | 1.64        | 2.31                |
| 7    | 1    | 86             | 91.50 → 91.67      | 4.52            | —       | 0.08  | 3.68    | 0         | 1.69        | 3.89                |
| 7    | 2    | 44             | 78.72 → 89.11      | 5.75            | —       | 0.31  | 4.77    | 0         | 2.96        | 5.52                |
| 8    | 1    | 74             | 95.97 → 96.05      | 1.04            | 0       | 0.15  | 3.09    | 0         | 0.76        | 1.33                |
| 8    | 2    | 39             | 89.15 → 93.94      | 1.66            | 0.95    | 0.19  | 3.78    | 0         | 1.68        | 2.03                |

The last two columns overlap the surface columns. Occluded means a non-shell object obstructed at least one otherwise eligible line of sight from a proposed station, irrespective of its framing. It need not obstruct every angle. Objects include furniture, artwork and fittings. Door area is within 20 cm of the threshold plane and 85 cm of its centre laterally. Holes contain no scorable surface. The [flown surface ledger](room-witnesses/surfaces.csv) uses the last whole-second sample and separates never seen, one bearing, raw pair only and paired in both judges.

All eight offline plans reached zero new detail views. The detail objective takes the highest upward-facing patch per 32 cm column, requires 2.5 mm/px and seeks a second bearing at least 15° away. It skips completed or unrewarded targets. Side walls, ceilings, furniture sides and surfaces under objects can survive that stopping condition. It also reprojects old views without a historical occlusion test. The old pilot could separately stop after trying every leg or failing to find a route. The new cloud stage records the terminal reason and the missing areas.

## Reproduce

Run `apps/ios/Modules/DroneExplore/Offline/compare.sh --filter residualBySurface` in the shared compile slot for the offline table. In a provisioned cloud CPU checkout with F's Python environment, the following builds once and runs all eight layouts at full battery, original mode 1 and baseline/revised mode 2 for perfect parts, baseline/revised mode 2 for real parts.

```sh
bash apps/ios/Modules/DroneExplore/Offline/cloud.sh out/room4-full room4
```

For each output directory `report.py` writes the time and episode ledgers, and `evidence.py` writes the exposure, surface and file ledgers. The local pair used two builds at the refs above. The baseline flag on the combined build selects the previous room behaviour with its 10 cm/s hold. [File IDs](room-witnesses/file.csv) refer to delivered captures within each arm, version and layout. The recorded score never feeds back into flight.
