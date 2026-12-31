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
