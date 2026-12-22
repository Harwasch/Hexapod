# WorldOps Bridge for Tapo

Use [the Windows checklist](WINDOWS-TEST.md) on the PC that can reach the three
cameras. The app needs a local Windows account profile, write access beside the
launcher, and the deployed API and scene changes. Keep the extracted directory
private. Use the same Windows account for setup and login.

## Side by side

Keep the Dec 17 TapoRelay installed and running for Reality View. Extract the
new `WorldOpsBridge` directory separately. Leave **Use TapoRelay (shared)**
checked. No settings import or camera passwords are needed.

| App            | Player and WebSocket | RTSP            |
| -------------- | -------------------- | --------------- |
| TapoRelay      | 127.0.0.1:1984       | 127.0.0.1:8554  |
| WorldOpsBridge | 127.0.0.1:11984      | 127.0.0.1:18554 |

**Why shared is the default.** [TP-Link's camera FAQ](https://www.tp-link.com/ca/support/faq/2742/)
counts every RTSP or ONVIF connection toward a limit of three simultaneous
local views per camera. [TP-Link's device-limit guidance](https://community.tp-link.com/en/home/forum/topic/849108)
also specifies up to two high and two low streams, subject to the local limit.
Other viewers and Tapo Care can consume capacity. A second direct relay could
use both a low and a high stream in addition to Reality View.

WorldOps reads only the relay's `rtsp://127.0.0.1:8554/view-01` through
`view-03` video feeds. TapoRelay supplies stream1 only, so both WorldOps
profiles reuse its existing upstream session. The publisher decodes one feed
per camera even at Live and Scan. Presets still control publishing
rate and resolution. If a feed is refused or TapoRelay stops, the affected
dot turns red and retries independently with randomized exponential backoff
up to 30 seconds. The app stays up and never falls back to camera logins.
Verify the local feeds before pairing. Any local service could occupy the
unauthenticated source port on an untrusted PC.

For standalone use only, uncheck **Use TapoRelay (shared)** and enter the three
camera accounts from scratch. Edge and the publisher use stream2 continuously
and Live or Scan additionally requests stream1. WorldOps refuses direct mode
while either legacy port is listening and stops its own direct relay if those
listeners appear. Select shared mode to resume alongside TapoRelay.

WorldOps has its own per-session mutex, per-user Run entry, tray icon and
private unnamed kill-on-close job. Startup refuses occupied WorldOps ports.
Shutdown uses only handles returned by its own child launches. Edge stays
outside the job. The package copies two stock go2rtc JavaScript files at
build time. Runtime uses its own WorldOpsPlayer directory without the Reality
View frame-sharing extension or updater.

## How the bridge works

The .NET 10 WinForms launcher starts go2rtc 1.10.0 and an embedded CPython
publisher under its kill-on-close Windows job. Packaging the existing
`tools/live` publisher keeps one implementation of LiveKit video, pin controls,
motion, timing and bandwidth presets. The tradeoff is a larger download for the
native codec and WebRTC libraries. No separate Python install, service, port
forward, inbound firewall rule or operator key is needed on the PC.

- The launcher locks and verifies the go2rtc binary, template, player assets and
  packaged hub files. Only go2rtc receives camera URLs, through its private
  environment. Its two listeners stay on IPv4 loopback. The launcher checks
  their ownership and addresses throughout the session. Local processes under
  other accounts can also reach loopback. Use a trusted PC.
- Watch is the default. Motion can raise Watch to Live. RTSP and room
  failures retry separately with randomized exponential delays capped at 30
  seconds. The launcher retries go2rtc and the publisher independently with
  jittered exponential delays capped at one minute. Local viewing stays
  available during publisher retries.
- **Save**, pairing and **Start** persist edits to `worldops-settings.dat`
  beside the launcher using DPAPI CurrentUser and purpose
  `WorldOpsBridge.CameraSettings.v1`. Shared mode saves only the mode.
  The publisher token uses the Windows Credential Manager target
  `WorldOpsBridge/Publisher/v1`. **Forget entries** removes these and the
  `WorldOpsBridge` login entry. Revoke on the web before uninstalling.
- A signed-in operator chooses **Pair Tapo** in the place. **Copy** and
  **Paste code** transfer a single-use, three-minute random code. The desktop
  exchanges it over HTTPS at the fixed WorldOps origin. The API stores SHA-256
  digests only. A new bridge code replaces only the pending bridge code.
  Phone codes for the place remain valid. One active bridge owns
  three fixed Tapo sensor IDs per place. Revoke before replacing it.
- The publisher receives only the bridge credential on stdin and redacted
  status goes back over stdout. It uses the credential for lease and publish
  requests. The API chooses the room and IDs. Room grants allow camera and
  protocol data publishing with no media subscription or administration. They
  have a 30-second initial join lifetime. **Revoke Tapo** retires those IDs,
  removes the credential and requests immediate room removal. A separate
  two-second lease check pauses publishing on rejection or API timeout.
  Only a 401 with code `tapo_bridge_revoked` clears the saved token.
  Other failures retry, including a temporarily deleted place.
  Self-hosted LiveKit does not invalidate previously issued signed JWTs on
  removal. Keep grants private even after revocation.
- Login uses the current user's Run key. A tray timer holds a system wake
  request only while fresh publishing heartbeats arrive. Idle video presets
  still send frames. Stopped, disconnected and stale feeds release the request.
- No raw camera recording. The hub replaces decoded frames in memory, the
  scene skips bridge replay, and the modeling and scan archives exclude the
  bridge. The worker uses bridge frames for placement only and excludes them
  from change evidence. The server stores calibration history.
  Existing phone scan keyframes remain the source of metric reference data.

## Idle services

With cost-caps installed, the API wakes the room and scene services on an
authorized publish grant. The two-second lease also requests a wake when the
last wake is unknown or at least a minute old. This covers a services restart
while LiveKit stays connected. The bridge token stays scoped to the Tapo
routes. The PC needs no access to the wake or GPU endpoints.

A connected bridge counts as sensor presence even when the scene has no
viewer. Stop publishing to let the room and services go idle.

## Placement

The change worker runs placement on the CPU without a GPU grant or a measured
floor. It uses up to twelve visible phone RGB-D keyframes from the place,
lifts depth-supported SIFT features into scene coordinates, and matches the
latest camera frame.
There is no initial camera pose, marker or tape input. The worker tries the
existing rectified C210 lens prior and a range of square-pixel focal lengths
at 640 × 360. PnP RANSAC and LM refine each candidate. Inlier count, fraction,
spatial coverage, 3D spread and reprojection RMS gate acceptance. Quality is
the inlier fraction divided by one plus RMS in pixels.

The worker repeats the solve every four seconds plus computation time.
Median reprojection error above two pixels under the old calibration records
a replacement. Failed solves report **lost** with zero quality and no usable
pose. Blank, flat or repetitive views, little overlap, heavy distortion,
different crops between profiles, and places without retained T2 phone
depth keyframes can prevent accurate placement. The preset lens candidates
are estimates until tested on the real cameras.

## Linux checks

From the repo root, use Node 22, pnpm 10, uv, Python 3.12, zip, unzip, curl
and the .NET 10 Linux SDK in `~/.cache/tapo-bridge-tools/dotnet`. Install repo
dependencies with `pnpm install --store-dir="$HOME/.cache/tapo-bridge-tools/pnpm"`.
For an existing installation elsewhere, set `npm_config_store_dir` to the store
used during installation. The existing live development prerequisites are
the disposable local PostGIS service on port 55441, LiveKit Server 1.14.1 and
go2rtc in `~/.cache/live-reality-tools`, static FFmpeg in `~/.cache/ffmpeg-static`
and Playwright Chromium. Choose an unused E2E port. The integration needs
all four loopback ports in the table free on the Linux test machine.

```bash
HEAVY_CPUS=4 HEAVY_MEM=10G E2E_PORT=5391 heavy apps/worldops-bridge/local.sh
```

The command creates a throwaway database, checks the C# logic and local
player, exchanges a real test code via .NET, publishes three generated H.264
feeds through both go2rtc instances to a local room, and measures delivery, pose error,
camera and room recovery and revocation. One legacy player socket must keep
receiving media across bridge startup, refusal and shutdown. Compare the import
with `git diff --exit-code 4058dcb06 HEAD -- apps/tapo-relay`.
The suite checks captured process output
for generated secrets. Then it cross-builds the zip and runs repository gates.
Use the `bridge` argument for the focused suite or `package` for packaging
alone. Downloads are pinned by digest and Windows wheels come from
`tools/live/uv.lock`. Only explicitly selected runtime files enter
`dist/WorldOpsBridge-win-x64.zip`. The package is unsigned.

## Release sequence

1. Deploy the API from the repository root using the normal Fly API target.
   Its release command runs `alembic upgrade head` including
   `0049_tapo_bridge`. Existing `API_WRITE_TOKEN`, `LIVEKIT_URL`,
   `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, database and CORS settings apply.
2. Deploy only the services target of the existing scene-room workflow, or
   `flyctl deploy . --remote-only --ha=false --config infra/scene-services/fly.toml`.
   Keep `API_BASE_URL` and `API_WRITE_TOKEN` on scene services. The room needs
   no change.
3. Deploy the normal Cloudflare Pages web target with
   `VITE_API_BASE_URL=https://twin-api.fly.dev` and existing site settings.
   No additional environment variables or secrets. Distribute the zip privately
   and run the checklist.
