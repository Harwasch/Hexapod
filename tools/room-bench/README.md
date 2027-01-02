# Room bench

The harness works from a local room folder. Development and tests use simulated rooms.
Run `uv sync --locked` here on Linux x86-64 with Python 3.12. The harness expects
bubblewrap, Mesa EGL, the same Blender installation as
`tools/live/agent/workspace.py`, and cached AlexNet weights in
`~/.cache/torch/hub/checkpoints/alexnet-owt-7be5be79.pth`. Scoring refuses missing weights.

## Preparing a session

Call `room_bench.inputs.prepare(source, dest, route)` with paths and route `"A"` or `"C"`.
Use a new destination directory. A room needs a `room.json` with a `frames` array.
The loader ignores any `simulated` field and omits it from staging and output.
Each entry has a unique string `id`, relative `image` and `depth` paths,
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
  Both routes score up to 12 evenly spaced training frames in manifest order,
  including the first and last. The result lists the view IDs and available count.
  The C tools use this same selection for before and after scores. Their geometry
  and paint calculations still have every training frame.
- `propose [model.glb]` sends the file bytes and reports aggregate scores, the decision and
  up to three worst world-space regions. On C and A with `--no-solid`, the judge keeps accepted versions.
  It uses all its frames at full resolution. At startup it scores the reference
  twice for the acceptance rule. The paired scores stay valid until a candidate
  wins. A winner is measured again for the next comparison.

Use `room_bench.model.Model(meshes, rows).encode()` for world-space trimesh meshes keyed by
node name. Each object row needs `name`, `class`, `movable`, `material`, `massKg` and
`collision`. Set `massSource` to `measured` only when known. It defaults to `estimated`.
Use one static object of class `shell`. Collision is `static` or a list of names of convex
child meshes, which are omitted from scoring. Embed textures and use one triangle
primitive per named mesh. Only solid mode accepts several primitives per mesh.
In solid mode, give glass or mirror panels their own named GLB material.
The host's `write_room` validates and preserves the selected GLB bytes and writes
the matching JSON report to a new directory.

Run `uv run pytest -q -s` to print fixture measurements. The namespace tests require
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
Already convex pieces stay separate. Concave objects use CoACD. The shell stays
a static triangle surface. MuJoCo uses a rigid 2D flex bound to the world so
concave spaces remain open. Shell contacts measure surface intersections. A separate pose
query checks fixed objects against the shell because the gravity solver skips
contacts between fixed bodies. The simulator divides each supplied mass equally
among its parts and uses material friction. Cameras supply training scores and the repair veto. Gravity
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

## Running a simulated build

From `tools/room-bench`, create a new input under the cache and run the routes
one at a time. These commands start real Claude Code sessions using the current
Linux user's existing login. Allow at least three minutes for a round plus launch time.

```sh
export UV_LINK_MODE=hardlink
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 LP_NUM_THREADS=1
bench=$(mktemp -d "$TMPDIR/room-bench.XXXXXX")
echo "$bench"
uv sync --locked
heavy uv run --locked python -m room_bench.simulated --large "$bench/room"
heavy ./runner --route A "$bench/room" --minutes 10 --out "$bench/runs"
heavy ./runner --route C "$bench/room" --minutes 10 --out "$bench/runs"
```

The generator uses the live simulator's floor, walls, rug and table, adds a
crate, and renders JPEGs with simulated LiDAR returns and reported poses.
The `--large` fixture has 161 upright 768 × 1024 photos with 192 × 256 depth,
a 1,004,100-triangle scan and a 1,004,004-triangle draft shell. Each GLB
includes a seeded 5760 × 4320 RGB texture and occupies about 85 MB. The fixture tests scale and camera
orientation with planar surfaces. Irregular scan topology remains untested.
Omit `--large` for the 16-frame landscape fixture.
The scan is unsegmented. C also gets a named draft with a 10 cm crate offset.
The simulator's table legs penetrate the rug by 9 mm. `--without-drafts`
selects C's optional ablation.

