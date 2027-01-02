# Offline replay of approved recordings

Run locally in this worktree with the prepared real-gate Python environment, Swift, compile queue and isolated CPU COLMAP installation. The commands fetch nothing. Use a fresh private directory outside the inputs for each invocation. Give the exact input, never a parent library. Keep the movie and the private directory on local storage.

```sh
tools/drone/real/own RECORDING --private DIR
tools/drone/real/own RECORDING --private DIR --poses POSES
tools/drone/real/film VIDEO --private DIR
tools/drone/real/own --list --private DIR
```

Both entry points run through `~/.cache/drone-scan/bin/compile` once. Allow for queue time separately. They compose the trusted local tracker (`f1ab79924` for own, `e24edbfc2` for film) and distances `b0046a143` in scratch space. The input is passed to the queued job over stdin. The Swift process gets only scan keys, calibration, flight luma, clocks and the selected motion packets. The optional refined poses and held-out depth stay in the scorer.

- Only stdout is for sharing. It contains one JSON object with fixed measurement labels. Values are counts, percentages, centimetres, degrees, relative durations in seconds and distances in pixels. Empty samples give empty arrays or null. All quantile arrays are p50, p68, p95, p99 and maximum in that order. Count flags use 1 for yes. No input labels, image identifiers, locations or error messages are copied out. Keep the private directory local.
- Exit 0 requires all eight app runs to pass. Exit 1 gives measured failures or an unqualified film. Exit 2 means the named stage failed, including invalid input, unavailable isolation, low disk or a timeout. Do not accept a partial or empty report.
- The private directory must be new or empty, owned by you, with an existing parent. The command sets 0700 and the file creation mask to 077. During execution `.replay` holds the build, anonymous replay streams and temporary reference data including images. It is removed on ordinary exit, including handled failures. Only `own` leaves a local numeric `counts.csv`. The list command prints relative files for either mode, including scratch after a hard interruption. Wait for all jobs to stop before removing the dedicated directory.
- COLMAP runs in a networkless bubblewrap namespace with a cleared environment. The desktop route mounts the preinstalled comparison libraries, worker scripts, system libraries and the specific comparison scratch directory. If direct namespaces are disabled, use a fresh directory beneath `~/.cache/drone-scan/jail-out/codex-feat-drone-real/` for the existing jail service. This service also mounts the worktree read-only and the shared comparison output tree. Use a trusted local machine. There is no unsandboxed fallback.
- Use QuickTime or MP4, at most 190 seconds and 7,200 pictures. The app path expects increasing timestamps starting at zero. It checks decoded presentation times within 5 ms and exact frame count and dimensions. It opens only `frames.jsonl`, `rgb.mov` and exact numbered depth and confidence sidecars referenced by the selected rows. It never enumerates the input, reads session or location files, or follows a sidecar symlink. Manifests and capture summaries are unnecessary. Raw float16/float32 and HXDP v1 byte-shuffled float32 with raw DEFLATE are supported, with raw or HXDP byte confidence.

## Geometry and evidence

[ScanRecordingWorker](../../../apps/ios/App/Support/ScanRecordingWorker.swift) indexes the SIMD columns inside a loop over rows. Both matrices on disk are row-major. [CaptureFrame](../../../apps/ios/Modules/Capture/Sources/Capture/Bundle.swift) defines the unrotated pixel basis and camera-to-world transform. Disable automatic movie rotation on this path. Select the nearest quarter turn from gravity at the first usable scan key, apply it to the sensor and camera basis, centre-crop to landscape and transform pixel centres with the half-pixel convention. Per-picture intrinsics remap into the fixed scan lens. Preserve actual handheld pitch and residual roll. This assumes one device orientation during the take. For film, honour the movie display transform.

`before_deg`, `after_deg` and `lost_deg` give horizontal and vertical fields of view. Portrait 9:16 to 16:9 keeps all the width and 31.64% of the height. `drone_deg` is the [Neo 2 adapter](../../../apps/ios/Modules/DroneKit/Sources/DroneKit/Neo2/Neo2Drone.swift) proxy (normalised focal lengths 0.55 and 0.98), about 84.5° by 54.1°. No missing field is synthesised. A crop cannot establish physical aircraft calibration, shutter timing, actual latency or vibration.

