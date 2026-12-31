# Room bench

This harness uses explicitly simulated local rooms. Run `uv sync --locked` here on Linux x86-64
with Python 3.12. The harness expects bubblewrap, Mesa EGL, the same Blender installation as
`tools/live/agent/workspace.py`, and cached AlexNet weights in
`~/.cache/torch/hub/checkpoints/alexnet-owt-7be5be79.pth`. Scoring refuses missing weights.

## Preparing a session

Call `room_bench.inputs.prepare(source, dest, route)` with paths and route `"A"` or `"C"`.
Use a new destination directory. A simulated `room.json` has `"simulated": true` and a
`frames` array. Each entry has a unique string `id`, relative `image` and `depth` paths,
camera-to-world `pose` in kit order, and pixel `fx`, `fy`, `cx`, `cy`. Use JPEG and either
16-bit grayscale PNG or little-endian uint16 raw with frame fields `depthWidth` and
`depthHeight`. Depth is axial millimetres with zero missing. The scan is `scan.glb` in metres,
+Y up. C also requires `drafts/*.glb` unless `without_drafts=True` selects the ablation.

The input format has no packed live keyframe. The split applies the kit rule to each listed
JPEG's stored bytes. Both sides must have frames. The judge starts with
`scan.glb` and compares each valid proposal to its best version so far.

## Builder boundary

Enter `room_bench.judging.judging(job.judge)` on the host to start a private scorer.
Pass its socket and a command to `room_bench.sandbox.command(job, socket, argv)`.
Run the resulting argv with an empty environment. The builder sees read-only `/training`,
a writable `/room`, temporary storage and the tool runtime. For the runner only, the
optional `https_socket` from `room_bench.egress.proxy()` enables CONNECT to
`api.anthropic.com:443` with matching TLS SNI. Keep that async context's event loop running.

- `check [model.glb] [--out NEW_DIRECTORY]` writes training photo/render pairs and prints
  average PSNR, AlexNet LPIPS and depth MAE. The defaults are `room.glb` and `checks`.
- `propose [model.glb]` sends the file bytes and reports aggregate scores, the decision and
  up to three worst world-space regions. Only the judge keeps the accepted versions.

Use `room_bench.model.Model(meshes, rows).encode()` for world-space trimesh meshes keyed by
node name. Each object row needs `name`, `class`, `movable`, `material`, `massKg` and
`collision`. Set `massSource` to `measured` only when known. It defaults to `estimated`.
Use one static object of class `shell`. Collision is `static` or a list of names of convex
child meshes, which are omitted from scoring. Use one triangle primitive per named mesh
and embed textures. The host's `write_room` validates and preserves the selected GLB
bytes and writes the matching JSON report to a new directory.

Run `uv run pytest -q -s` to print fixture measurements. The two namespace tests require
a host that permits bubblewrap to create unprivileged namespaces.

## Headless rendering

On Ubuntu x86-64, the sandbox gives glcontext absolute paths to the versioned GL and EGL
libraries. Its read-only system runtime includes the Mesa DRI drivers and the GLVND Mesa
vendor file. No host home directory, full `/usr` tree or sysfs is mounted. When available,
only the accessible Intel render node under `/dev/dri` is passed through and remounted
read-only. Without it, the sandbox requests Mesa software rendering.

## Route C fitting

Run `fit NAME [--model room.glb] [--out fit.glb] [--scale]` in the builder. A draft can
lack final metadata. Include surrounding objects and the shell in the same GLB for
occlusion masking. The target must be a unique named mesh. The command applies a local
rigid correction in scan coordinates, optionally with uniform scaling about the object's
bounding-box center. It preserves the source buffers and moves collision children with
the parent.

The solver masks depth explained by the surrounding model, then uses robust
point-to-plane ICP. One in five depth pixels is reserved before normal estimation.
The candidate must reduce median point-to-mesh distance on these same reserved pixels.
It must also exceed the scatter of the candidate distances (1.4826 × median absolute
deviation), or improve at least a quarter of the pixels by more than twice that scatter.
This second check allows a shift parallel to a large face to improve smaller faces.
Both checks are heuristics. Shared camera bias can still make a wrong pose score better.
Otherwise the new file contains the original bytes. `frozen` identifies unobserved
translations and rotations in scan axes. `observed` estimates the fraction of surface
area seen in each of six directions, grouped by the dominant component of the outward
normal. These are sampled estimates on the returned mesh.

Choose a new output name for each call. The command prints JSON and appends training
scores and the decision to `tools.jsonl`. A refused edit leaves the model untouched.
When the input or scoring is unusable, the log records the error with null scores.

## Route C painting

