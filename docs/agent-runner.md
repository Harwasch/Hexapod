# Scene modeling worker

[Brief](agent-harness.md) · [Scene protocol](live-protocol.md)

Only the modeling harness may write `agent/*` elements, through an independently reviewed version commit or a rollback to a committed version.

## Runtime

The HWGeekom service sets `LIBGL_ALWAYS_SOFTWARE=1 EGL_PLATFORM=surfaceless` so Mesa can render without access to the greeter's `/dev/dri` device. Outside the service the renderer tries the configured EGL device first. If `eglInitialize` fails, it retries once with those software settings and restores the caller's environment. A failed software initialization propagates to the caller.

The user service in `tools/live/agent/scene-modeling.service` is a template for HWGeekom. It is not installed or enabled by the repository. The cloud room supervisor runs fusion, change detection and refinement. A single local worker polls the authenticated scene index, joins as a worker, and claims a place for ten minutes. The API serializes claims and versions under the place lock. Stopping cancels the active job on the next two-second poll, and the API checks the switch again at publication. A stopped scan needs Keep improving, including for a queued nudge.

Run `pnpm install` at the root and `uv sync` in `tools/live`. The service expects the checked-out paths in the unit, the two signed-in CLIs, `/usr/bin/bwrap`, and the unpacked portable Blender 4.2.23 LTS directory at `~/.local/opt/blender-4.2.23-linux-x64`.

Set `AGENT_WRITE_TOKEN` as a Fly secret on `twin-api`. Generate it independently with `openssl rand -hex 32`. Production requires at least 32 bytes. Store the same value in `~/.config/hexapod/modeling.env` (mode `0600`) alongside `API_BASE_URL=https://twin-api.fly.dev/api/v1`. The unit strips `API_WRITE_TOKEN` from the service environment. Keep that shared credential off HWGeekom.

The scoped token grants scene polling, snapshots, previews, library and model reads, lease claims, steps and reviewed version publication. It can join LiveKit only as a worker to publish data. The operator retains control of the switch, task creation and rollback.

Personal plans cover the owner's own places only. That is a legal requirement (B1): the owner's personal Claude and ChatGPT subscriptions are never used for a customer's place. Under subscription auth (the default, anything but `AGENT_AUTH=keys`), the runner claims and works only on the scene ids in `AGENT_PERSONAL_SCENES`, a comma-separated list in the environment or `modeling.env`. If the list is empty or unset, it works on nothing. It logs one `agent skipped <id>` line for each other scene. `AGENT_AUTH=keys` is unaffected. Customers' places run through the customer's own agent and the MCP tools ([mcp-tools.md](mcp-tools.md)).

Direct CLI runs can fall back to `API_WRITE_TOKEN` when the scoped token is absent. Use only trusted scene URLs. The direct entry point is `uv run python -m agent`. Supplying a scene URL and `--once` runs one poll. This is a **writing** worker.

- Default authentication uses the Claude Agent SDK with the Max CLI login and model `claude-opus-5-5`, and an ephemeral `codex exec` with the ChatGPT login and `gpt-6.3-astra`. Only `AGENT_AUTH=keys` forwards the appropriate provider variable to each process, respectively `ANTHROPIC_API_KEY` and `CODEX_API_KEY`. There is no automatic paid retry.
- Every job has a new private temporary repo, notes and a JSON task list. Each shell edit gets a Git checkpoint. The API retains the approved scene, flat source bundle and notes. The next job restores them without extracting Git metadata. Contexts end after each author or reviewer. Job limits are nine minutes, 48 combined SDK turns and Codex completed items, 40 studio calls and a $3 SDK usage budget. The Codex CLI has no verified dollar limiter here. Leave paid keys disabled unless provider-side spending limits are in place.
- The MCP server binds loopback only for the active context. Only the training server offers bash, Python, three.js, Blender and git. Commands share the job filesystem across isolated bubblewrap processes. Public HTTPS fetches for docs and packages go through the MCP fetch tool. Direct sockets, host configuration, the scene token and model logins stay outside the job. Use direct download links. Review gets only paired comparison images. All pairs must have been requested and the response must be exactly APPROVE. The next author context gets no review images or text.
- The Modal image definition is `agent/modal_app.py`. No import or test deploys it. The runner only looks up an existing `dispatch` function. `AGENT_MODAL_APP` and a verified worst-case integer `AGENT_MODAL_CALL_CENTS` are both required. Include startup, transfer and idle charges. Before each call, reserve that amount against both job and scan limits of 500 cents. Unknown outcomes retain the reservation. The log distinguishes reservations from invoices. The server rejects over-budget calls even across restarts. This bounds **reservations**. The actual provider bill needs independent verification.