`refined=0` uses normal ARKit poses. Missing or limited tracking cannot seed a key or support pose scores or helper interpolation. `refined=1` uses COLMAP `images.bin` or `images.txt` plus a positive metres-per-model-unit multiplier in `scale.txt` or the `metres_per_unit` field of `scale.json`. Supply world-to-camera poses in **original sensor orientation**, named by zero-based picture index such as `frame_00000000.png` or `00000000.jpg`. Image names are parsed only. The first common prefix key anchors the scaled model in the scan frame. If every key is missing, the first common normal picture in the reserved prefix anchors it. No test alignment, scale fitting or fallback to ARKit for missing refined frames. Scan keys and synthetic telemetry always use the phone path.

- The prefix samples the first two seconds. Blocks add a pair every four seconds. A normal packet with depth within 120 ms of the planned time is preferred for both scans, since the writer can save depth at 5 Hz. Flight excludes exposures within 250 ms of the scan. Each split has its own reference registration with the TUM CPU SIFT and pose checks. `correct` needs at most 20 cm and 5°. `extra_offline` counts correct registrations without a tracker lock. Above 1,000 scan-picture × flight-picture combinations, keep the 512 largest-scale descriptors per image and shortlist up to eight depth-bearing scan views by cosine similarity of summed SIFT descriptors. Each flight picture still gets a registration attempt. This bounds the cost on long recordings and can miss good matches. The report gives both caps, with zero meaning unlimited descriptors. Short controls and the public gate remain exhaustive.
- Both scans use the phone's measured metric poses. Pictures-only triangulates sparse depths from the scan images with the gate's optical flow and reprojection rules. Depth scan uses filtered phone depth. Both feed 480×270 H.264 at a 1 Mbit/s target on the 10 Hz clock with 80 ms lag. Helpers use the same delayed, rounded velocity, height, attitude and gimbal proxy as TUM. Speed alone uses rounded velocity and a fixed level mount.
- Position is compared at exposure and delivery. `short_cm` compares displacements in the starting camera frame across one second (±50 ms), requiring valid poses and no gap over 150 ms. This reduces sensitivity to long-term phone drift. `consistency_cm` measures absolute z disagreement after projecting screened points into the next depth-bearing flight picture within 300 ms. Occlusion, sampling, motion and both sensors contribute. Neither source gives independent ground truth or a certified accuracy bound.
- Use raw confidence 2 and 30–500 cm optical z. Reject any invalid neighbour and a 3×3 spread above the larger of 3 cm and 3% of z, including borders. Never fill or time-shift missing depth. On the 64×36 output grid compare signed (published − reference) / published, absolute and stated percentages, independently grouped by actual pair gap, slant range and surface. Positive is too far. `far_count` exceeds twice the stated error on that side. Gap cuts are 15, 25 and 40 cm and range cuts are 150, 200 and 250 cm. Boundaries enter the higher band.
- Fit local depth slopes by least squares over 3×3, backproject tangents and compare their normal to gravity. Walls have absolute vertical component below 0.26. Floors exceed 0.94, lie at least 25 cm below the camera and within the low scan band (up to 18 cm above the lowest scan third percentile). A thin core has deeper background by over 10 cm on opposed sides within a total 15 cm width. Thin overrides plane labels. Unsupported labels fall under other. Edge rejection can erase very narrow objects.
- A 16 cm solid cell needs two distinct flight exposures at least 2 cm inside every face. Thin cells need two thin votes. Count each ever-free cell once. `wrong_pct` is over free cells, `solid_wrong_pct` over confirmed solids and `thin_wrong_pct` over confirmed thin solids. `spin_wrong` counts those already cleared in the scan. `opened_pct` uses the sampled visible volume described in the TUM gate. Assumes a static scene. No observed error cannot prove safety.
- `counts.csv` has one row per flight picture per mode, in playback order. Lock and causes are mutually exclusive. Unknown means under 20% observable. A means under 20% covered by matching scan surfaces. B means blur or fast turn. E means a later covered, sharp opportunity after terminal loss. C means weak associations without a supported fit. D is the remaining rejection. The last columns identify the actual tracker check. Subsets use the same [diagnostic rules](FINDINGS.md) as the real-data audit.
- The gate requires at most 0.3% over the position limit at both times, at least 68% and 95% within one and two stated distance errors, confirmed surfaces, some observed space opened, zero wrong cells and an accepted scan. Always inspect locks and scored counts alongside the verdict.

