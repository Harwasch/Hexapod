# Scene rooms

## Local

On HWGeekom the preinstalled server and go2rtc live under
`~/.cache/live-reality-tools`, and FFmpeg under `~/.cache/ffmpeg-static`.
Use the synced API and tools/live environments and PostgreSQL on 55441.
From the repo root, in a single shell:

```bash
export TMPDIR="$HOME/.cache/live-reality-tools/tmp" HEAVY_CPUS=6
heavy tools/live/scripts/dev-up.sh --sim --synthetic
export VITE_API_BASE_URL=$(python3 -c 'import json,os; print(json.load(open(os.environ["TMPDIR"]+"/scene-room/ready"))["api"].removesuffix("/api/v1"))')
pnpm dev
# After stopping Vite
tools/live/scripts/dev-down.sh
```

Open the gallery at `http://localhost:5173/view.html` and choose Living room,
or `scene.html#<scene>` with the UUID printed at startup. Set E2E_PORT for a
different local viewer port on 127.0.0.1. Set LIVE_STATE to a unique absolute
directory for independent instances. The supervisor chooses free ports, creates
and migrates a separate `twin_live_dev` database, and removes its own synthetic
scene on shutdown. It takes LIVEKIT_API_KEY and LIVEKIT_API_SECRET from the
environment or generates ephemeral credentials. The local API permits open writes
on loopback. Keep it there. Use authenticated HTTPS and WSS endpoints for devices.

For cameras, pass `--sensors /absolute/path/to/sensors.json` without
`--synthetic`. The JSON array contains records with `name`, `host` (IP or DNS
name, optional port) and optional calibrated `pose` as defined in
[the protocol](../../docs/live-protocol.md). Never put a password in the array.
The hub reads TAPO_USER and TAPO_PASS from `~/.config/hexapod/tapo.env`. Use
mode 0600. The generated go2rtc configuration in the private state directory
contains credentials. Keep it out of logs and source control. Sub stays open
during Live and Scan. Missing credentials or host select a Simulated camera.
Two entries without hosts select the two known fixed viewpoints.

To attach the hub to another room while the relay is running, run
`uv run python -m hub "$SCENE_URL" "$LIVE_STATE/cameras.json"` in tools/live.
SCENE_URL ends in `/api/v1/scenes/<uuid>`. Supply API_WRITE_TOKEN in the
environment for an authenticated API. Use `uv run python -m sim "$SCENE_URL"`
for an additional phone. Both publishers can reuse a registered sensor through
`sensorId` in its camera entry or `--sensor` on the phone.

With `--sim`, the stack writes truth.json to the state directory while active.
Pass `--timeline sim/timeline.json` for chair motion and a walking person.
Times are seconds from publisher start. The importable sim.room functions
`world`, `path`, `render` and `export` provide geometry, camera poses, RGB,
axial depth, and ground truth for later workers. Normalized intrinsics use
fx/width, fy/height, cx/width, cy/height. The default RTSP stand-in loops
one fixed view. For dynamic fixed-camera scenarios render each timeline
sample with a pose in FIXED.

## Fly preparation only

The single-node fly.toml pins LiveKit 1.14.1. It reserves TLS signaling on
443, ICE TCP 7881 and UDP 7882. Before deployment, verify a dedicated public
IPv4, UDP binding and ICE candidate reachability on the target network.
Configure LIVEKIT_KEYS as a server secret in LiveKit's key mapping format.
Configure LIVEKIT_URL (wss), LIVEKIT_API_KEY and LIVEKIT_API_SECRET on the API.
Only the scoped join grant and URL reach a client. No TURN or multi-node Redis
configuration has been provisioned or verified.