`./runner --route A|C ROOM_DIR` defaults to 90 minutes and creates a new private
folder under `runs/`. Use `--out` to change that parent. The launcher expects a
standalone Linux `claude` executable on PATH, a current login at
`~/.claude/.credentials.json` and the prerequisites above. The command uses
`claude -p`, `claude-opus-5-6` and high effort. Route C's optional tool list
describes what the shapes in `/training/drafts` are for when supplied. With
`--without-drafts`, C gets the same four tools and no mention
of drafts. The builder gets a frame-only manifest with local view IDs.
With drafts, `--route C --guided` adds a workflow and whole-room reminders to the
builder prompts and saves a valid `choices.jsonl` under 1 MB in the run folder.

Route A uses solid checks by default. `--solid` is still accepted on A. Use
`--no-solid` or `run(..., solid=False)` for the original A prompt, tools and decisions.
In solid mode only the host can submit a room to the private judge.
`solid [model.glb] --out NEW.glb [--settle]` builds closed collision shapes and reports
problems. It can cap small gaps and missing bottoms or thicken open sheets on a private
copy, leaving the visible mesh and its textures unchanged.
Settling can move an object up to 20 mm and turn it up to 5°. The gate remembers movable
names across checks with `solid` and submissions with `propose`. Every fixed object except the
shell needs `extras.fixedReason`, and a movable object that goes away needs an entry in the
shell's `extras.removed` map. Replies show up to 30 problems and 30 warnings.
`proposals.jsonl` keeps all of them. Warnings never refuse a room. The gate limits uploads to 192 MiB.
Before saving a passing proposal it reloads the embedded shapes and tests the whole room
under gravity for five seconds. The latest pass wins even if its score drops or never arrives.
If nothing passes, the usual fallback gets collision shapes where possible and
`run.solid` is `failed`. That status alone does not change the exit code.

For plants, trees, flowers, wreaths and garlands, set a matching class and put a reason
in `extras.leafy`. The kit looks for at least three separate open sheets or thin
blades covering at least 20% of surface area. It keeps the usual 5 mm fit for solid
parts and follows bends and holes in foliage with up to eight inset convex pieces.
Together these cover at least 80% of foliage height and 52% of the sum of the
groups' hull volumes. See `run.foliage` for measured coverage and piece counts.
Visible leaves more than 3 cm into a neighbour or the shell give a warning.

`solid` and `propose` compare large flat faces (about 0.5 m² and up) with staged training
depth. Neighbouring tiles on one object can form a surface across seams up to
12 mm if the whole group fits a 10 mm band and a 2° normal cone. Local findings
give the part's centre and size in world XYZ metres. Shell reasons still use the
surface name. A shift over 5 cm needs broad coverage and a two-thirds majority
with at least three independent views in agreement. If the read-only training
scan agrees with the submitted surface within 25 mm over at least two thirds
of its footprint, that refusal becomes a warning with both distances.
Reflective surfaces and weak or conflicting offsets can give placement warnings.
The shell's overall description
cannot identify individual windows. Depth alone often cannot separate a thin rug
from the floor underneath. Overlap and floating checks still apply. `--settle`
leaves misplaced objects alone. To keep a surface, set `extras.scanReason` to a reason,
or on the shell to a map such as `{"wall facing +x": "Panel removed since capture"}`.
Reasons must be nonblank and at most 240 characters. See `run.scanReasons`,
`run.leafyReasons` and `run.foliage` for reasons and coverage.

After the builder exits, the host allows up to five minutes outside build time to
finish scoring the saved version. Look for `scoredLate` or `unscoredReason` in the
journal and run record. A fallback gets its own journal entry if the builder ran.
Run `PYTHONPATH=. heavy .venv/bin/python tests/measure_planes.py` for the simulated
noise sweep. Use `--help` to list four-worker batches, including tiled shells
and 35 mm camera drift, and `--part` to run one batch. Substitute
`tests/time_solid.py` for the 60-object benchmark with and without 160 views
and a 1.5-million-triangle simulated scan.