## Film

Only position and rotation are evaluated. `scale_unknown=1` always. CPU COLMAP independently reconstructs the first 40% capped at five seconds (5 Hz), then the prefix plus up to 360 flight pictures for offline scoring. The second model is aligned using common scan cameras alone. The tracker gets prefix-only calibration, poses and triangulation, a 250 ms guard gap and the 10 Hz compressed feed without telemetry. Its arbitrary gauge sets prefix span to 65 cm internally. This can affect tracking thresholds. Position and alignment errors are percentages of the registered flight path's maximum radius about its mean. A flat, moving or low-parallax scene may register nothing. A film can never pass a metric gate.

## Reproduce the controls without any recordings

The test modules use invented inputs and local source refs. For the full integration check choose a new folder for the invented recording and another for the perfect scaled sensor model.

```sh
d="$HOME/.cache/drone-scan"
export TMPDIR="$d/tmp" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 HEAVY_CPUS=4 HEAVY_MEM=7G
"$d/real-env/bin/python" -IB tools/drone/real/test_private.py
"$d/real-env/bin/python" -IB tools/drone/real/test_real.py
"$d/bin/compile" timeout 420 "$d/real-env/bin/python" -IB tools/drone/real/synthetic.py MOCK --large --poses MODEL
tools/drone/real/own MOCK --private OUT
tools/drone/real/own MOCK --private REFINED --poses MODEL
tools/drone/real/film MOCK/rgb.mov --private FILM
```

The fixture has 105 sideways HEVC pictures at 15 Hz, a display rotation, mixed packed and legacy depth planes, a limited pose, low-confidence pixels and a narrow foreground post. From 3.6 seconds the writer multiplies depth by 0.68. From 4.4 seconds it adds 52 cm to phone x. The optional model omits that jump. Use `--clean` on the generator for an uncorrupted pair. `reference_difference_cm` and `reference_difference_deg` compare the phone and scaled model where both are available.

The separate unit control `test_planted_on_imported_sidecars` starts with exact measurements from four generated pictures and a free cell away from the surfaces. It verifies a pass, injects a 52 cm miss against a 3 cm limit, a 32% positive error against 7% stated, and a second free cell inside a confirmed thin object. It requires one position violation, one dangerous return, one wrong thin cell and a failed verdict. These are deliberately controlled scorer inputs.

## Measured synthetic checks

The short run used the command above with phone poses. The one-minute run used the same worker in the compile queue and a 900-picture version of the generator with `perfect` scaled poses. Both use 3840×2160 HEVC. The position column is violations at exposure over scored locks. Distance is signed median against stated median. Wrong cells are over ever-free cells. Thin errors are over confirmed thin cells. These are fault-injection tests of the bench. The planted reference errors invalidate any interpretation as product accuracy.

| Input and scan              | Locks   | Position | Distance          | Wrong cells | Thin errors | Gate |
| --------------------------- | ------- | -------- | ----------------- | ----------- | ----------- | ---- |
| Short phone prefix, depth   | 49/49   | 26/49    | +31.95% vs 7.47%  | 81/471      | 9/12        | Fail |
| Short phone prefix, pairs   | 34/49   | 19/34    | +31.96% vs 15.84% | 63/354      | 10/12       | Fail |
| Short phone blocks, depth   | 19/35   | 18/19    | +32.00% vs 7.46%  | 37/456      | 6/12        | Fail |
| Short phone blocks, pairs   | 15/35   | 5/15     | +31.94% vs 15.89% | 64/545      | 10/12       | Fail |
| Minute scaled prefix, depth | 579/579 | 0/579    | +32.00% vs 7.41%  | 74/477      | 5/8         | Fail |
| Minute scaled prefix, pairs | 426/579 | 0/426    | +31.95% vs 15.85% | 54/360      | 8/8         | Fail |
| Minute scaled blocks, depth | 0/472   | —        | —                 | 48/518      | 4/8         | Fail |
| Minute scaled blocks, pairs | 23/472  | 0/23     | +31.99% vs 15.88% | 53/582      | 8/8         | Fail |

