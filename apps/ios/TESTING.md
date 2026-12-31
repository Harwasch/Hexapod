# Test each iOS piece independently

For Model, also run the [same-room phone comparison](MILESTONE4.md#same-room-phone-comparison) and interruption checks. The Linux suites exercise the file contract and queue with a test renderer.

Run from the repository root with the installed Swift toolchain (Swift 6.2 on
Linux; Xcode 26 on macOS). No downloads, services, credentials or phone are needed
for these Linux package tests. Dependencies are local on Linux; PhoneTrain adds
an Apple-host-only exception for pinned msplat-ios 3.0.0 (binary framework and
metallibs). Apple package builds need that dependency resolved. On this Linux host,
first run `. ~/hw-tools/swift/env.sh`.

Create the local temporary directories once:

```bash
export TMPDIR="$HOME/.cache/tmp-ios-mesh"
mkdir -p "$TMPDIR" .swift-scratch
export HEAVY_CPUS=4
```

**Before any push, every Linux package suite must pass on HWGeekom.**
Run the following loop from the repository root, including AppSupport and
the packages with no Apple-only tests. The Mac dispatch assumes this gate
has passed.

```bash
set -e
for package in apps/ios/Modules/* apps/ios/App; do
  [ -f "$package/Package.swift" ] || continue
  heavy swift test --package-path "$package" --jobs 2 --disable-sandbox --no-parallel \
    --scratch-path "$PWD/.swift-scratch/$(basename "$package")"
done
python3 -m unittest discover -s apps/ios/ci_scripts
```

For focused development, run one command for the piece you are changing.
Each command limits build jobs to two. Run them sequentially. `--disable-sandbox` accommodates the restricted Linux
runner. Scratch output stays in this worktree.

| Piece        | One command                                                                                                                            | What it exercises                                                                       |
| ------------ | -------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------- |
| EntitySchema | `swift test --package-path apps/ios/Modules/EntitySchema --scratch-path "$PWD/.swift-scratch/EntitySchema" --jobs 2 --disable-sandbox` | Entity and Ask Codable contracts, including scope/siteId                                |
| Capture      | `swift test --package-path apps/ios/Modules/Capture --scratch-path "$PWD/.swift-scratch/Capture" --jobs 2 --disable-sandbox`           | Bundle/archive/location validation and committed synthetic bundles                      |
| Upload       | `swift test --package-path apps/ios/Modules/Upload --scratch-path "$PWD/.swift-scratch/Upload" --jobs 2 --disable-sandbox`             | Upload state, injected HTTP transport, retries and cancellation                         |
| Voice        | `swift test --package-path apps/ios/Modules/Voice --scratch-path "$PWD/.swift-scratch/Voice" --jobs 2 --disable-sandbox`               | Scripted volatile/final transcript replay, release, cancel and restart                  |
| Router       | `swift test --package-path apps/ios/Modules/Router --scratch-path "$PWD/.swift-scratch/Router" --jobs 2 --disable-sandbox`             | Planning, fixture fast path, deep stream ordering/dedupe/done and question cancellation |
| Perception   | `swift test --package-path apps/ios/Modules/Perception --scratch-path "$PWD/.swift-scratch/Perception" --jobs 2 --disable-sandbox`     | Masks, lifting, tracking, scene selection and yard fixture geometry                     |
| ARAnswer     | `swift test --package-path apps/ios/Modules/ARAnswer --scratch-path "$PWD/.swift-scratch/ARAnswer" --jobs 2 --disable-sandbox`         | Presentation, highlight projection and recorded overlay commands                        |
| App support  | `swift test --package-path apps/ios/App --scratch-path "$PWD/.swift-scratch/App" --jobs 2 --disable-sandbox`                           | Independent persisted provider choices; FIFO disk writes, capacity, drain and failure   |
| Cloud        | `swift test --package-path apps/ios/Modules/Cloud --scratch-path "$PWD/.swift-scratch/Cloud" --jobs 1 --disable-sandbox`               | Recorded SSE parsing, retry/cancellation and server recording parity                    |
| LiveSplat    | `swift test --package-path apps/ios/Modules/LiveSplat --scratch-path "$PWD/.swift-scratch/LiveSplat" --jobs 1 --disable-sandbox`       | Frame replay, coverage, numerical reference, lifecycle and PLY export                   |
| Globe        | `swift test --package-path apps/ios/Modules/Globe --scratch-path "$PWD/.swift-scratch/Globe" --jobs 1 --disable-sandbox`               | Property endpoints, routing, pagination and geographic pins                             |

Repository gates, also from the root. Remove Swift scratch output before the
format gate because Prettier scans its generated JSON too:

```bash
python3 -m unittest discover -s apps/ios/ci_scripts
python3 -c 'import shutil; shutil.rmtree(".swift-scratch", ignore_errors=True)'
pnpm format:check
```

Remove temporary output after the commands finish:

```bash
python3 -c 'import shutil; [shutil.rmtree(p, ignore_errors=True) for p in (".tmp-test", ".swift-scratch")]'
```

## Standalone screens

Open each package's Swift file in Xcode and use its preview canvas, or open the
phone's **Piece testing → Run pieces alone** links. These SwiftUI screens are
compiled only when SwiftUI is available; the app gates access as described below.
They have no microphone, camera or network dependency.

| Piece      | Screen / preview                               | Source file                                                 |
| ---------- | ---------------------------------------------- | ----------------------------------------------------------- |
| Voice      | `VoiceDebugScreen()`                           | `Modules/Voice/Sources/Voice/FakeVoice.swift`               |
| Router     | `RouterDebugScreen()`                          | `Modules/Router/Sources/Router/Fakes.swift`                 |
| Perception | `PerceptionDebugScreen(directory: fixtureURL)` | `Modules/Perception/Sources/Perception/FixtureReplay.swift` |
| ARAnswer   | `ARAnswerDebugScreen()`                        | `Modules/ARAnswer/Sources/ARAnswer/OverlaySink.swift`       |
| App        | `CameraHost(registry:)` in the app             | `App/DebugMenu.swift`                                       |

Voice displays the script's volatile replacements followed by its committed final
question. Router runs the rule planner on editable text; `FakePlanner` supplies
exact scripted plans in tests. Perception accepts a directory containing `bundle/`
and `ground_truth.json`, then reports lifted visible heights. Its Xcode preview
resolves yard-small relative to the source checkout; on a phone the menu supplies
the imported directory. A missing fixture produces a visible error.
ARAnswer records draw, mask and speech commands in `FakeOverlaySink` without audio
or RealityKit. Capture, Upload and EntitySchema use their package tests above;
their standalone device screens belong to those modules' owners and are not added
by this fast-answer job.

## Phone debug menu

In DEBUG and TestFlight, hold the Settings title, open Testing and turn on
**Enable testing**. This also reveals Default quality through Model video in Settings.
Turning the switch off hides those rows again. Ordinary
App Store builds do not expose the menu. Leaving testing restores real providers,
with an explicit unavailable state where capabilities or credentials are missing.
Saved developer choices are ignored in App Store builds.

Choose providers independently for capture, voice, planner, perception, deep
answer, live splat, globe data and answer overlay. Choices persist in UserDefaults
under `hex.piece.*`; tap **Apply camera providers** to cancel the current camera
model and construct a fresh one. Fake camera/answer providers display a
**Simulated test providers** label. Real speech may acquire its OS assets at
runtime; use fake voice for an entirely offline test.

For a complete offline camera path:

1. Copy `Fixtures/bundles/yard-small` (or `yard-limited`) into Files on the phone.
   Preserve the folder with both `bundle/` and `ground_truth.json`.
2. Select that fixture under **Capture source**, then tap **Import selected fixture
   folder**. The app copies the folder to Application Support so replay survives
   relaunches. This does not require changing the Xcode project or bundling fixtures
   in a production app.
3. Set Voice, Planner and Perception to **fake**, Deep answer to **fake** or
   **offline**, and Answer overlay to **real** to inspect pins or **fake** to record
   commands without drawing. Apply. No ARKit session or camera permission is used
   by replay; hold/release the microphone control to replay the scripted question.
4. Reopen the menu to run each standalone screen, or probe the selected LiveSplat
   and Globe providers. Fake probes report **Simulated**. LiveSplat receives the camera's shared AR frames;
   Globe uses the property endpoint and Cloud uses the authenticated Ask stream. The globe renders with the bundled Cesium page by default; the menu's "Globe renderer" picker switches to Apple Maps 3D, and "Cesium globe with fixture data" runs it with no API (build the bundle first: `bash apps/ios/ci_scripts/build_globe.sh`).

`App/Support/PieceProviders.swift` registers Cloud's recorded fake and real client,
LiveSplat's off/fake/real renderers, and Globe's fake/real sources. App support tests
exercise configuration, provider resolution, coverage and local capture status.

The camera is Home, with controls for Captures, Globe and Settings. Captures lists finalized local bundles and
status from `Application Support/Uploads/<local-bundle-id>/upload.json`; upload state
stays outside immutable capture bundles. An uploaded capture with a known site opens
that site's Globe route. Map pins and camera pins share ARAnswer's entity card.
A configured web URL enables the published scan preview from the map card.

Public host configuration is read from `hex.api.baseURL` and `hex.web.baseURL`
in UserDefaults, or `HEX_API_BASE_URL` and `HEX_WEB_BASE_URL` in Info.plist.
The write credential comes only from the runtime Keychain API. Supply credentials
in Settings; never commit a token. API URLs may be an origin, `/api`, or `/api/v1`.
With URL and token, release defaults use Cloud; otherwise deep answering is offline.
Settings → Live splat uses the existing `hex.liveSplat.training` key. Missing means
off (mesh). Explicit true and false survive upgrades, including previously saved
style and colour choices. A runtime fallback never writes the preference. With
Live splat enabled the existing Discs/Splat picker and coverage controls apply.
An opt-in uses Gaussians unless an explicit Discs choice is stored.
Both modes collect the same local mesh and coverage when reconstruction works.
The debug provider still takes precedence. Off removes the renderer, fake uses
a simulated preview and only real follows the shared preference. Verify settings
persistence across navigation and relaunch, including the off/fake overrides.
Globe defaults to the real source;
missing configuration displays Server unavailable. Saved debug provider
choices are ignored outside DEBUG or an explicitly enabled TestFlight menu.

An unregistered live camera session has no catalog scan ID. Its fast path still uses
local perception; its Cloud request omits scene evidence rather than attaching it to
an unrelated saved scan. For saved-scan Cloud testing, use Cloud's standalone harness
with the catalog capture UUID. Background bundle uploads continue after Done, and capture detail offers video replay.
The globe scan picker selects the exact published scan tileset.

One command runs **every Linux integration check**, sequentially, using installed
local dependencies (Swift, CI scripts, web, contracts, API, analysis and pipeline):

```bash
bash scripts/test-ios-integration.sh
```

The command removes `.tmp-test` and `.swift-scratch` on exit. Without
`TEST_DATABASE_URL`, API tests select `--without-db`; with a dedicated PostGIS test
URL they include migrations and DB tests. The DB fixture truncates its test catalog.
See [server testing](../../docs/TESTING-SERVER.md) for the combined replay test.
Browser e2e and Apple-only framework compilation remain separate acceptance gates.

## What fixture tests establish

`FixtureReplay` reads committed float16 depth, confidence, intrinsics and row-major
poses from both bundles. It transposes poses to Perception's column-major layout
and shifts the principal point by half a depth pixel because the fixture uses
integer sample centres. Every independent ground-truth probe must unproject within
5 mm, covering float16 rounding at these distances. Limited frames stay in the log
but do not feed the perception replay.

For Linux, the replay reconstructs semantic RGB colours at depth resolution from
ground-truth bounds and sampled depth. `FakeSegmenter` classifies the fixture's
known flat palette, joining trunk and crown into one tree. It also accepts decoded
RGBA images. This is an oracle mask seam: it tests lifting and orchestration, not
HEVC decoding, segmentation quality or real-world measurement accuracy.

Every normal yard-small frame must yield exactly one shed and one tree. The shed's
centre X/Y and visible X/Y extents must be within 0.4 m of ground truth (two depth
texels plus boundary uncertainty). Its centre Z bound is half the known object
depth plus 0.15 m, and Z extent may miss the full hidden depth plus 0.15 m. Tree
centre X and width use 0.4 m; median centre Y may differ from full-tree centre by
one crown radius; height uses 0.6 m for the narrow, sparsely sampled trunk and
crown boundary. Tree Z uses the same visibility rule based on crown depth. These
are synthetic visible-surface bounds, not full-volume reconstruction claims.

The first replay exposed a 0.69–0.73 m tree-height shortfall and 0.44–0.46 m width
shortfall. The tolerances above were kept: locally supported depth survives global
median filtering, and extents now include all retained surface samples instead of
trimming narrow limbs with per-axis percentiles. Isolated depth outliers remain
rejected. Coherent bad masks/depth still need device validation.

Router's Linux integration test runs scripted Voice → scripted planner → actual
fixture lifting → device fast answer alongside a recorded `DeepAnswering` stream.
It asserts exact fast-before-deep ordering, duplicate suppression, one done,
request scope/siteId forwarding and cancellation when a new question arrives.
Controlled continuations synchronize cancellation and writer tests without sleeps.
The recorder queue counts queued and active packets, rejects overflow, drains FIFO,
and propagates disk errors. Accepted depth files precede their frame JSONL entry;
manifest publication follows drain and video finalization. Overflow fails the
capture rather than silently mismatching video and depth.

Apple-framework compilation, preview layout, permission flows, HEVC throughput,
Metal rendering, TestFlight receipt/settings behavior and real phone accuracy
remain device checks. No network/install, paid service, GPU or cloud job is used by
this test suite.

## Captures, globe and settings acceptance (uxb)

The camera is the root screen. Its callbacks push `CapturesScreen(registry:)`,
`GlobeScreen(registry:route:)` and `SettingsScreen(registry:)` on the existing
NavigationStack. Captures opens a scan detail, never another copy of the site list.
Rows read real finalized bundles, sort by manifest start date, show a video thumbnail
and the final recorded frame timestamp. Upload percentages count acknowledged bytes;
a queued job is not proof of a finished reconstruction. The catalog capture endpoint
supplies Queued / Refining / Ready / Failed and the server-assigned site. Network failure
shows Status offline. Pull to refresh or leave the foreground screen open to poll.
Detail provides video replay, a mapped scan route, video sharing and local deletion.
An upload in progress disables local deletion; the confirmation explains that server
copies remain. No API delete is issued.

Settings uses the shared Keychain credential API, `APICredentials.writeToken` and
`try APICredentials.setWriteToken(_:)`. A successful save resumes queued uploads.
There is no write token Info.plist key and no credential is stored in UserDefaults.
The public API and web origins are build settings. Testing is reachable only in DEBUG
or with a TestFlight receipt; enabling it opens the existing independent provider menu.

`HexUITests` is an XCUITest target and scheme. On macOS, build the local globe, generate
the project, then run:

```bash
python3 apps/ios/ci_scripts/ui_tests.py
xcrun xcresulttool export attachments --path apps/ios/build/HexUITests.xcresult \
  --output-path apps/ios/build/ui-screenshots
```

All six smoke flows retain screenshots. The duration with the new place boards
still needs measurement on the simulator.

- `testRecordUploadAndOpenCapture` records a fixture scan and checks the native
  viewer, Walls in Expert, Centre, scan options, cancellation and deletion.
- `testReviewBoards` checks the place chip, inset, timer, saved mesh, upload,
  transfer details, place and resume after a disconnect.
- `testScanWarnings` covers the single-scan states (on phone, uploading, building,
  failed, ready, offline and incomplete), then the inset and simulated exposure warnings.
- `testPlaceStates` captures empty Places, signed out, no scans, several scans,
  camera pictures, the closed and open line, the earlier scan, playback,
  year, row choices, a second selection and cloud history. Check the centred
  buttons with and without camera pictures. [Simulate](SIMULATE.md) stays
  absent until the phone can show a robot in that room.
- `testExpert` checks the simulated Workshop's half and full sheets, top view, distance,
  height, area, undo, clear, time, events, camera, scan facts, an area quote,
  export and the remembered preference. The quote stays inside the fixture
  and the test never submits an improvement. Only the DEBUG yard provider with
  `-uiTestPlaceStates` uses these rooms. It builds the simulated meshes under
  UITest/PlaceBoards, separate from the fixture inventory and upload queue.
- `testSettingsLiveSplatToggle` changes Live splat, reopens Settings to check the
  change and restores the original switch value.

For release validation, select **full_ui_tests** on the iOS workflow dispatch
(default false) or run `FULL_UI_TESTS=true python3 apps/ios/ci_scripts/ui_tests.py`
on macOS. This removes the test filters and includes all six smoke flows, the globe,
training, Ask, providers and sign-in.

### iOS workflow and package timing

After Linux builds the globe, the two `tests` shards and `app` start together.
The `app` job runs `xcodebuild build-for-testing` on the `HexUITests` scheme
for a generic iOS Simulator. This builds the unsigned Debug app and its UI
runner. Once `app` passes, `ui-tests` and the optional `archive` job start.
The `testflight` job exports and uploads only after both shards, the selected
UI suite and the archive succeed. See the
[signing handover](../../docs/DEPLOYMENT.md#iphone-app--testflight-optional).

The app and each package shard cache compiler intermediates and module caches
separately. A fresh checkout recovers input timestamps only for matching paths
with identical SHA-256 digests, including shaders and the downloaded globe.
A source miss can reuse intermediates only within the same OS, architecture,
Xcode version and build, package manifests, lockfiles and project definition.
Xcode always runs. Final products, indexes, result bundles and signing outputs
stay out of the cache. Only the app saves the shared SwiftPM download cache.
Set `clean_build=true` to skip all Xcode and SwiftPM restores and publish
fresh entries on success. Normal hits avoid writing a second copy.

The one-day `ios-ui-products` artifact contains `HexUITests.tar`. Extract it
in a clean `apps/ios` directory on a matching Xcode 26 Mac. Keep the generated
`.xctestrun` beside the simulator products so `__TESTROOT__` still resolves.
Run the prebuilt smoke suite from the repository root.

```bash
python3 apps/ios/ci_scripts/ui_tests.py --products apps/ios/build/DerivedData/Build/Products
```

This uses [Apple's test-without-building command](https://developer.apple.com/library/archive/technotes/tn2339/_index.html)
with `-xctestrun` and six smoke filters. For the full suite use a `full_ui_tests=true`
artifact and set `FULL_UI_TESTS=true` to remove the filters. Only that artifact
includes the embedded globe. The smoke archive omits `GlobeWeb` because no
smoke flow opens the map. Both builds still check the real resources in the app.
Missing or multiple run files fail the command. If the artifact expired, rerun
the app job or use the local build command above.

On macOS the default is **Apple-only package tests**. Run
`python3 apps/ios/ci_scripts/packages.py test` after building the globe.
Use `--shard 1` or `--shard 2` for one runner. The runner skips unselected
manifests before invoking SwiftPM. Selected schemes can still build those
libraries as dependencies. For example, AppSupport needs PhoneTrain.

| Shard | Package    | Simulator tests | Coverage                                                       |
| ----- | ---------- | --------------- | -------------------------------------------------------------- |
| 1     | ARAnswer   | 3               | RealityKit highlight lifecycle and Metal library               |
| 1     | LiveSplat  | 18              | Metal shaders, fusion, sorting, mesh, cutaway, RGB and Combine |
| 1     | Perception | 2               | Camera buffer ownership and Vision input validation            |
| 2     | AppSupport | 2               | Codec, depth, photogrammetry samples and upload observation    |
| 2     | Capture    | 1               | AVFoundation compression settings                              |
| 2     | Networking | 1               | Darwin connectivity waiting                                    |
| 2     | Voice      | 1               | Single delivery of each microphone buffer to the converter     |

Counts are test functions. Two parameterized functions each cover two cases.
Metal availability checks still apply. Two additional LiveSplat performance
tests require hardware and explicit opt-in. Globe's single WebKit test is
disabled without an app host. Cloud, EntitySchema, Globe, PhoneTrain, Router
and Upload have no runnable Apple-only simulator tests.

For all 13 package schemes, select `full_package_tests=true` (default false)
or append `--full` locally. This removes the tag and XCTest filters, including
for AppSupport, and builds any testless packages for a generic simulator.
The setting is independent of `full_ui_tests`. A failure leaves the other
packages and shard running. Download `ios-test-logs-1` and `ios-test-logs-2`
for raw logs and `summary.md` with elapsed time per package.

When adding an Apple-only test, copy `AppleOnly.swift` into its test target
if needed. Keep `@Test(.tags(.appleOnly))` on one line inside the platform
guard. Put additional traits after the tag. Split guarded assertions out
of otherwise portable tests. Run `python3 apps/ios/ci_scripts/packages.py check`.
The Linux globe job runs this check too. It flags unmarked Apple imports and
guarded tests, treating unknown imports as Apple-only until reviewed.
Update the counts in `test_packages.py` and assign every new package to
`SHARDS` once. The runner uses Xcode's
[`-only-testing-tags` filter](https://developer.apple.com/documentation/xcode-release-notes/xcode-16_3-release-notes)
and checks the Swift Testing log count to catch a filter matching nothing.

In [run 49183101461](https://github.com/Harwasch/Hexapod/actions/runs/49183101461),
test bodies took 67.734 seconds of about 18 minutes, including 50.900 seconds
for LiveSplat. From destination selection through successive Xcode completion
timestamps, the six selected schemes accounted for roughly 283 and 265 seconds
on the new shards. The full split is about 548 and 543 seconds. These are
estimates from serial, unfiltered builds. Use the new elapsed column to
rebalance after measuring simulator startup, cache transfers and compilation.

### UI results

The UI job starts simulator discovery and boot in the background before
downloading products. It checks the `bootstatus -b` result immediately before
running Xcode on that same UDID. The job has a 40-minute limit and gives each
test a 600-second default and maximum execution allowance. Every UI step
attaches a screenshot with `lifetime = .keepAlways`. Even on failure, look for
`ios-ui-screenshots` and the result bundle, boot log and test log in `ios-ui-result`.

Run 49183101461 spent 4m39s selecting and booting the simulator, 7m25s between
launching Xcode and the start of its test operation, and 3m39s in that operation
(including 2m30s in the two smoke tests). Exporting 25 attachments took another
14s. The job printed only the tail of Xcode's log, so the 7m25s cannot be split
between package resolution, compilation, linking and other startup work. Check
the build timing summary in `ios-app-log` and the boot elapsed time in
`ui-boot.log` when comparing runs. The wait step measures only the boot time
left after restoring the products.

UI fixtures launch with `-uiTestFixture yard-small`. The Xcode build copies the
recorded bundle under `UITestFixtures/yard-small` only in Debug and removes it in
Release. `App/Support/LaunchMode.swift` reads the arguments once; Release ignores
them. It supplies the frozen clock, provider selection, capture storage and API seam.
Without this switch, production rendering, providers and timing retain their behavior.

Screen identifiers must follow `.accessibilityElement(children: .contain)` so SwiftUI
gives the screen its own accessibility container and preserves child control IDs.
Run 22 reached the camera but reported `Missing home.record` (or `Missing home.settings`
in the production-provider probe): its element trees assigned `camera.screen` to the
Settings, Captures and Start scan buttons. The runner's subsequent restart messages
did not identify the first failure. The fixture preview also needs a concrete task
host before its image loads; an empty conditional `Group` cannot start its own image
load or replay. `test_ui_tests.py` guards both source patterns on Linux; only macOS
XCUITest can verify the resulting accessibility tree and SwiftUI task lifecycle.

In UI-test mode:

- The camera shows the fixture's first RGB frame, without constructing an ARView or
  starting ARKit, the live perception driver or Vision inference. The answer flow uses
  fixture perception, voice and answers.
- Recording seeds one tracked CPU frame after tracking pre-roll. The simulated
  Canvas uses its footprint to display stripes and freezes the tip and ring.
  The fixture predates mesh anchors. Debug saves a classified synthetic room
  beside the replay to exercise the native Metal viewer and cutaway on simulator.
  After Stop the smoke test waits for the Metal completion and the fixture's
  upload acknowledgement, drags and recenters the view. On the Debug build
  board only, tapping the progress line advances through confirmed upload,
  alignment, first model and a final stage with no fraction. Each gets a
  screenshot. This exercises the grey surface and path. Published GLB swaps,
  frame pacing, energy and upload throughput need device checks.
- Camera timelines use one date; UIKit/SwiftUI animations and haptics are disabled.
  Capture screens refresh once. Replay uses a still image. Standalone developer probes
  and the hardware training benchmark are disabled.
- Cesium is created and loaded when its screen opens. The test session forces bundled
  resources, bundled Natural Earth imagery and ellipsoid terrain; no online map providers
  or heap polling. Its clock stops, flights are instant and rendering is on request.
  The fixture hides WebKit descendants from accessibility snapshots while the native
  controls remain available. The empty-globe test requires a single hittable Back
  button and verifies that tapping it returns to the camera.
- Captures and upload state live in Application Support/UITest/{Captures,Uploads}.
  `-uiTestResetCaptures` clears only that isolated inventory before launch. The harness
  uses it by default; omit it for a relaunch/resume test. `-uiTestGlobeEmpty` selects the
  existing empty-site fixture. Both flags require `-uiTestFixture`.

### In-process fixture API

`LaunchMode.current.captureAPI` selects `InProcessFixtureCaptureAPI` behind
`FixtureCaptureServing`, only in Debug UI-test mode. This is the chosen API stub:
`CaptureUploadQueue` uses it for store/refine, and the capture catalog refresh uses
it for status. It constructs no URLSession or background upload. Site selection and
globe snapshots use `FakeGlobeDataSource`. These fixtures need no credentials.
Only the full suite's `testSettingsAndKeychainSignIn` enters and removes a token.
The simulator has intermittently kept the Sign in label after tapping. The test
still requires Saved. Unsigned Debug UI tests use a process-local token store.
Verify actual Keychain writes separately on a signed device.

Store writes the real durable `UploadState` to the isolated upload folder, with
`storedInCloud=true`, no job, and catalog status `not-started`/empty jobs. The real
status presentation therefore shows **Stored in cloud** and enables **Refine in cloud**.
Only the explicit Refine confirmation calls `refine`; the stub persists a fixed job
ID and immediately returns **Ready** on the next status read. Repeated calls and
relaunches retain that result until an explicit fixture reset. No timer advances the
server state, no cloud job is queued and no production API is contacted. Unit tests
cover the complete stored/refine/ready transition and reload from disk. Real multipart
transfers, retry budgets and cloud progress remain device/service gates.

The production-provider probe uses `-uiTestFixture production-providers`: it keeps
quiet rendering and the recorded still while resolving real camera providers. It
checks that selection through Debug's `settings.providers` accessibility value.
It starts no camera, voice or inference work, and its capture/catalog entry points
still select the in-process API. This is a selection check; the Linux default-mode
regression test separately verifies that ordinary launches select no fixture client.

The existing UI tests use `home.record`, `scan.stop`, `scan.tip`, `fixture.still`,
`scan.mesh`, `upload.done`, `upload.complete`, `home.captures`, `home.globe`,
`home.settings`, `ask.microphone`, `answer.pin.1` and `entity.card`. Capture screens
provide `capture.row.<local-id>`, `capture.detail`, `capture.status`, `capture.refine`,
`capture.share`, `capture.delete`, `capture.cancelDelete`, `capture.confirmDelete` and `capture.openGlobe`.
The globe provides `globe.scanPicker`, `globe.scan.<capture-id>`, `globe.empty` and
`globe.back`. In Settings, `settings.account` reveals `settings.token`, `settings.signIn` and
`settings.signOut`. Other controls include
`settings.liveSplat`, `settings.server`, `settings.providers` and the test-mode `settings.back`.
`ci_scripts/test_ui_tests.py` checks the identifiers used by XCUITest against app/module
accessibility declarations, including generated identifiers.

### PhoneTrain seam and adding the later flow tests

`PhoneTrain.PhoneTrainingSession` is a Sendable protocol for progress, lifecycle,
run/result, preview image and cleanup. `DevicePhoneTrainingSession` adapts the existing
`PhoneTrainer` actor; the real trainer's implementation and API are unchanged.
`PhoneTrainingFactory.make(outputDirectory:real:)` is the app selection point. Its
real-construction closure is evaluated on ordinary launches. Only a Debug UI-test
launch selects `FixturePhoneTrainingSession`, with a PNG decoded from the fixture's
still. There is no persisted setting or provider-menu choice for the fake.

The fake has three finite steps, emits `TrainProgress` with a Simulated message,
returns the same PNG on preview requests and writes a fixed one-Gaussian `trained.ply`
result marked `simulated=true`. It uses no Metal, training dataset preparation,
timer or sleeps. Pause/inactivity wait on continuations; resume, cancellation and
close wake them. The UI must label this output Simulated. The real adapter exports
after a finished run and forwards lifecycle controls. Its `previewImage()` returns
nil: native preview consumers keep using `trainer.submitPreview(...)` and await the
submission's `waitUntilReady()` before presenting the surface.

The train/result/in-place/refine UI is being built separately. Add its tests after
those screens and identifiers land:

1. Route the new training screen's construction through `PhoneTrainingFactory.make`.
   Pass a closure that prepares the real dataset and returns
   `DevicePhoneTrainingSession(trainer: ...)`. Keep output outside the immutable
   capture bundle, for example beside Captures in `PhoneTrain/<capture-id>` under the
   same storage root. Start observing `progress()` before calling `run()`; use
   `previewImage()` for the fixture and the native preview seam on a real phone.
2. Forward scene activity to `setActive`, user controls to pause/resume/cancel, and
   await the running task before `closeAndCleanup`. Present `PhoneTrainingResult.ply`
   through the result/in-place UI, preserving its Simulated label. In-place fixture
   viewing must keep the still-camera path instead of starting a second AR session.
3. Keep cloud storage/status/refinement routed through `CaptureUploadQueue` and the
   existing catalog refresh seam. Do not create a separate transport in the new UI.
   Upload alone must leave the stub Stored in cloud; the confirmed Refine action
   deterministically makes it Ready. Derive `captures.badge.*` from that same status.
4. Add the agreed `train.*`, `result.*`, `inplace.*`, `refine.*` and
   `captures.badge.*` accessibility identifiers to the actual controls. Check each
   literal identifier against source, and extend the identifier audit's prefix list.
   The current app still uses `capture.refine`; update the audit and any callers if
   the new UI replaces it.
5. Extend `HexUITests` using `launchFixture()`, `visible`, `tap` and `screenshot`:
   scan → stop → train → result → view in place → confirmed Refine → capture badge.
   Wait for identifiers/state predicates, attach a screenshot at every transition,
   and assert the Simulated label and final Ready state. Test cancel/resume separately;
   for relaunch persistence use `launch("yard-small", resetCaptures: false)`.
6. Run the relevant Linux seam tests and identifier audit, then run `FULL_UI_TESTS=true python3 apps/ios/ci_scripts/ui_tests.py` on
   macOS. Inspect `ios-ui-screenshots` and the xcresult even on failure. Keep the
   600-second per-test limit and require both package shards and UI success before upload.

For the bundled globe's browser acceptance on a separate port:

```bash
E2E_PORT=5287 heavy pnpm e2e --config src/globe-embed/playwright.config.mjs
```

This blocks online imagery, checks that the bundled Natural Earth globe still renders,
asserts no ion evaluation-token requests, and saves phone-sized screenshots under
`test-results/globe-embed`. SwiftUI layout, Keychain writes, file-origin WebKit workers,
real ion entitlements, private bucket CORS and LiDAR recording still need the Apple
simulator/device gates. API references were checked against Apple's
[image generator documentation](https://developer.apple.com/documentation/avfoundation/avassetimagegenerator)
and [test attachment documentation](https://developer.apple.com/documentation/xctest/xctattachment).

## Smooth scan preview and capture gate

See [scan preview verification](Modules/LiveSplat/TESTING.md) for the GPU/phone
acceptance checklist and the distinction between measured pure CPU admission and
unmeasured device GPU/frame-rate targets. The shared-session App path records at
15 Hz; the delegate only admits and hands off immutable frames. AppSupport's
`ScanPerformanceTests` runs the five-minute synthetic 60 Hz/15 Hz workload under
XCTest on Linux and in the existing simulator package-test job. `ScanCodecTests`
checks real HEVC decoded counts against frame/depth metadata on Apple platforms.

Run every module and App package sequentially through `heavy`, with `--jobs 1`,
`--scratch-path ./.swift-scratch/<Name>` and `TMPDIR="$HOME/.cache/tmp-ios-mesh"`. Then run:

```bash
(cd tools/pipeline && uv run --no-sync pytest -q tests/test_capture_bundle.py tests/test_fixture_bundles.py)
python3 -m unittest discover -s apps/ios/ci_scripts
python3 -m unittest discover -s .github/scripts
rm -rf ./.swift-scratch ./.tmp-test
pnpm format:check
```

Device-only acceptance still includes sustained 60 Hz display, ≤0.5 ms delegate
latency under load, memory plateau, thermals, quality recovery, alignment/occlusion,
visual density and real-bundle frame counts. Linux cannot substitute for these checks.

## Phone training Build A

Run the portable PhoneTrain tests after the setup above. Use the same temporary
directory and job limit as the other mesh checks.

```bash
heavy swift test --package-path apps/ios/Modules/PhoneTrain \
  --scratch-path "$PWD/.swift-scratch/PhoneTrain" --jobs 1 --disable-sandbox
```

Settings → Testing → **Benchmark train** is present only with
`hex.testflight.debugEnabled`. It measures the latest finalized local capture,
not a replay provider. Reports go to Documents and can be shared; PLY/checkpoints
live beside Captures in Application Support/PhoneTrain. Preset time budgets,
quality, actual cap growth, memory headroom, thermal handling and checkpoint
recovery remain phone measurements. See the [module README](Modules/PhoneTrain/README.md)
for the sweep, complete Apple-only inventory, pinned source API references and
phone acceptance steps.

On the phone, use the post-scan card or More → Scan options to train the same 4K
scan with Quick and Best. Check Best starts at 480 × 270, reaches 960 × 540 at
step 3,000 and finishes 5,000 steps including evaluation, export and result
display. Record available process memory at session creation and peak
footprint. A plan estimate at or above 70% of available memory should show
**Not enough memory for Best** and offer **Try Quick**. Check both retry paths.
The 600-step benchmark uses a different schedule.

Set a short Auto-Lock interval. Leave the ready scan screen open, record, then
train for longer than the interval. Each active screen should stay awake.
Check the prior setting returns on navigation away, save, failure, cancellation,
pause, cooling and background. Resume to check the timer is acquired again.
Check idle training choices and completed results can dim.

## Mesh scan and native viewer

Run the package commands above sequentially through `heavy` with `--jobs 1`.
Capture covers the instantaneous rotation limit and motion cue. LiveSplat covers
world voxel deduplication, fading, classification, finite slabs, picking, stable
radix sorting and cloud placement. AppSupport covers sidecar isolation, deletion,
source selection, admission during a stalled mesh worker, and UI source guards.
Its 30 and 60 fps wall replays sweep sideways at 0.3 m/s from 1.2 m away.
At 4K and 1/250 s the fixed-height 20°/s turn earns partial credit. The
80°/s turn must earn none. A short 0.2 m/s sweep without rotation earns centre
credit while Slower is visible. The seven-second tracked sweep adds ±20 cm
of height variation and phone tilt. All five wall points must clear for both
starting phases. Turning in place changes sharpness and visibility but supplies
no new viewpoint.

LiveSplat also compares K = 3 and K = 4 over 1,080 six-second passes at
0.3 m/s. It varies wall distance (0.8, 1.2, 1.5 m), mean height offset
(−10, 0, +10 cm), vertical motion period (1, 1.5, 2, 3, 4 s) and 24 phases.
This geometry-only sweep assumes sharp views at 12 Hz. Inspect the printed
counts. K = 3 should clear more passes, and no half-pass should clear.
Linux also checks the first missing view, nearest open sector, tabletop and
wall directions, distance-only hints, temporal smoothing and the 20-byte
scan vertex. AppSupport checks depth, winding and blur for distant hits.
Run `python3 apps/ios/ci_scripts/packages.py check` to audit Apple-only markers.

On Metal, `coverageReachesStripePixels` reads back two adjacent lines and
their gap through all four fade steps. `MeshFadeMetalTests` also samples
the dimmed background, white edges, red contour and dots. A quarter second
must move the stripe notches four pixels right, or up after a 90° rotation.
Reduce Motion and unobserved patches must stay still.
`coveredFacesPreserveCameraAndHideRearStripes` checks exact camera pixels
on BGRA8, sRGB, RGBA16Float and supported 10-bit XR targets, including
overlapping foreground and rear faces.
Separate tests check scaled input, a shader-write-only target and unknown format passthrough.
A separate Metal test reads back the centre pixel before and after the wall cut
for both an original Gaussian and a merged parent, reusing the published order.
The unhosted package tests give the renderer a 512 MiB memory budget because
[`os_proc_available_memory`](https://developer.apple.com/documentation/os/os_proc_available_memory)
can return zero outside an app. Actual allocations still depend on the fixture
size and Metal buffer limits. The app always checks process headroom.

### Capture compatibility and measurement

Apple describes [4K video in ARKit 6](https://developer.apple.com/videos/play/wwdc2022/10126/),
[scene reconstruction support](https://developer.apple.com/documentation/arkit/arworldtrackingconfiguration/scenereconstruction)
and [resetting only the mesh](https://developer.apple.com/documentation/arkit/arsession/runoptions/resetscenereconstruction).
These and the local API audits give no per-format guarantee for classified
reconstruction plus raw and smoothed depth on a 15 Pro. Validate the combination
on real hardware. Start applies reconstruction to a copy of the running
configuration, keeping the video format and both depth semantics. Before writer
admission the depth probe must pass. A session error, image-size mismatch or
rejected depth probe with mesh retries without mesh first. Only the original
4K probe without mesh can persist a format fallback. If reconstruction is
unavailable or no drawable mesh arrives within two seconds, check for coloured
depth discs. Never reset the tracking origin during an admitted recording.

1. On iPhone 15 Pro and newer, compare five-minute recordings with Live splat
   off and on. Verify 3840 × 2160 where supported, paired raw/smoothed depth
   and confidence, pose, exposure and timestamps for every decoded sample.
   Compare 15 Hz admission, codec backpressure, gaps, memory and thermal state
   to a mesh-disabled run. A stalled worker test cannot establish zero drops.
2. Scan white, dark and red surfaces under different lighting. Check alignment,
   occlusion and readability. At full need, look for 55% camera brightness,
   opaque red stripes 4 drawable pixels wide every 16 pixels, a 1.5 px white
   edge at 75% opacity and a 2 px solid red contour where need crosses ⅛.
   Watch the overlay fade to the exact camera image on completed patches.
   Verify TestFlight shows no Vision or pipeline diagnostics.
   - Before the first useful view, expect static 45° stripes. Turn quickly,
     then hold still. Repeats, blur and duplicate seams must earn no extra credit.
   - Aim straight at a fresh wall from beyond 2.5 m. White-edged red dots
     (3 px radius) ask for a closer view. Move inside 2 m and sweep sideways
     with natural height variation. Leave a sector open on the left and
     approach it. Check the notches move left along the stripes.
   - Circle a table with the phone 65 cm above the top and 80 cm from the
     centre horizontally. Check the centre keeps asking for a move up and
     over the table until seen from above. Check for flicker as bins change.
   - Toggle Reduce Motion during the scan. Direction should follow the view
     with the crawl stopped. Turn it off and check one period per second.
     Inspect a small object from both sides at object height. Start a second
     scan and check for stale anchors and directions.
3. Inspect `Application Support/ScanData/<local-id>/mesh.ply` and
   `coverage.jsonl`. Binary little-endian PLY stores world XYZ floats and
   three uint indices plus an ARKit classification byte per face. Each JSON
   line has `key`, `centre`, `normal`, `binWeights` and `filledBins`. The seven
   weights store the strongest sharp sample per bin. The integer mask uses
   bit 0 for centre and bits 1–6 for the ring in increasing azimuth, matching
   the array indices. A zero mask can still have weak views. These fields
   replace the old `weightedViews` and `spreadDegrees` scores.
   Join locally by capture ID for holdout PSNR analysis. Both files are
   deleted with the local scan. Neither enters the manifest or `capture.hexcap`.
   The API registers that one archive and pipeline normalization rejects
   unreferenced inventory. A failed sidecar write leaves recording valid.

In Console, filter subsystem `Hex` and category `ScanMesh`. Save the source and
target Metal format IDs, sizes and usage flags logged on layout changes. During
the sweep, compare the once-per-second cue blur, sensor focal length, shutter
and centre depth (zero means unavailable) with the submitted vertex count
whose fade is below one. This count includes offscreen vertices in drawn batches.
It measures the uploaded data, not visibility or GPU completion. Compare with
the per-frame `exposureDurationS` in the recording and the local coverage log.

The worker accepts at most one retained frame at 12 Hz, processes up to 16,384
vertices for observation per update across the nearest 512 mesh anchors, and
caps preview submission at 200,000 vertices. Oversized anchors rotate through
triangle batches. The draw pass refreshes cached vertex fades from the same
world cells, including seams shared with other batches. The 5 cm map retains
up to 200,000 depth-confirmed cells in range. At capacity a new sample can
replace a cell last seen more than five seconds ago. The first accepted ray
fixes the voxel's normal. Azimuth starts on world up crossed with that normal
(use world −Z instead of up when |normal.y| ≥ 0.95). It increases toward the
normal crossed with the first tangent. The six 60° sectors start at 0°, so
a horizontal wall sweep can cross a boundary with modest height changes.

Centre includes rays within 25° of the normal. The ring extends to 65°,
effectively 60° under the incidence gate. Weight is 1 through 1.5 m and
falls linearly to zero at 2.5 m. A bin fills at weight ≥ 0.5. Fade is
`1 - (centre + min(3, filled ring sectors)) / 4`. Even six ring sectors
leave a quarter of the stripe strength until a head-on view arrives.

Hints use the same 16,384-vertex observation budget. A sharp, depth-confirmed
ray gets dots only if the same angle at full weight would reduce need. The
default bin threshold still admits views through 2 m. Distant hits outside
the coverage map can show dots without allocating a cell. Otherwise target
the normal first, then the nearest unfilled sector centre at 42.5° from
the normal. The movement vector runs from the camera to that ray at the
current radius. Matching vertices in the same voxel blend directions with
a 0.20 s time constant. The extra four bytes hold signed XYZ and a dot
flag. Each draw projects the vector with the current matrix and normalizes
the interpolated direction. The saved viewer keeps its 16-byte vertices.

Coverage requires less than 3 px
of estimated smear per vertex. It scales the displacement between consecutive
sensor projections by exposure time divided by the frame interval. During a
tracking sweep, rotation and translation can partly cancel. The separate motion
cue still adds their magnitudes and uses 1 px for steady and 3 px for too fast.

### Viewer acceptance

In Places → a place, orbit with one finger, pan with two, pinch to
zoom and double-tap a visible surface. With a finished model and a local mesh,
check that the finished result opens first. On a cloud GLB, move the camera,
turn on More → Expert → View → Walls and turn it off. Check that every material
changes sides together and the camera stays put. Repeat on a partial wall and
a past mesh in Activity. Phone USDZ models and mirrored scenes stay whole
without Walls. Check the standalone viewer and After Stop keep their imported
materials.

On a classified LiDAR mesh, check wall cuts
from every side, inside and above, including a room offset from world zero.
The floor stays visible. The viewer groups classified triangles and takes up
to 16 outward-facing finite slabs with a 12 cm half-thickness. The floor
centroid defines the inside of a single room, with the session origin as
fallback. Complex multi-room geometry can need more precise segmentation.

The local mesh appears while a ready capture's `captures/{id}/splat.ply`
downloads to a temporary file. The viewer maps the canonical ENU PLY and
transforms centres and axes by the inverse of verified
`metadata.entityPlacement.placement`. Missing or unverified placement still
opens the splat upright. Phone splats and unaligned cloud splats have no Walls
switch. Test offline fallback, retry and the
real signed redirect. The download still happens on a cache hit.

### Large saved scans

From the repository root on Linux, run the normal LiveSplat suite above and
then this opt-in scale test. Allow about 3 GB of free temporary disk space.

```bash
. ~/hw-tools/swift/env.sh
export TMPDIR="$HOME/.cache/tmp-ios-mesh" HEAVY_CPUS=4
mkdir -p "$TMPDIR" .swift-scratch
SPLAT_SCALE=1 heavy swift test --package-path apps/ios/Modules/LiveSplat \
  --scratch-path "$PWD/.swift-scratch/LiveSplat" --jobs 1 --disable-sandbox \
  -c release --no-parallel --filter 'streamedFiveAndTwentyMillion|linuxCPUReferenceSort'
```

The fixtures stream 4,096 rows at a time into temporary binary PLY files.
The test measures ingestion through cache publication, verifies all 5M and
20M leaf records, then measures selection over 120 poses at a simulated
512 MiB available. The separate 1M CPU radix measurement is a reference.
Linux cannot measure Metal sort or frame time.

- Inspect `Application Support/ScanData/<local-id>/splat.lod`. It is replaced
  atomically, outside the capture archive, and removed with the scan. Reopen
  unchanged data, then change just the PLY content at the same URL or just
  the placement. Both changes must invalidate the index. Apple uses SHA-256
  over the PLY. Linux exercises invalidation with a portable full-file hash.
- Leaves contain up to 16,384 original records each. Internal chunks store
  opacity-weighted means and diagonal second moments on an 8 × 8 × 8 grid.
  Inspect near detail, distant silhouettes and transitions across chunk
  borders. Frustum tests include Gaussian extent. A projected cell diagonal
  above one pixel requests refinement. The largest errors get priority.
  Double-tap picking reads full-detail leaves, respecting the same cuts.
- A GPU record uses 32 bytes for float XYZ, RGBA8, six half-precision
  covariance factors and a float scale. For N resident records, budget two
  geometry/order pairs, two key/index scratch arrays and 16 counters per
  256-record group plus totals. This takes `88*N + 64*(ceil(N/256)+1)`
  bytes before allocation rounding. Capacity uses a conservative 89 bytes
  per record plus 128 bytes, leaving at least half of
  `os_proc_available_memory()` and at least 256 MiB free. Each geometry
  buffer holds at most half the points, rounded up. For example, with 2 GiB
  available and a 256 MiB buffer limit, capacity is 12,064,513. Check actual
  headroom, mapped pages, memory pressure and thermal behaviour on iPhone 15 Pro.
- Orbit, pan, pinch and toggle the house icon. Projection follows each draw.
  Movement over 2 cm or rotation over 1° from the published pose, or a
  viewport change, schedules selection and a stable eight-pass GPU radix
  sort. A separate queue prepares the inactive pair. Draws use the last
  completed pair. Clipping alone must cause no sort. Inspect GPU captures for
  slot reuse, idle redraws and recovery after fast changes. Draws over 1/60 s
  cut the next movement's budget. Thirty fast frames allow recovery.
- On Metal hardware, run LiveSplat tests to compare sorted indices across
  ties, partial groups and multiple prefix tiles. Use a release test plan
  with `SPLAT_METAL_PERF=1` and parallel testing off for the timing tests.
  After one warm-up they check p90 across ten GPU samples. The 1M sort
  target is six refresh intervals (100 ms) on a Metal Mac or iPhone.
  The 1M draw target on iPhone is one interval (16.67 ms) at 1024 × 1024.
  These are acceptance targets. Also profile end-to-end gesture latency,
  60 Hz presentation, cold and warm loading, and sustained 10M+ scans on device.

Run HexUITests on macOS as above. Inspect **Mesh coverage**, **LiDAR mesh**,
**Dollhouse**, **Focus** and **Orbit** attachments. The scan uses `scan.mesh`.
The viewer flow waits for `viewer.screen` and `viewer.canvas` on entry, then
`place.more`, `viewer.cutaway`, `viewer.center` and `place.back`. These simulated screens exercise the real
viewer and the fixture scan layout. Verify actual camera stripes separately.