Run `paint NAME [--model room.glb] [--out paint.glb]` on a fitted draft. Include the
shell and surrounding objects for occlusion tests. The target must be a unique, rigid
triangle mesh with outward-facing normals. The command creates a 512 × 512 UV atlas
with xatlas. It preserves the fitted transform, other nodes and collision children.
It uses the same exclusive output and scored `tools.jsonl` path as `fit`.

For each texel the tool checks all four RGB interpolation pixels against the scene
z-buffer, rejects back faces and angles over 60° from the normal, and requires the
measured depth to agree within 15 mm of the surface plane. It estimates local focus
from edge sharpness at two scales. Flat regions borrow the nearest informative patch
on the visible object. A view with no focus evidence contributes nothing.

Overlapping texels determine relative brightness gains. Disconnected view groups
keep separate brightness references. The blend favors front-on views with higher
projected resolution. Missing texels borrow colour from nearby observed points in
3D, with a preference for similar normals.

The JSON result reports the fraction `unseen` among surface texels, excluding atlas
padding. The object node's `extras.unseen` records the share, surface texel count
and index of an embedded grayscale PNG named `unseen`. White marks inferred colour.
To read the mask as PNG bytes, call `room_bench.paint.unseen(data, name)` with the
output GLB bytes and object name.

### Simulated examples

The figures reproduce the original clean-depth examples with exact poses. They show
the fitted and baked GLBs from additional viewpoints on a neutral floor. The magenta
overlay comes from the crate GLB's embedded mask. The unseen shares, 38.6% for the
crate and 51.6% for the table, include faces hidden in these pictures.
The tests generate eight source JPEGs per object with varying exposure and score
two different camera positions generated after baking. They use the live simulator's
camera and geometry with patterns defined in `tests/paint_scene.py`. Scored tests
apply the noisy acquisition model below to fit, source and evaluation views.
Regenerate the figures from this directory with
`PYTHONPATH=tests:. heavy uv run python tests/paint_scene.py`.

![Simulated fitted and painted travel chest](figures/simulated-crate.png)
![Magenta marks filled texels on the same simulated crate](figures/simulated-crate-unseen.png)
![Simulated fitted and painted table](figures/simulated-table.png)

## Route C overlaps and physics

Both commands take `--model room.glb` and write a new file with before and after
training scores in `tools.jsonl`. Use named, closed solids for objects and one static
shell. Include all object metadata listed above. Drafts may omit `collision` until
physics generates it. For that case use `Model(...).encode(draft=True)`.

- `overlaps [--fix] [--out overlaps.glb]` reports each named pair deeper than 5 mm
  with its maximum convex penetration. The default copies the original file.
  A repair minimizes summed squared translations along the current separating
  planes, sharing motion between movable objects. It refuses fixed pairs,
  penetrations or total shifts over 5 cm, conflicting constraints and corrections
  that leave or create overlaps. It checks each moved object's visible depth rays
  whose predicted depth changes by at least half the shift. Median absolute
  error can increase by at most one scaled MAD of the signed per-frame residuals,
  using the smaller spread before and after. Insufficient evidence vetoes the edit.
- `physics [--out physics.glb]` builds collision children and tests gravity in
  MuJoCo for 3 s at 2 ms per step. `movedMm` and `tippedDeg` are peak displacement
  of the centre of mass and peak tilt of the initial vertical. Stability requires
  both under 10 mm and 2°. Final upward contact forces identify supports. The
  overlap report uses the same 5 mm threshold at the final simulation state.
  The output GLB preserves the submitted visual poses, materials and unseen masks.

Both commands use the visible meshes to rebuild solids with `tools/sim/worldops_sim/scene.py`.
Already convex pieces stay separate. Concave objects use CoACD. Open shell surfaces
use the simulator's planes and tiles. Penetration is measured on these approximate
solids. The simulator divides each supplied mass equally among its parts and uses
material friction. Cameras supply training scores and the repair veto. Gravity
acts on the submitted geometry independently of camera observations.

## Noisy simulated tests

Run `heavy uv run pytest -q -s tests/test_fit_hard.py tests/test_paint.py tests/test_dynamics.py`.
The earlier clean registration tests remain in `tests/test_fit.py`. The noisy fixtures
render at the true camera pose, apply `sim.lidar.returns` including holes and mixed
returns, and perturb each reported camera by 10 mm and 0.5° in independent random
directions. Each hard fit case uses 20 starts, with pose seeds 4100–4119 and
measurement seeds 5100–5119. Ten starts are close (1–20 mm and 0.1–2°) and ten
are farther away (50–100 mm and 5–10°). The three cases share the same start poses.

The second case widens the draft by 5%, rounds its edges and adds a thin handle.
The third adds a touching cabinet and displaces the modelled floor and wall by
15 and 20 mm. Each trial measures the serialized transform at the true object
centre and the full 3D rotation error. The tests print both the original median-only
decision and the guarded decision for the same candidate. Unchanged starts count
in all statistics. Any increase in either true error counts as a regression.