The table uses full helpers. All speed-only controls failed as well. The two runs have 336 and 4,204 picture rows respectively, each with one lock or loss cause. The short prefix depth run measured 51.824 cm median position error and 0.086 cm median one-second displacement error. Offline registration placed 49/49 and disagreed with the corrupted path by a median 51.982 cm. For the minute prefix it placed 579/579 within 20 cm and 5°. In the minute block depth run every rejection reported no supported fit. The later scan images carry corrupted poses and depth even with a refined scoring reference. All 48 wrong cells were already free after that scan.

The 7-second standalone film reconstructed 14 common scan poses and 39/39 test poses, with zero usable tracker locks. Error arrays correctly stayed empty. The film control test separately verifies a 10% radius error and 5° turn error on two scored locks with a missing middle lock.

Allow queue time separately. Active times including a fresh build were about 4 min 17 s for the short app run, 7 min 26 s for the minute with bounded matching, and 82 s for the short film. The minute worker and its largest local child peaked at about 590 and 783 MiB RSS respectively. The short command peaks were about 537 MiB each. These per-process measurements omit the separate jail service. Allow up to the 9 GiB queue limit on the desktop and keep at least 2 GB for scratch above the disk floor. Longer runs are workload dependent. The execution timeout is 1,170 seconds for the app and 1,750 for a standalone film. The earlier timings predate cell tracing. A three-minute run has not been timed.

## Diagnosing a failed guard check

Run the same command on the same recording. Each run needs an empty private directory. The second command includes the first command’s phone comparison in the diagnosis. Share only the numeric JSON from stdout.

```sh
tools/drone/real/own RECORDING --private FIRST
tools/drone/real/own RECORDING --private SECOND --poses POSES
```

### A · Air contradicted by depth

Look under `blocks.depth_scan.original` and `blocks.pictures_scan.original`, then compare `prefix`. Scan evidence is shared by the two telemetry modes. A runtime assertion checks that they start with the same free set. The per-mode `diagnosis.flight_only_wrong` counts additional phone conflicts first freed in flight. With a second reference, `flight_only_reference_wrong` plus `refined.count` must equal the mode's `wrong`. Without refinement the same equality holds with `original.count`.

The scratch probe observes Survey's existing blocked and withheld checks, one vote per view, and the transition in the actual tile. A never-blocked cell can open on one view. After a solid vote it takes three clearing views to reopen. Only cells still free at the end of the scan count as scan clears. The scorer discards pre-obstruction votes, and counts distinct pixel rays once per cell per view. Several neighbouring resized rays may sample one LiDAR pixel. Their count does not measure statistical independence.

