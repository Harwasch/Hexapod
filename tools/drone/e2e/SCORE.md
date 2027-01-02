# Simulated home coverage

**Simulated DroneTracker · position easier than real**

**The extended tour covered 99.23% of the reachable start-room surface
and 99.44% of the home at home:3.** This is the truth-assisted ceiling E.
The guarded route still has to earn its coverage with the measured map.

## What reachable-v1 counts

The [frozen rules](README.md#simulated-static-homes--reachable-v1-frozen)
were committed at `f093e8f32` before comparing flights. Imagine placing
the camera anywhere the drone could legally get to from launch. Use the
true walls, furniture, floor, ceiling and confirmed boundary, with the
drone body plus 8 cm of clearance. A closed door can cut off an entire
room. The drone's map, battery, route and success play no part in this test.

A target counts only if two clear views at least 15° apart and at least
35 cm away qualify under the scorer's angle and detail rules. A point
inside a solid never counts. The 3D score weights exposed surfaces by
area, including walls, ceiling and furniture. Coarse and close count
horizontal cells at 10 and 2.5 mm per pixel. The room restricts targets
to the starting room. The pilot can use any legal camera position in the
confirmed home. The numerator credits qualifying pairs in actual 4 Hz
exposures. Planned views are scored separately.

Legacy 3D uses the original 40 cm lattice. Room legacy 3D is the same
mask clipped to the room, newly tabulated. Legacy horizontal coverage
includes embedded cells. At home:3 that leaves 426 of 540 possible cells
in the home and 330 of 330 in the room.

## Five saved folders

Paths are relative to `~/.cache/drone-scan/out/f`. Each entry is
**legacy / reachable-v1**, in percent. The last three pilots predate exit
recording. Treat them as replay diagnostics. The first guided fixture
stayed grounded. The 4 s control and the 120 s D flight ended at cutoff.

| Folder | Room 3D | Home 3D | Room coarse | Home coarse | Room close | Home close |
|---|---|---|---|---|---|---|
| ceiling/extended3/home-3 · E | 99.33 / 99.23 | 99.51 / 99.44 | 99.39 / 99.39 | 78.52 / 99.53 | 98.48 / 98.48 | 77.04 / 97.65 |
| ceiling/guided-smoke/home-1 · dark, original fixture | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| ceiling/all/home-3 · D | 26.34 / 26.31 | 19.28 / 19.26 | 36.36 / 36.36 | 22.22 / 28.17 | 21.21 / 21.21 | 12.96 / 16.43 |
| ceiling/tour/home-3 · E, 19 views | 40.00 / 39.96 | 39.32 / 39.29 | 98.48 / 98.48 | 77.04 / 97.65 | 91.21 / 91.21 | 72.41 / 91.78 |
| people/previous/home-5 · control | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |

The [69-view plan](CEILING-SMOKE.md) projected 99.08% room and 99.32%
home 3D on v1. The flight at `cdd8a4052` included 902 scored exposures
between and at all 69 stops. It travelled 97.74 m and landed at 232 s,
1.38 cm from launch with 66% left, no skips and no contact.

**Proven unreachable / unresolved**, in percent of all targets. Search
stops at 1 cm. Unresolved targets have neither a proven pair nor a proof
of impossibility. They enter neither category. Coarse and close agreed
on the excluded shares in these five folders.

| Geometry | Room 3D | Home 3D | Room coarse and close | Home coarse and close |
|---|---|---|---|---|
| Home 3, all three flights | 5.33 / 0 | 3.96 / 0 | 0 / 0 | 21.11 / 0 |
| Home 1, original dark fixture | 5.39 / 0.0291 | 4.08 / 0.0220 | 0 / 0 | 21.11 / 0 |
| Home 5 | 5.44 / 0.0291 | 4.12 / 0.0221 | 0 / 0 | 25.00 / 0 |

The supplied cloud reference for E across `homes:1-8` is 98–100% of the
start room in every plan, 90.6% of the home, 139–287 s, 61–80% left
and no contact. Keep that eight-plan comparison separate from `home:3`.

## Rescore the cloud archives

From the repository root on Linux with Swift 6.2 and the recorded Git
refs, set BEFORE and AFTER to the two 32-flight roots and CEILING to
the matrix root. No pilot runs.

```sh
python3 tools/drone/e2e/rescore.py "$BEFORE" "$AFTER" --expect 64 --jobs 4
python3 tools/drone/e2e/rescore.py "$CEILING" --jobs 4
```

Read `reachable-v1.md` per root and `reachable-v1.json` per battery.
Keep the parent refs, site, outcome and exact score poses or complete
ticks with optical pitch. Reconstructed yaw is checked against recorded
exposure rotations. Missing evidence, a known crash or a legacy mismatch
marks the folder unscored and returns failure. Unrecorded exits are labelled.

## Guarded route with thin objects

Only the order and target poses come from E. The normal tracker, measured
map, return budget and guard decide how far the flight gets. Clean keeps
the original furniture. Dark and wall use the same seeded 3 cm pole,
3.5 cm leg and 2 cm hanging cord, coloured dark or like the wall.
Each touches the nominal 8 cm margin while clearing the body and staying
outside a launch column with 1.4 m half-width.

The original 50 cm exclusion left a cord inside the guard's lift check.
After moving the fixtures, the clean and dark 24 s home 1 checks both
launched. Clean skipped its first stop. Dark reported `noWayHome` and
never got closer than 1.25 m to the pole. Neither reached a viewpoint.
The 29 issued dark sweeps establish no close-pass performance.

Set OUT to a fresh directory. Inspect `route.json` for nominal encounters
and `thin-clearance.md` for actual gaps and approved sweeps.

```sh
failed=0
for mode in clean dark wall; do
  python3 tools/drone/e2e/batch.py "$OUT/route-$mode" home:1-8 --tour-route "$mode" \
    --guard 1d917cd54 --tracker 165ab6ec4 --explorer f66b93ba7 --simulator f302b3e0a \
    --ground 829b2b1cb --land-person none --walls own --readings realistic --jobs 4 || failed=1
done
test "$failed" = 0
```

### Reusing a reachable-v1 mask

Live batteries and replay keep a `reachable-v1-<hash>.mask` beside the result.
The hash covers the version, actual plan and confirmed flight boundary, launch,
drone profile including the lens, and the ordered solids including thin objects.
Changing a flight path, arm or wall colour cannot change which cells qualify.
A mask stores paired, impossible and unresolved decisions in fixed tile order.
Replay checks the full inputs, status count and checksum, then runs the original
exposure, area and blur calculations afresh.

Replay shares masks across all folders under the first root's `.reachable-v1`
directory. For separate commands use the same `--cache DIR` or use `--no-cache`
for a direct comparison. Live batches share the parent of the arm directories
by default. Set `SORTIE_MASK_CACHE` to share across separate batches. Concurrent
jobs lock only their own key. Run `bash tools/drone/e2e/check_replay.sh` under
the build gate to compile a clean Git export and compare homes 1 and 4 with
the cache off, empty, warm, shared and locally damaged.

### Planner folders

The offline planner confirms the starting room. With that scope and either
the planner depth ref `D` or a `ROOM_SCORE` log, replay checks the recorded
legacy surface against the same room-clipped patch centres as the planner.
It still checks both horizontal scores for both scopes. Both v1 columns use
legal camera positions inside the confirmed room. The home column includes
targets seen through the doorway. For planner archives missing those markers,
add `--legacy-room` only on a separate invocation for those folders. The
Markdown row and JSON `legacySurfaceScope` name automatic or explicit selection.
A mismatch still fails. Ordinary home flights retain their whole-home check.

### Why two plans took minutes per battery

The expensive work was deciding whether **any two directions** separated
by 15° exist. Behind the closed door in homes:3, different pieces of the
frame and door block the corners of a camera region. The single-blocker
test cannot discard that region as a whole. In homes:7 the rows of boxes
leave 4 cm gaps. Many rays survive refinement but point nearly the same
way. The old loop compared each unsuccessful candidate with every earlier
direction. Profiling both searches counted nearly 60 billion such comparisons
on one back-wall patch in plan 3 and over 1.1 trillion on one patch in plan 7.

The [direction index](Sources/Sortie/LegalViews.swift) from the room planner
bounds the smallest possible dot product in each group using the lowest
component products and the same sum. A group can be skipped only when even
that minimum exceeds the cutoff. Leaves use the original comparison. All
targets, regions, witnesses and the 1 cm unresolved cutoff stay in place.

On a clean Linux export of `4a75d8a07`, two simulated exposures per plan,
the profiled cold runs finished in 249.33 s for homes:3 and 92.59 s for
homes:7. They retained 5.1001 and 0.3670 m² of unresolved home surface
respectively. These are local replay times, including legacy evaluation.
Homes 1 and 4 matched the original `d0a071b72` scorer byte for byte.
Cached runs took 0.15 and 0.07 s respectively. Replaying saved planner
flights on homes 1 and 5 also reproduced their recorded room surfaces.

For clipped rooms with grazing rays the direction tree now splits a fixed
cube in cyclic axis order (room planner `bc56ed1bd`). It bounds the dot product
using the maximum squared separation and the minimum squared norm. A rounding
guard only prevents pruning. The inclusive test at leaves is unchanged.
Replay limits each mask to 600 seconds, including waiting on its cache key.
Set `--plan-timeout SECONDS` (live runs use `SORTIE_MASK_SECONDS`). A timeout
reports layout, seed and current stage or patch coordinates, exits the worker
with 124 and leaves no partial mask. The other folders continue.

### Clipped planner replay on homes 2 and 6

Clean export `ca0e617c4`, two identical synthetic exposures per comparison,
confirmed starting room only. Home 2 completed in 11.844 s without a cache
and 11.957 s creating one. Home 6 took 55.661 and 53.874 s. Each pair of
outputs was byte-identical. Run `bash tools/drone/e2e/check_replay.sh --clipped`
under the build gate to exercise both plans plus cache reuse and repair.

The previous index from `4a75d8a07` timed out at 90 s on both clipped plans.
It reported the upward face at (1.888, 0.850, −5.226) on plan 2 and the
ceiling at (−2.440, 2.594, −5.134) on plan 6. Views of these far-room patches
are tightly constrained by the doorway. The prior index split each group
based on the first 64 samples, allowing a sorted sweep to crowd a single
leaf. Fixed spatial splits and the tighter lower bound avoid that scan.

The old-index clipped controls that completed (1 and 4) matched byte for
byte. The linear search from `6359b1220` used the whole home. Its answers
on 2 and 6 matched byte for byte under that same permission. Its quick
completion does not establish a reference value for the room-only case.

## Why homes:4 ends at 207 s in A and A1

Both simulated runs ended at **206.50 s** (rounded to 207 s) with 71% battery,
12.86 cm from launch, no contact and zero completed station visits. The
requested limit was 750 s. The final command came from the guard after
camera tracking failed during the explorer's third return attempt.

| Arm | Room 3D | Home 3D | Room coarse | Home coarse | Room close | Home close |
|---|---|---|---|---|---|---|
| A, map | 4.12 / 4.11 | 4.12 / 4.11 | 13.93 / 13.93 | 13.93 / 13.93 | 12.69 / 12.69 | 12.69 / 12.69 |
| A1, distance | 4.12 / 4.11 | 4.12 / 4.11 | 13.93 / 13.93 | 13.93 / 13.93 | 12.69 / 12.69 | 12.69 / 12.69 |

Values are legacy / reachable-v1 percentages. For comparison, the supplied
eight-plan E reference reached 98–100% room 3D and averaged 90.6% home 3D.

The pilot at `2d7aa1cd4` recorded 4,126 consecutive ticks per arm. Comparing
the parsed objects left only the arm label and two map diagnostics (`search`
and `shaft`) different. All positions, poses, confidence values, wishes,
guard actions and timestamps agreed. A supplies dense truth depth. A1 places
true ranges using the estimated camera. Both retain the same camera tracker.

- Explorer `f66b93ba7`, `PositionLimits.swift:7–13` and
  `Explorer.swift:969–975,1061–1084`. Approach requires confidence at least
  0.75 and a position bound of at most 20 cm. Recovery started at 40.40 s.
  At 42.00 s the explorer was waiting for an approach fix. At 45.00 s,
  confidence 0.74876 still missed the threshold and the explorer set
  `returnReason` to `weak fix`.
- `Explorer.swift:360–409,1102–1108` and `PadPass.swift:26–38`. Final pad
  inspections ran from 58.10 to 72.15 s and, after another weak fix at
  140.10 s (confidence 0.644), from 144.95 to 159.00 s. Each reached the
  14 s inspection deadline without proving a fresh landing shaft. With
  budget left, the explorer called `anotherView` and resumed.
- At 197.70 s the explorer returned again with confidence 0.586.
  Last usable lock was at 198.05 s. All 107 ticks from 198.10 through
  203.40 s have zero confidence, a hover request and guard reason `stale`.
  The guard reported an unverified landing site. At tick 3963 (198.40 s)
  its hold proof had expired. Five seconds later, on tick 4063, it sent
  LAND. See guard `1d917cd54`, `FlightGuard.swift:603–610,643–658,1440–1481`
  for camera interruption and the five-second grace period.
  The aircraft was grounded at 206.45 s and the final tick was 206.50 s.

To reproduce both comparisons on the same simulated inputs, use separate
folders and compare `homes-4/ticks.jsonl` after removing just the three
fields above. Both `exit` files must start with zero.

```sh
for arm in map distance; do
  python3 tools/drone/e2e/batch.py "$OUT/plan4/$arm" homes:4 --ceiling "$arm" \
    --guard 1d917cd54 --tracker 165ab6ec4 --explorer f66b93ba7 --simulator f302b3e0a \
    --ground 829b2b1cb --land-person none --walls own --readings realistic --seconds 750 --jobs 1
done
```

## Start-room replay comparison

Clean exports of `ca0e617c4` and `113eb37e6`, pinned simulated homes 1–8,
empty caches, deterministic Swift hashing and two fixed pictures per room.
Times are elapsed seconds for a cold replay including the mask, excluding
the release build. Up to four replays ran at once. The last column counts
the retained bytes, one status per exposed face and two per floor cell.

| Home | Earlier s | Room only s | Equal in-room status bytes |
|---|---:|---:|---:|
| 1 | 0.978 | 0.712 | 4478 |
| 2 | 22.737 | 0.586 | 4957 |
| 3 | 48.763 | 0.589 | 3454 |
| 4 | 0.424 | 0.406 | 4539 |
| 5 | 1.370 | 0.284 | 3723 |
| 6 | 68.141 | 0.284 | 4525 |
| 7 | 24.729 | 16.397 | 4013 |
| 8 | 0.438 | 0.491 | 4014 |

All **33,703 in-room statuses** agreed byte for byte. The original index
also finished all eight here. The room-only shortcut avoids its remaining
far-room work, including grazing rays on homes 2 and 6 and attempts through
the closed doorway on 3. Home 7 has no second room to skip. Keep the exact
direction index for the targets that still require a search.

Both replays agreed exactly on every denominator, unresolved weight,
legacy result, coarse and close score. In rooms 1, 2, 5 and 6 the final
3D seen area and fraction differ in the last floating-point digits.
Removing other-room patches changes the order of summation of the remaining
patches after observation. The largest difference was 7.30 × 10⁻¹³ percentage
points or less. Raw score JSON across those revisions is therefore **not
byte-identical**. No tolerance or scoring rule was changed. Within the new
revision, uncached, cached, shared and repaired-cache JSON matched exactly
for all eight rooms and whole homes 1 and 4. Repeat that check with
`bash tools/drone/e2e/check_replay.sh --clipped` through the build queue.