The login file is mounted read-only in a fresh tmpfs home. Code in that namespace
can read this one file. The host's Claude configuration, history, skills, hooks,
plugins and other session files stay outside. The runner disables customization
and MCP, clears inherited environment variables and discards CLI stdout and
stderr. All rounds share one sandbox. Claude Code can keep its own session files
in the private tmpfs home until the sandbox exits. The host receives only timing,
status and stop events from the bridge. The runner never exports session files
or chat content. Only the existing proxy to `api.anthropic.com:443` is
available. The session cannot update the host login or use other login endpoints.
The runner checks only the login expiry before staging and again at launch.
The login must cover the run plus 30 minutes, so a default run needs two hours
remaining and a 10-minute dry run needs 40 minutes. Missing or malformed expiry
data stops the run.

A short-lived process stages the room and validates the scan fallback, then exits
to release its memory before the judge starts. The fallback stays in the private
job folder outside the training, judge and work directories.

The builder clock starts after input validation and judge startup. Bubblewrap
launch, every round and any retry delays count toward the same deadline.

- After a successful exit, the bridge uses `--continue` if the sandbox has a
  session transcript. Otherwise it starts fresh in the same `/room` with the
  original instructions. Both routes get the same follow-up request to compare
  against the training photos and improve the worst mismatch in the time left.
- A round needs at least three minutes remaining, including the first round.
  A shorter request saves the scan fallback and reports insufficient time.
  Three consecutive rounds shorter than 60 seconds each stop the build.
- A nonzero exit allows up to three consecutive retries, each after a 60-second
  delay. A success resets the retry count. The short-round and time limits still
  apply. If waiting would leave less than three minutes, the build stops immediately.
- The bridge sends SIGINT one second before the deadline. The host enforces the
  cutoff even if the child ignores the interrupt. Final validation and writing
  the output happen after the builder clock stops.

The runner prints its output folder and status. It saves the latest judge-accepted
version, or the builder's valid `/room/room.glb` if none was accepted. If neither
is available, it preserves the input as a static baseline when needed, reports
`scan-fallback` and exits unsuccessfully. An unrecovered builder error also gives a
nonzero runner exit. A deadline stop (builder code 124) with a valid candidate succeeds.
The host archives submissions in `proposals/` with a `proposals.jsonl` journal, including
refusals. It publishes each saved `version-N.glb` immediately as `room.glb` with
`run.unfinished` in `room.json` until final reporting. Identical proposals share storage.
Tools log their start, working directory and result to `$ROOM_TOOL_LOG` on a separate
writable mount. Interrupted calls remain marked `unfinished` in `room.json`.
When the builder's final file validates, `last.glb` holds its exact bytes, even
if identical to `room.glb`. Check `run.lastValid` and `run.lastIdentical`. The
latter is null when the file was missing or invalid and no `last.glb` was saved.

`run.rounds` records seconds and exit code per invocation. Delay time counts
toward total elapsed seconds only. A child can exit successfully on SIGINT while
the overall build records deadline status 124. If the host has to kill the
sandbox at the deadline, an unfinished round gets code 124. `run.stopReason` distinguishes
`deadline`, `insufficient-time`, `short-rounds`, `retry-limit`, `launch-failed`,
`sandbox-failure` and `judge-failure`.

The kernel prefers the builder's Bash commands and their descendants for out-of-memory
kills. If the judge exits during a build, the runner stops the sandbox, saves the
room as usual and reports `judge-failure`. A gate exit likewise reports `gate-failure`.

`room.json` records builder seconds, the run settings, exit status, selected source,
objects, package versions, tool calls and judge decisions. For failures, inspect
`run.failureReason`, `run.exitCode`, `run.signal` and `run.deadline`. A builder killed
by a signal reports 128 plus the signal number. The reason uses only fixed labels
and process status. A builder that exits 124 on its own counts as a failure.
Training files, private judge inputs and other workspace contents are temporary.

`heavy uv run pytest -q -s tests/test_runner.py` uses only fake executables and
dummy logins. The test inside bubblewrap requires unprivileged namespaces.
Only the test fake writes a traceback in `/room` for pytest to display on failure.
It is discarded with the test workspace.