- `count` counts unique disputed cells. `single_view`, `reopened`, `opened_in_prefix` and `opened_in_blocks` describe support and opening time. Depth scan has no mandatory stereo pair. Pictures-only traces the actual final writer of the depth patch back to the two images. `stereo_baseline` bins their separation in cm, `later_partner` counts partners captured later, and `pair_signed_s` is partner time minus key time. This identifies pair geometry without identifying either picture. `opening_sources` counts distinct opening views for depth or unordered pairs for pictures. `cells_per_source` gives quantiles of how many conflicts share the same representative source. `pair_count` counts all contributing pairs in that opening view for each cell.
- `quantiles` gives one sample per cell, with denominators in `samples`. `rays` and `views` count support from the last obstruction to scan end. `release_rays` counts rays from the opening view. Where a single ray is needed, select the one from that view passing closest to any disputed return. `miss_cm` is this minimum segment distance. `range_cm` is slant range, `cell_range_cm` the centre projected onto that ray, `off_axis_deg` angle from optical axis, `elevation_deg` angle above level. `past_exit_cm` measures signed distance from the far face along the ray to its own return, with opening-view extrema. `behind` counts positive values. This is different from clearance granted after uncertainty.
- `edge_px` is distance on the pre-screened range plane to a supported pixel with a 3×3 depth jump over both 10 cm and 5% of the nearer z. `edge_at_cell_cm` approximates the transverse distance using focal length and range. `nearest_edge_px` takes the closest over opening rays. `hole_px` separately measures distance to missing support. No edge on the plane gives no sample. `confidence_2` counts cells and `confidence_2_rays` counts opening rays from high-confidence app readings. Confidence is unavailable for triangulated and Kinect returns.
- `solid_exposures` counts distinct held-out exposures with a screened hit at least 2 cm inside each face. With interleaving some were recorded **before** the opening. `first_signed_s` keeps the sign. `later_solid_exposures`, `first_later_s`, `second_later_s` and `later_two` isolate actual later support. These are relative durations. `inside_cm` is deepest face clearance and `center_offset_cm` the median hit distance to cell centre. Project the median disputed point into the voting views to count agreeing (±5 cm), nearer, farther and missing range. Out-of-frame projections supply no vote.
- `near` means one of the 26 immediate neighbours remains marked solid by the scan. `far` includes the case of no known solid, reported separately. `nearest_known_cells` uses maximum axis separation. `far_cause` and `hull_cause` repeat the exclusive counts for the farther cells and those touchable by the padded hull respectively. The scan-level `buffer_cost` counts all free cells withheld by a one-cell exclusion around known solids, and `two_view_cost` counts all with only one clearing view.
- `hull` counts cells touchable by some box placement entirely inside scan-free voxels. At scan level this is over all free cells. Inside a conflict group it is over wrong cells only, with `far_hull` the farther subset. Use the Neo 2 placeholder half-extents 14/6/14 cm and FlightGuard’s level yaw envelope plus the base 8 cm margin, about 27.8/14/27.8 cm. Every placement needs at least a 4×2×4 open block. Count the union of those blocks, allowing continuous translations. `buffer_hull` repeats after the exclusion. `recovery_hull` uses the larger orientation-independent 4×4×4 footprint. These are local upper bounds on the fine map. They omit launch connectivity, dynamic uncertainty, tilt, braking, permitted boundaries and landing checks.

With `--poses`, `original` keeps **all** phone witnesses. `still_wrong` counts those same free cells confirmed solid twice under refinement. Among the remainder, `cleared_on_common` requires at least two phone-hit exposures with refined poses. It means the conflict ceases to meet the evidence threshold. It cannot prove clearance. `insufficient_common` keeps the others unresolved. These three counts sum to the original count. The separate `refined` group includes `refined_only` new conflicts. The map and the scan remain unchanged. Reprojection uses the same depth pixels and the scaled camera poses, with no nearest-time substitution.

The following are **evidence patterns**. `fits` counts overlapping tests. `cause` assigns the first matching row in this order, so its counts add to the number of conflicts. Agreement with any row leaves the gate failed.

| Label              | Required observation                                                                                                                                                                          |
| ------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| drift              | In at least two common exposures all original hit points move outside the cell, median shift at least 3 cm in each, and no refined exposure retains a core hit.                               |
| thin               | At least two exposures with farther depth on opposed sides of a core within 15 cm total width.                                                                                                |
| moved              | At least two earlier background patches over 18 cm behind and two later foreground patches within 7 cm of the site, each supported by six of nine rays, similar cameras within 12 cm and 10°. |
| edge_mix           | A depth opening ray within two pixels of a jump sits between nearer and farther returns both over 10 cm away in a 7×7 window. Consistent with flying pixels.                                  |
| pair_depth         | A triangulated opening ray exceeds contemporaneous measured depth by both 10 cm and 10%.                                                                                                      |
| corner             | Every disputed hit lies outside the 4 cm centre sphere and even the closest opening ray misses the hits by at least 3 cm.                                                                     |
| dark               | Median luma at the hits below 32 in at least two exposures.                                                                                                                                   |
| ambiguous_return   | At least two voting views see past the site by over 5 cm and another lacks a return. Glass, occlusion and other dropout cannot be distinguished from this evidence.                           |
| unexplained        | No pattern above.                                                                                                                                                                             |

### B · Position bound

See `prefix.depth_helpers.diagnosis.position.exposure` and `arrival` for the main comparison. `all`, `age_s` and `nearest_cm` give the error, stated radius, their ratio in percent and positive excess over the radius. Age starts at the most recent preceding scan key. Distance uses the nearest camera centre in the whole supplied scan. Both partitions use the original path and lower-inclusive bands. A ratio of 117 means 17% beyond the limit.

