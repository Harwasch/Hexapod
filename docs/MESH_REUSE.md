# Higher quality for photo meshes

Apply Alembic revision `0064_mesh_reuse` before starting the API and worker. Use the same
`MESH_CACHE_TTL_DAYS` on both. The default, zero, disables reuse and expires stored data;
set 30 to turn it on.
The Modal worker stores private inputs in the capture bucket under `mesh-cache/`.
Keep that prefix out of the CDN. Only the GLBs belong in scene previews.

## What is reusable

The worker hashes the capture ID, completed objects and promised live segments (including
sizes, checksums where available and ETags), the recipe and the tool identifiers in
`mesh_cache.TOOLS`. Bump the identifiers for incompatible image or code changes. Each
group also has a content digest that covers filenames and bytes, including frame IDs,
calibration, image selection and poses. The first generation retains the undistorted
photos, image quality and visibility samples, sparse model, selected neighbours, dense
scene and cloud, depth maps, pose inputs, refined mesh and texture atlas.

The worker checks inventories and the remote verifies downloaded group hashes. The
database points at a generation only when mesh publication commits. A changed capture,
missing group or expiry at planning time selects the original full recipe. Corruption
detected after dispatch fails the attempt. Deletion clears the scan reference immediately.
The worker sweeps expired bytes on startup and daily while running, including orphaned
writes. Improvements inherit the original expiry. A cache hit downloads the photos
and surface directly on Modal. The atlas is fetched only for Focus. The original cloud,
poses and full depth maps stay in storage.

- **Sharper texture** uses 8192 px pages with both seam levelling passes. The image patch
  multiplies the [native per-face gradient and viewing angle score](https://github.com/cdcseacave/openMVS/blob/v2.3.0/libs/MVS/SceneTexture.cpp#L544-L592)
  by a bounded sharpness weight.
- **More detail** starts with ten iterations of guarded bundle adjustment. The original
  poses remain available if the fit fails quality checks. It reuses the
  [neighbour list](https://github.com/cdcseacave/openMVS/blob/v2.3.0/apps/DensifyPointCloud/DensifyPointCloud.cpp#L304-L334)
  for full-resolution depth, splits faces with supported point-to-plane error over
  1 cm and replaces their centres from measured geometry above 4 cm. RefineMesh then
  optimizes the whole surface at full resolution with small-hole closure. The whole
  surface is retextured. This preserves connectivity across face boundaries. It cannot
  reconstruct a missing component or solve a bad camera trajectory from scratch.
- **Focus area** selects 10–120 cameras by frustum and
  [visible depth samples](https://github.com/cdcseacave/openMVS/blob/v2.3.0/libs/MVS/Interface.h#L712-L742),
  remeshes the region and projects subdivided parent faces onto that surface. Displacement
  fades over a collar of 25% of the radius, capped at 50 cm. The patch shares parent
  edges and retains exterior UVs. A change over 10 micrometres in textured vertex positions
  aborts the merge before packing. A hit publishes a complete level 1 and keeps level 0.
  Old and cache-miss level 2 crops overlay the whole visit.

The thresholds and cost ranges are engineering assumptions pending real measurements.
Check the compiled image, neighbour and depth formats, BA acceptance, peak memory,
texture seams, packed GLB geometry and actual cost on representative phone data.

## Subsequent visits

`MESH_REGISTER_REVISITS=true` enables an experiment on automatic builds. For the same
device and place the worker passes the last eligible prior visit as a fixed COLMAP
reference. The pipeline saves registration evidence privately in `revisit.json`.
The previous visit stays immutable. Automatic cross-visit changes remain disabled.

Before publishing updates, validate the fit with independent stationary correspondences,
spatially distributed inliers, a robust similarity transform and held-out reprojection
and depth checks. Calibrate acceptance and scale limits on repeated visits. Transform
accepted cameras into the parent frame. Compare reprojected depths from multiple
directions, distinguish occlusions from removals and group consistent changes into
connected regions. Run the local remesh with a collar per region, check boundary
geometry and texture against unchanged views and publish only if the locked parent
generation and both scans are still current. Preserve the previous revision for rollback.

## L4 validation on one capture

Use an authenticated Modal development workspace and a local video capture with raw
LiDAR and confidence planes. A directory with one .hexcap and live/*.hexseg also works.
Choose a sphere visible in the holdouts. The example uses capture metres, one metre
forward from the origin. For just the automatic build and one cached texture pass run

```bash
cd tools/pipeline
export CAPTURE=/absolute/path/to/capture.hexcap
uv run --with modal==1.7.1 python mesh_benchmark.py smoke.json --capture "$CAPTURE" --smoke
```

For all three comparisons, the following command includes those two calls. Run it from
the same directory with CAPTURE set. Each arm gets a separate ephemeral app, zero retries,
one L4 and a 2700 second function timeout. Seven calls at the planning allowance of
$1.20 per hour give $6.30 of compute. This is a budget estimate. Image builds, startup,
storage and other charges can vary. Check workspace spend before repeating a run.

```bash
uv run --with modal==1.7.1 python mesh_benchmark.py comparison.json --capture "$CAPTURE" --focus 0 0 -1 1
```

The harness caps selection at 48 frames and removes four LiDAR views before fitting.
Each incremental arm starts from the same automatic generation. Full arms run the original
recipe with the same frame budget. The camera renders are unlit at half sensor resolution.
The table gives mean PSNR, AlexNet LPIPS, axial depth MAE in mm on overlapping reliable
pixels, depth coverage and wall minutes including remote startup and evaluation. Focus
scores use the sphere mask, with black outside the mask for LPIPS. The comparison
isolates reconstruction strategy at this size. Production runs can select more frames
and distribute stages across machines.

After the billed hours have closed, join the [Modal billing report](https://modal.com/docs/cli/latest/billing#modal-billing-report)
by app ID. Adjust the period if the run crossed a month boundary. Missing costs remain
pending. Keep the workspace billing export private.

```bash
uv run --with modal==1.7.1 modal billing report --for 'this month' --resolution h --csv > billing.csv
uv run python mesh_benchmark.py comparison.json --billing billing.csv
```