## Data and checks

The current working set is the newest 128 persisted photo keyframes. Decode T2KF, skip insufficient depth and deduplicate by RGB. Split exactly as the API does (`agent/held_split.py`, a byte-identical copy of the API's): a frame is held out when the SHA-256 of its stored keyframe bytes, sent with each preview as `X-Keyframe-SHA256`, starts with a byte divisible by 4. That is one quarter of the frames. A preview without the header is refused. The runner and the MCP tools therefore never disagree, and a frame held out here was never served to a customer's agent. This is a deterministic sampling rule, not a claim of statistical independence. Rebuild training splats and photo meshes from the training partition only. Start with three training directions at least 10 degrees apart, 24 valid depth samples per observation and one held view in a 3 m horizontal cell. These are scheduling defaults, not calibrated quality thresholds. New evidence, change events, nudges and scheduled revisits can wake a cell. A quota block leaves its task pending with a five-minute backoff.

The builder writes a complete `scene.json` array. Each object has a stable `key`, `name`, `stage` (shell, big, small or movers) and world-space `parts` using the v1 pose, size and integer color. Alternatively set `mesh` to a flat triangle filename. Each separated object also carries the hints the live-camera and robot threads use, filled where the evidence shows them and omitted (unknown) otherwise: `class` (a free string such as chair, table, door or rock), `movable` (true or false), `material` (wood, metal, fabric, soil, stone, glass, plastic or other) and, for doors, `hinge` (left, right or top). `agent.analysis_tools.validate` refuses other values. The owner can correct `class` and `movable`, and later versions keep the owner's values. Movable objects should not sink more than 1 cm into each other or into the shell. The API commits such a version anyway, but writes a `warning` step that the next run reads (see `docs/mcp-tools.md` § Objects). In the job, convert Blender, GLB or USD assets with

```sh
blender -b -t 4 --factory-startup --disable-autoexec --python-exit-code 1 -P /asset.py -- model.glb model.tri
```

The same bridge exports GLB or USD by output extension. Use flat base colors. The Blender bridge exports static triangles with material colors. Training textures use the separate photo format below. Mover scripts run in the sandbox and submit predicted world points to the dynamics tool for depth comparisons. Detection and segmentation return geometric contours. Image-to-3D triangulates measured RGB-D. Learned semantic labels, monocular completion and a cloud replacement for the home runner remain stubbed because no corresponding model endpoints or equivalent isolated runner were verified.

### Starting with the photo mesh

On a new scene call `import_scan(kind="photo")` once. Each `scan_N` is a textured surface from a training camera. Use `refs` to choose views from `/training/index.json` or `bounds=[xmin,ymin,zmin,xmax,ymax,zmax]` to import only the triangles in a world-space box. The tool reports the number available, the selected keys, original and baked texture dimensions and remaining encoded mesh budget. Use `check` with several training cameras after edits. A straight copy of the baseline cannot pass the strict gain rule.

The catalog is regenerated per job from the training window and mounted read-only. The runner never imports fused ARKit anchors, scene SPZ files or library colors. They have no reliable per-pixel partition history. The photo path preserves pixel-center UVs, intrinsics, pose, depth discontinuities and RGB. A 640×360 frame has 48 color samples per 80×60 depth sample. Keeping the texture preserves fine detail between vertices. The runner reduces RGB resolution only when needed for the per-view budget and scales intrinsics with it. It keeps depth resolution fixed. The default import samples at most 60 views evenly across the window, fewer for large depth grids. Explicit refs override sampling and can recover native textures when the selected set fits. The 64-object, 1,000,000-byte asset and 4,194,304-character aggregate mesh limits still apply.

For fitted detail use `import_scan(kind="splat", key="detail", bounds=...)`. The training-only SPZ fit supplies scene-space centers, scale and color. The editable representation uses two opaque, two-sided triangles per footprint facing the mean training camera position. Per-vertex RGB suits the single color per fitted sample. This approximates Gaussian coverage and drops opacity. Up to 31,248 footprints fit in three triangle files. The result reports fitted and baked counts. Use a small box when combining both imports.

The MCP `edit_scan` tool and the sandbox's Python `Scene.edit` take the same arguments. `source` selects a key or all keys with that prefix followed by an underscore. `cut` moves whole triangles by centroid into a new group, cropping the textures on common pixel and depth-grid boundaries. `erase` discards the selection. `replace` swaps it for a box and `extend` adds a box. Use a color measured with the training material fit. `flatten` snaps vertices along camera rays to the midplane of the shortest box axis, keeping their UVs. `fill` repairs missing depth with support from opposite sides within 1–16 grid samples. It keeps the original RGB and respects the photo depth-edge rule. Use a backing surface for larger gaps.

An example for a new room, with coordinates to adapt to the training observations, is

```python
from agent.scene_parts import Scene

s = Scene.load()
s.import_scan()
s.edit("fill", [-3, 0, -3, 3, 3, 3], radius=3)
s.edit("cut", [-2, 0, -1, 0.3, 0.8, 1], key="table", stage="big")
s.edit("extend", [-1.6, 0, -0.4, -1.5, 0.45, -0.3], key="leg", stage="big", color=0x253044)
s.save()
```

Existing versions reopen with their reviewed binary files beside `scene.json`. The model record stores these assets once outside the source bundle. Both the local checks and the Modal judge use the same decoder and z-buffer. Update the judge image, API and viewer before starting a worker that emits `photo-v1`. An older judge only understands flat triangles.

### Review

The scorer ports the float32 RGB, float64 MSE, PSNR and AlexNet LPIPS calculation from `origin/codex/model-scan-mode:tools/scan-to-scene/refine.py`. Mean axial depth error uses millimetres on valid sensor pixels, charging the full 10 m range for missing geometry. Each comparison scores the parent twice and the proposal once on the same held cameras in one judge call. For the first version the reference is the frozen training-only photo mesh from the default import.

For each metric, the repeat spread is the absolute difference between the two reference means. The paired standard error (SE) is the sample standard deviation of per-camera differences (proposal minus first reference) divided by the square root of the camera count. Pairing removes differences in camera difficulty. A single camera uses only the repeat spread.

- A loss larger than `max(repeat spread, SE)` blocks publication.
- A gain must exceed `max(repeat spread, 2 × SE)` on at least one metric. This stricter threshold requires stronger evidence to promote a version than to treat a metric as tied. Higher PSNR and lower LPIPS and depth error count as gains.

The runner and API independently compute both thresholds from the trusted judge's samples. The API checks the aggregates, parent, lease, evidence, distinct roles and approval. Each new version stores the samples and the per-metric `comparison`, including thresholds and verdicts. The status history includes the comparison. Operator rollback restores the original evidence. Older versions remain readable without samples. Update the judge, runner and API together because new publications require samples.

## Read-only replay and local limits

From `tools/live`, run `uv run --with lpips==0.1.4 python -m agent.replay SOURCE [scene.json ...]` in a CPU PyTorch environment with EGL. SOURCE can be an authenticated scene URL or a local directory containing the snapshot JSON named `snapshot` and binary `previews/<version>`. With a URL and no candidate arguments, replay reads the listed model history. It performs only GETs, makes no room grant, and never claims work. Output compares versions on one common window. Use the actual job log and provider billing for time and cost measurements.

In the implementation session bubblewrap could not create a nested user namespace. There is no host-shell fallback. CLI orchestration was tested with stand-ins. Real account entitlement, API-key mode, hosted GPU execution and billing, and phone display of hints remain unverified. The local database's two Living room scenes were marked simulated. No operator credential or real scan export was available. A CPU check on one simulated scene used 10 training and 2 held frames. The photo mesh scored 10.820 dB, 0.42146 LPIPS and 1002.55 mm. A geometry-helper proposal scored 8.068 dB, 0.84568 and 2874.81 mm, so the ratchet rejected it. These numbers do not qualify the real-room pass lines.

### Local photo import check

A scripted CPU check on HWGeekom used 16 fresh simulated living-room frames from `sim.room.render(BASE, path(i * 0.84), 360)` for i = 0…15. It applied `sim.lidar.returns` with one NumPy generator seeded at 37, encoded T2KF at the reported pose with `LENS`, then decoded and split by RGB digest. All 13 training textures fit at 640×360. The three held views were used only for scoring with the shared renderer and AlexNet LPIPS 0.1.4 (CPU Torch 2.10.0 and torchvision 0.25.0).

| Version                                             | PSNR (dB) |   LPIPS | Depth (mm) |
| --------------------------------------------------- | --------: | ------: | ---------: |
| Classical and unedited import                       |    12.519 | 0.36283 |     468.46 |
| After `fill` with radius 3 in `[-5,-2,-5,5,5,5]`    |    13.288 | 0.33693 |     373.12 |
| After also cutting `table` in `[-2,0,-1,0.3,0.8,1]` |    13.288 | 0.33693 |     373.12 |

The import matched all three reference renders byte for byte. The 26-object cut used 3,771,648 base64 characters. The last two rows each improved on the classical baseline. They are separate candidate comparisons against that baseline. This check did not run a model session, independent review or publication. The numbers supply no tolerance for the ratchet.