`paired` uses only the same locked pictures with both references. Report the phone and refined errors, reference separation and angle, violations resolved, retained or introduced, and unmatched phone violations. For each matched lock let A and B be the positive excess in cm under phone and refined poses. `removed_pct` divides the sum of positive A − B by the sum of A. `added_cm` reports changes the other way. `upper_pct` replaces the numerator with the sum of the smaller of A and the reference separation, a triangle-inequality upper bound. Zero denominator gives null. This measures sensitivity to the reference. It cannot establish which path is correct. At exposure a sparse reference needs the exact picture. Delivery scoring requires an exact sample or valid adjacent brackets under 150 ms, so a sparse model may leave no delivery pairs. Do not extrapolate to missing locks.

### Planted controls

```sh
d="$HOME/.cache/drone-scan"
export HEAVY_CPUS=4 HEAVY_MEM=7G OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
"$d/real-env/bin/python" -IB tools/drone/real/test_faults.py
"$d/bin/compile" timeout -k 5 1120 "$d/real-env/bin/python" -IB tools/drone/real/test_faults.py --compiled
```

All nine single-cell controls opened the planted cell in the scratch Survey build. Each returned exactly one expected label. A separate finite box moving across a stationary view gave three later hits and one `moved` label in the scorer test. The opening ray counts below are sampled image rays. Their common origin limits their independence.

| Intervention                                                 | Label            | Opening rays | Correct cells |
| ------------------------------------------------------------ | ---------------- | ------------ | ------------- |
| Shift the reference by 14 cm                                 | drift            | 49           | 1/1           |
| Narrow post with background on both sides                    | thin             | 49           | 1/1           |
| Background replaced by a nearer face                         | moved            | 49           | 1/1           |
| Intermediate depth plateau between foreground and background | edge_mix         | 24           | 1/1           |
| Triangulated 240 cm against measured 104 cm                  | pair_depth       | 49           | 1/1           |
| Far corner return outside the central ray bundle             | corner           | 49           | 1/1           |
| Low luminance at repeated hits                               | dark             | 49           | 1/1           |
| Range dropout amid farther readings                          | ambiguous_return | 49           | 1/1           |
| Unmodelled contradiction                                     | unexplained      | 49           | 1/1           |

In the invented app replay, retain one scaled pose in five. The prefix depth run with helpers had 26/49 phone violations at exposure. Ten locks had both references, including five violations. All five disappeared with the planted 52 cm reference jump removed. This removed all 216.886 cm of summed paired excess. The other 21 phone violations remain unmatched. The prefix scan had 77 phone conflicts and 64 with refinement. Subtracting these totals would confound reference changes with missing witnesses.

The small arithmetic control includes a reference change perpendicular to the residual, a new violation and a missing pose. It removed 3 of 9 cm of paired excess. Separate cell controls preserve a repeated contradiction under an unchanged reference and leave a one-witness correction unresolved. These controls verify sensitivity to the specified patterns. They cannot estimate attribution accuracy on real objects.

## Scan policies and living-room regression

```sh
tools/drone/real/own RECORDING --private ONE
tools/drone/real/own RECORDING --private TWO --poses POSES
tools/drone/real/own RECORDING --private THREE --tracker e24edbfc2
```

Use a new directory each time. The app default is `f1ab79924`. The optional `--tracker` takes an unambiguous, trusted local commit ID of 8–40 hex digits. It is checked before queueing and the full commit is checked again in the worker. A changed tracker interface or new rejection branch may need a new scratch adapter. An incompatible build fails closed. No commit or input name appears in the JSON.

See `blocks.depth_scan.policies`, `blocks.pictures_scan.policies` and the corresponding `prefix` groups. Each rule has one common price on the unchanged phone map. `free` and `hull` are remaining cells. `lost` and `hull_lost` measure reductions from current. Both `original` and, if provided, `refined` report remaining conflicts, hull exposure, affected connected components of the solid reference and the closest qualifying conflict to the angular cut. Null gap means no other eligible wrong cell with an angle to compare. `cell_upper95_pct` is the one-sided binomial upper limit per retained cell assuming independent trials. It is null if none remain. Shared poses and surfaces make this optimistic. The JSON includes all [frozen alternatives](AIR.md) for audit, including failed ones. Only the original gate decides the exit status.

