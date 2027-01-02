# Offline replay of approved recordings

Run locally in this worktree with the prepared real-gate Python environment, Swift, compile queue and isolated CPU COLMAP installation. The commands fetch nothing. Use a fresh private directory outside the inputs for each invocation. Give the exact input, never a parent library. Keep the movie and the private directory on local storage.

```sh
tools/drone/real/own RECORDING --private DIR
tools/drone/real/own RECORDING --private DIR --poses POSES
tools/drone/real/film VIDEO --private DIR
tools/drone/real/own --list --private DIR
```

Both entry points run through `~/.cache/drone-scan/bin/compile` once. Allow for queue time separately. They compose the same trusted local tracker `e24edbfc2` and distances `b0046a143` as the [TUM gate](README.md) in scratch space. The input is passed to the queued job over stdin. The Swift process gets only scan keys, calibration, flight luma, clocks and the selected motion packets. The optional refined poses and held-out depth stay in the scorer.

- Only stdout is for sharing. It contains one JSON object with fixed measurement labels. Values are counts, percentages, centimetres and degrees. Empty samples give empty arrays or null. All quantile arrays are p50, p68, p95, p99 and maximum in that order. Count flags use 1 for yes. No input labels, image identifiers, locations or error messages are copied out. Keep the private directory local.
- Exit 0 requires all eight app runs to pass. Exit 1 gives measured failures or an unqualified film. Exit 2 means the named stage failed, including invalid input, unavailable isolation, low disk or a timeout. Do not accept a partial or empty report.
- The private directory must be new or empty, owned by you, with an existing parent. The command sets 0700 and the file creation mask to 077. During execution `.replay` holds the build, anonymous replay streams and temporary reference data including images. It is removed on ordinary exit, including handled failures. Only `own` leaves a local numeric `counts.csv`. The list command prints relative files for either mode, including scratch after a hard interruption. Wait for all jobs to stop before removing the dedicated directory.
- COLMAP runs in a networkless bubblewrap namespace with a cleared environment. The desktop route mounts the preinstalled comparison libraries, worker scripts, system libraries and the specific comparison scratch directory. If direct namespaces are disabled, use a fresh directory beneath `~/.cache/drone-scan/jail-out/codex-feat-drone-real/` for the existing jail service. This service also mounts the worktree read-only and the shared comparison output tree. Use a trusted local machine. There is no unsandboxed fallback.
- Use QuickTime or MP4, at most 190 seconds and 7,200 pictures. The app path expects increasing timestamps starting at zero. It checks decoded presentation times within 5 ms and exact frame count and dimensions. It opens only `frames.jsonl`, `rgb.mov` and exact numbered depth and confidence sidecars referenced by the selected rows. It never enumerates the input, reads session or location files, or follows a sidecar symlink. Manifests and capture summaries are unnecessary. Raw float16/float32 and HXDP v1 byte-shuffled float32 with raw DEFLATE are supported, with raw or HXDP byte confidence.

## Geometry and evidence

[ScanRecordingWorker](../../../apps/ios/App/Support/ScanRecordingWorker.swift) indexes the SIMD columns inside a loop over rows. Both matrices on disk are row-major. [CaptureFrame](../../../apps/ios/Modules/Capture/Sources/Capture/Bundle.swift) defines the unrotated pixel basis and camera-to-world transform. Disable automatic movie rotation on this path. Select the nearest quarter turn from gravity at the first usable scan key, apply it to the sensor and camera basis, centre-crop to landscape and transform pixel centres with the half-pixel convention. Per-picture intrinsics remap into the fixed scan lens. Preserve actual handheld pitch and residual roll. This assumes one device orientation during the take. For film, honour the movie display transform.

`before_deg`, `after_deg` and `lost_deg` give horizontal and vertical fields of view. Portrait 9:16 to 16:9 keeps all the width and 31.64% of the height. `drone_deg` is the [Neo 2 adapter](../../../apps/ios/Modules/DroneKit/Sources/DroneKit/Neo2/Neo2Drone.swift) proxy (normalised focal lengths 0.55 and 0.98), about 84.5° by 54.1°. No missing field is synthesised. A crop cannot establish physical aircraft calibration, shutter timing, actual latency or vibration.

`refined=0` uses normal ARKit poses. Missing or limited tracking cannot seed a key or support pose scores or helper interpolation. `refined=1` uses COLMAP `images.bin` or `images.txt` plus a positive metres-per-model-unit multiplier in `scale.txt` or the `metres_per_unit` field of `scale.json`. Supply world-to-camera poses in **original sensor orientation**, named by zero-based picture index such as `frame_00000000.png` or `00000000.jpg`. Image names are parsed only. The first common prefix key anchors the scaled model in the scan frame. No test alignment, scale fitting or fallback to ARKit for missing refined frames. Scan keys and synthetic telemetry always use the phone path.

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

The two test modules use invented inputs and local source refs. For the full integration check choose a new folder for the invented recording and another for the perfect scaled sensor model.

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

Allow queue time separately. Active times including a fresh build were about 4 min 17 s for the short app run, 7 min 26 s for the minute with bounded matching, and 82 s for the short film. The minute worker and its largest local child peaked at about 590 and 783 MiB RSS respectively. The short command peaks were about 537 MiB each. These per-process measurements omit the separate jail service. Allow up to the 9 GiB queue limit on the desktop and keep at least 2 GB for scratch above the disk floor. Longer runs are workload dependent. The command fails closed after 1,750 seconds of execution. A three-minute run has not been timed.