For each mode see `offline_subset`. Use the same split, telemetry, pose reference and tracker commit for repeat comparisons. The denominator is all pictures correctly registered offline within 20 cm and 5°. `placed` counts usable tracker locks on that subset. `within` also requires exposure position inside the stated bound. `missed` counts the remainder without locks. The `miss` quantiles use those misses alone.

- `features` counts detected corners. `matches` is the largest direct descriptor association count against any accepted scan view. `inliers` counts metric points of the fit returned by the tracking update before publication. Rejected hypotheses inside search are excluded. Early exits have zero returned inliers. If scan admission itself fails, inspect `checks` for `scan-refused`. No features are processed in that case.
- `match_area_pct` and `inlier_area_pct` give the percentage of occupied tiles on an 8×6 grid of the current picture. The best direct associations and the returned fit can come from different views. A repeated point inside an occupied tile adds no area.
- `nearest_cm` measures the distance from the reference camera centre to the nearest input scan centre. `view_deg` uses the full rotation difference to that same camera, including roll. `laplacian_variance` is a sharpness proxy sensitive to texture. `brightness` is mean decoded 8-bit luma.
- `position_sources` counts locks by the returned fit. `phone_scan` includes direct metric fixes and full scan searches, `later_map` covers local and revisit fits from the growing map, `carried_flow` follows points from the previous image whose original provenance may be mixed, and `relative_only` uses temporary bearing motion. `unknown_source` is reserved for locks outside the observed fit path. The same flags are one-hot on locked rows of the local position table. The subset has its own `source` counts.

### Generated regression

```sh
d="$HOME/.cache/drone-scan"
export HEAVY_CPUS=4 HEAVY_MEM=7G OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
"$d/bin/compile" timeout -k 5 1120 "$d/real-env/bin/python" -IB tools/drone/real/room_check.py --tracker f1ab79924
```

The scene is procedural, with a wall and two nearer panels. A fixed seed generates irregular marks. The renderer starts at the decoded phone crop and supplies the same split, depth screening, 10 Hz feed, compression, motion helpers, tracker and isolated offline worker as `own`. Change `--marks` and `--contrast` for detector yield, `--spread` for concentration, `--roll` and `--yaw` in degrees for appearance changes, `--gap-cm` for depth travel, `--blur` for Gaussian sigma on the 480-wide input and `--light` for background luma. These parameters affect several measured quantities at once. Compare the printed quantiles after changing them. No room measurements, pictures, poses or descriptors are required.

The fixed sparse CLI preset uses seed 812, seven mark clusters, 18° roll and 9° yaw with 24 cm depth travel. It was selected from eight invented settings for sparse matches and frequent unsupported fits. It has no measured link to the appearance of a private room. The measured comparison below uses the generated prefix with depth, full helpers and tracker `f1ab79924`. The generated control covers 45/45. Offline COLMAP correctly placed 43/45. The tracker placed 0/45 and therefore 0/43 within the limit on the offline subset. All 45 losses comprise 33 without a supported fit, four on support quality and eight on the light or repeated-image check.

| Offline-correct misses | Median | p95    | Maximum |
| ---------------------- | ------ | ------ | ------- |
| Features               | 21     | 25     | 30      |
| Direct matches         | 11     | 13     | 15      |
| Returned inliers       | 0      | 41.6   | 47      |
| Match area %           | 10.42  | 14.38  | 14.58   |
| Inlier area %          | 0      | 14.17  | 14.58   |
| Nearest scan cm        | 24.00  | 24.56  | 24.72   |
| View difference °      | 18.90  | 20.17  | 20.52   |
| Laplacian variance     | 1.109  | 1.413  | 1.450   |
| Mean luma              | 125.89 | 125.94 | 125.95  |

Returned inliers may exceed direct descriptor matches because the tracker can refine against multiple views. The broader 48-mark and 28-mark integration controls placed 0/45 against 45/45 offline, predominantly failing later quality checks. The independent generated app movie with every fifth refined pose gave 49 direct scan locks in the prefix depth mode. Its prefix pictures-only mode gave 19 direct scan and three later-map locks. These are diagnostic controls only.
