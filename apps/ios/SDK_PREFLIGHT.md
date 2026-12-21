# Rebuilt UI SDK pre-flight

Reviewed 2026-11-19, baseline `1f3f77ba3..cd498d4cf`, plus the two expression
simplifications below. Review mode: self; compile correctness only. No Git writes
or CI dispatches. This host runs Swift 6.2 on Linux and has no Apple SDK.

No additional definite initializer, argument-label, access-control or concurrency
error was established. This is a source/documentation review, **not an iOS 26
type-check or Metal compilation**. Apple's live documentation now includes newer
SDK declarations; availability and older overloads/examples were considered.

## Changes

- `App/CameraScreen.swift`: evaluate the listening waveform's phase and `CGFloat`
  height before passing the height into the nested view builder. This reduces
  inference within `TimelineView` / `ForEach` without changing the formula.
  [TimelineView initializer](<https://developer.apple.com/documentation/swiftui/timelineview/init(_:content:)-67h35>),
  [frame dimensions](<https://developer.apple.com/documentation/swiftui/view/frame(width:height:alignment:)>).
- `Modules/LiveSplat/Sources/LiveSplat/MetalPreview.swift`: separate pixel radius,
  point radius and the final `CGFloat` clamp. Multiplication/division order and
  the existing 2–14 bounds are preserved; no tolerance was changed.
  [CGContext ellipse](<https://developer.apple.com/documentation/coregraphics/cgcontext/fillellipse(in:)>).

These are preventive inference simplifications requested by the brief. The
original isolated arithmetic expressions also type-check on Linux; no Apple
compiler timeout is claimed to have been reproduced.

## File-by-file coverage

Every Swift file from `git diff --name-only 1f3f77ba3..HEAD -- '*.swift'` is listed.
Repeated framework overloads are consolidated. The earlier
[App API inventory](App/APPLE_API_AUDIT.md) supplies the common layout, gesture,
AR recorder and Foundation symbol index; its linked symbol pages were revisited.
The following table covers the rebuilt UI and the additional changed files.

| File relative to `apps/ios`                                   | Review result                                                                                                                                                                                                                                  |
| ------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `App/ARCameraView.swift`                                      | ARView initializer, representable witnesses, permission await and AR session delegate signatures match. Main queue delegate and preconcurrency conformance retained.                                                                           |
| `App/CameraActions.swift`                                     | ARView.project, frame transform, impact feedback and UIKit geometry uses checked. Camera model/tasks remain MainActor; detached operations capture immutable frame transfer or Sendable data.                                                  |
| `App/CameraScreen.swift`                                      | Both TimelineView schedules, geometry, shapes, gestures, actions, sheets, tasks, scene changes, toolbars, progress, images, VideoPlayer/AVPlayer and site-picker calls checked. Waveform expression split.                                     |
| `App/DebugMenu.swift`                                         | Navigation destinations, picker bindings, file importer and single-URL result match. URLProtocol overrides/client callbacks and stream reading match; fixture subclass retains its existing unchecked Sendable conformance.                    |
| `App/HexApp.swift`                                            | App lifecycle adaptor and background-session delegate signature match. Completion stays in a MainActor object captured by a MainActor Sendable callback.                                                                                       |
| `App/HomeScreen.swift`                                        | NavigationStack/NavigationLink, ShareLink URL/custom label, confirmation dialog, refreshable, tasks, secure field/focus/submit, menus, image generation and replay signatures checked. UI state remains MainActor; detached rows are Sendable. |
| `App/SharedSessionRecorder.swift`                             | AV writer/input/adaptor, callback finishWriting, CMTime, CoreVideo and Core Location calls checked. Only the continuation enters the Sendable writer callback. Disk finalization crosses to actors with Sendable values.                       |
| `App/Support/APICredentials.swift`                            | All four SecItem functions, CFDictionary/CFTypeRef result bridging, OSStatus and accessibility constant match. Computed query creates local dictionaries.                                                                                      |
| `App/Support/BackgroundWriter.swift`                          | NSLock.withLock and continuations match. Mutable state remains lock protected; the worker and disk writer are actors. Linux compiled/tested.                                                                                                   |
| `App/Support/CaptureFlow.swift`                               | Date and formatted-duration uses checked; enum is Equatable/Sendable. Linux compiled/tested.                                                                                                                                                   |
| `App/Support/CapturePreview.swift`                            | UIImage constructors/JPEG encoding and AVAssetImageGenerator async image tuple match. Detached reads/writes return Data/Void; UIKit stays MainActor.                                                                                           |
| `App/Support/CaptureUploadQueue.swift`                        | Detached filesystem/archive work captures Sendable values and returns an actor. Actor calls are awaited; background completion is MainActor/Sendable. Linux compiled/tested.                                                                   |
| `App/Support/FixtureCaptureRecording.swift`                   | Filesystem/JSON calls and disk actor hops checked. Detached packets contain Sendable frame/data values. Linux compiled/tested.                                                                                                                 |
| `App/Support/LocalCaptures.swift`                             | Filesystem/JSON/URL uses checked; captures and details are Sendable. Linux compiled/tested.                                                                                                                                                    |
| `App/Support/PieceProviders.swift`                            | Registry/probes/preferences are MainActor. Fixture stream captures URL/continuation and cancels via a Sendable task handle. App-facing module constructors checked. Linux compiled/tested.                                                     |
| `App/Tests/BackgroundWriterTests.swift`                       | Continuations and test actors compile; new metadata write awaits disk actor. Linux tests pass.                                                                                                                                                 |
| `App/Tests/LiveSplatWiringTests.swift`                        | MainActor preference/renderer construction and public module access compile. Linux tests pass.                                                                                                                                                 |
| `App/Tests/PieceProvidersTests.swift`                         | MainActor registration closures and protocol conformances compile. Linux tests pass.                                                                                                                                                           |
| `App/Tests/ReleaseFlowTests.swift`                            | Upload actor/UI queue boundaries, fixture recording and filesystem calls compile. Linux tests pass.                                                                                                                                            |
| `Modules/ARAnswer/Sources/ARAnswer/ARAnswer.swift`            | Public evidence-fact initializer and value properties compile; Foundation only. Linux tests pass.                                                                                                                                              |
| `Modules/ARAnswer/Sources/ARAnswer/EntityCard.swift`          | Public initializer includes optional pin/ask callbacks and required close callback. Button/Label/Text/shape APIs checked; view and callback creation remain MainActor.                                                                         |
| `Modules/ARAnswer/Tests/ARAnswerTests/ARAnswerTests.swift`    | New value-model evidence assertions compile and pass on Linux.                                                                                                                                                                                 |
| `Modules/Globe/Sources/Globe/CatalogState.swift`              | JSON decode/awaited transport matches; status/site properties and fetch are public. Linux tests pass.                                                                                                                                          |
| `Modules/Globe/Sources/Globe/CesiumGlobeView.swift`           | WKWebView JavaScript callback uses arguments:in:in:completionHandler:. WebKit delegates, representable and UIView hooks checked; session stays MainActor.                                                                                      |
| `Modules/Globe/Sources/Globe/GlobeBridge.swift`               | URL resolution and public Sendable bridge structures compile; no UI/actor crossing introduced. Linux tests pass.                                                                                                                               |
| `Modules/Globe/Sources/Globe/GlobeData.swift`                 | Foundation network/URL/JSON calls checked. Public catalog types and source protocol are Sendable. Linux tests pass.                                                                                                                            |
| `Modules/Globe/Sources/Globe/GlobeView.swift`                 | Menu/picker/List/task/sheet forms checked. MapPolygon, Annotation, MapContent styling, controls and MKPolygon pointer initializers checked. UIKit/Safari wrapper stays on representable actor.                                                 |
| `Modules/Globe/Tests/GlobeTests/BridgeTests.swift`            | Foundation round-trip/URL and bridge assertions compile and pass on Linux.                                                                                                                                                                     |
| `Modules/Globe/Tests/GlobeTests/CatalogStateTests.swift`      | Transport actor and public catalog methods compile and pass on Linux.                                                                                                                                                                          |
| `Modules/Globe/Tests/GlobeTests/WebKitBridgeTests.swift`      | MainActor WebKit calls checked; task-group children capture only a Sendable stream. Still explicitly disabled for lack of a package-test app host.                                                                                             |
| `Modules/LiveSplat/Sources/LiveSplat/LiveSplat.swift`         | Public coverage hint/renderer values compile and pass Linux tests. No Apple-only call in this file.                                                                                                                                            |
| `Modules/LiveSplat/Sources/LiveSplat/MetalPreview.swift`      | UIView drawing, CADisplayLink, MTKViewDelegate, default library/pipeline/buffer/encoder/command APIs checked. Driver stays MainActor; no Metal completion captures. Radius expression split.                                                   |
| `Modules/LiveSplat/Tests/LiveSplatTests/LiveSplatTests.swift` | New gap-hint assertions and existing numeric tests compile and pass; bounds/tolerances retained.                                                                                                                                               |
| `Modules/Perception/Sources/Perception/FixtureReplay.swift`   | Existing split Float16/transform expressions and Sendable snapshot construction compile. Linux replay/geometry tests pass.                                                                                                                     |
| `UITests/HexUITests.swift`                                    | XCUIApplication launch/terminate/launchArguments, queries/predicates, waits, taps/press/typeText, screenshot attachment/name/lifetime/add and async setup/teardown signatures checked. Class isolation supplies MainActor.                     |

`Canvas`, `Gauge`, `ContentUnavailableView` and `sensoryFeedback` do not occur in
these changed Swift files. Progress uses `ProgressView()` and a custom shape ring.

## Additional signature references

- SwiftUI presentation/navigation:
  [Boolean sheet](<https://developer.apple.com/documentation/swiftui/view/sheet(ispresented:ondismiss:content:)>),
  [item sheet](<https://developer.apple.com/documentation/swiftui/view/sheet(item:ondismiss:content:)>),
  [Boolean destination](<https://developer.apple.com/documentation/swiftui/view/navigationdestination(ispresented:destination:)>),
  [ShareLink URL example](https://developer.apple.com/documentation/swiftui/sharelink),
  [confirmation dialog](<https://developer.apple.com/documentation/swiftui/view/confirmationdialog(_:ispresented:titlevisibility:actions:message:)>).
- SwiftUI lifecycle/input:
  [task and defaulted parameters](<https://developer.apple.com/documentation/swiftui/view/task(id:name:priority:file:line:_:)>),
  [refreshable Sendable handler](<https://developer.apple.com/documentation/swiftui/view/refreshable(action:)>),
  [two-value onChange](<https://developer.apple.com/documentation/swiftui/view/onchange(of:initial:_:)-4psgg>),
  [SecureField](https://developer.apple.com/documentation/swiftui/securefield),
  [FocusState binding](<https://developer.apple.com/documentation/swiftui/view/focused(_:)>).
- Video/AR:
  [async image generation](<https://developer.apple.com/documentation/avfoundation/avassetimagegenerator/image(at:)>),
  [VideoPlayer](<https://developer.apple.com/documentation/avkit/videoplayer/init(player:)>),
  [ARView projection](<https://developer.apple.com/documentation/realitykit/arview/project(_:)>),
  [finishWriting Sendable callback](<https://developer.apple.com/documentation/avfoundation/avassetwriter/finishwriting(completionhandler:)>).
- Security:
  [copy](<https://developer.apple.com/documentation/security/secitemcopymatching(_:_:)>),
  [update](<https://developer.apple.com/documentation/security/secitemupdate(_:_:)>),
  [add](<https://developer.apple.com/documentation/security/secitemadd(_:_:)>),
  [delete](<https://developer.apple.com/documentation/security/secitemdelete(_:)>),
  [after-first-unlock accessibility](https://developer.apple.com/documentation/security/ksecattraccessibleafterfirstunlockthisdeviceonly).
- WebKit/maps:
  [callback JavaScript labels](<https://developer.apple.com/documentation/webkit/wkwebview/callasyncjavascript(_:arguments:in:in:completionhandler:)>),
  [MapPolygon](https://developer.apple.com/documentation/mapkit/mappolygon),
  [MapContent stroke](<https://developer.apple.com/documentation/mapkit/mapcontent/stroke(_:linewidth:)>).
- UI testing:
  [XCUIApplication](https://developer.apple.com/documentation/xcuiautomation/xcuiapplication),
  [predicate query](<https://developer.apple.com/documentation/xcuiautomation/xcuielementquery/matching(_:)>),
  [screenshot attachment](<https://developer.apple.com/documentation/xctest/xctattachment/init(screenshot:)>),
  [MainActor async setup/teardown](https://developer.apple.com/documentation/xctest/set-up-and-tear-down-state-in-your-tests).

## Metal, project and workflow

Both `LiveSplat.metal` and `SubjectHighlight.metal` were read. Kernel buffer and
texture attributes, thread/device/constant address spaces, scalar dual-number
operators, texture read/write/sample calls, sampler syntax, precise math and the
safe math pragma agree with the
[Metal language specification](https://developer.apple.com/metal/Metal-Shading-Language-Specification.pdf).
The removed coverage decoration leaves unused parameters, not a signature mismatch.
The Swift driver still binds the same buffer indices. Shader resources use SwiftPM
processing and are loaded with
[makeDefaultLibrary(bundle:)](<https://developer.apple.com/documentation/metal/mtldevice/makedefaultlibrary(bundle:)>).
Neither shader has been compiled here.

The [XcodeGen specification](https://yonaskolb.github.io/XcodeGen/Docs/ProjectSpec.html)
confirms `bundle.ui-testing`, source-relative exclusions and scheme test targets.
`HexUITests` depends on `Hex`, sets `TEST_TARGET_NAME: Hex`, builds for test and has
a Debug test action. `App/Package.swift`, `Tests/**` and root `*.md` are excluded
from the app source entry; all current App Markdown files are at that root.
Assets remain in the App source tree. The post-build fixture is copied only for
Debug. Privacy keys, generated Info.plist, public service substitutions, iPhone
device family and portrait orientation are consistent with the sources.

`ui_tests.py` selects an available iPhone UDID using the package-test policy and
passes it to `xcodebuild test -project Hex.xcodeproj -scheme HexUITests`, with
Debug configuration, derived-data and result-bundle paths, four jobs and serial
testing. Old results are deleted before the run. Workflow artifact paths match
the script's absolute paths. Export uses the modern command:

```sh
xcrun xcresulttool export attachments --path apps/ios/build/HexUITests.xcresult \
  --output-path apps/ios/build/ui-screenshots
```

[Apple's xcresulttool release notes](https://developer.apple.com/documentation/xcode-release-notes/xcode-16_3-release-notes)
identify the modern attachments command separately from legacy object export.
Export and artifact steps run with `always()`; manually added screenshots use
`keepAlways`. No workflow or project correction was warranted. Actual XcodeGen
generation, installed simulator availability and CLI execution remain untested here.

## Validation

After the Swift edits, the five changed packages passed serially under `heavy`, using:

```sh
. ~/hw-tools/swift/env.sh
mkdir -p .tmp-test-r5
TMPDIR="$PWD/.tmp-test-r5" heavy swift test --package-path apps/ios/Modules/LiveSplat \
  --scratch-path ./.swift-scratch-r5/LiveSplat --jobs 4
```

The same command was run for `Globe`, `ARAnswer`, `Perception` and `App` (scratch
name `AppSupport`). Results: Globe 16, LiveSplat 39, ARAnswer 6, Perception 17,
AppSupport 14: **92 Swift tests passed**. The requested Python CI-script gate
passed all **18 tests**.

The frontend's iOS-target syntax parse passed on all 35 changed Swift files, as
did a Swift 6 strict-concurrency XCTest isolation probe. Isolated old/new arithmetic
matched exactly for 15 point radii and 42 waveform heights. Parsing requires no SDK
and does not resolve APIs. These are supplementary checks, not Apple-framework
type checks. The temporary probes are not added to the permanent test suite.

`pnpm format:check` must run after scratch cleanup: the requested `-r5` scratch
names are outside the existing ignore rules, so generated SwiftPM JSON/YAML is
otherwise reported as unformatted. Scratch and temporary directories are deleted
at completion.

## Remaining risks, descending order

1. **Medium: Apple type checking and shader compilation.** SwiftUI generic
   constraints, exact iOS 26 SDK actor/Sendable annotations, macros and Metal code
   generation still require Xcode. Passing Linux packages excludes Apple-only UI.
2. **Medium: simulator execution/resources.** XcodeGen output, bundled Cesium web
   resources/default Metal libraries, Keychain behavior and screenshot export need
   the macOS run. No UI flow or attachment was executed locally.
3. **Low: historical documentation gaps.** Some live symbol pages select a newer
   overload, a different platform or fail to load. Existing orientation-based
   ARFrame transforms and some legacy convenience constructors have Apple example
   support but no exact historical SDK declaration checked here.
4. **Low: existing runtime concurrency assumptions.** Main-thread AR/Metal/location
   delegate delivery and the retained immutable ARFrame transfer justify the
   existing preconcurrency/unchecked boundaries; device validation remains necessary.

## Phone training Build A (2026-11-26)

The new module's Apple-only source inventory is complete in the
[App API audit](App/APPLE_API_AUDIT.md#phone-training-build-a-2026-11-26).
This is local source verification, without an Apple SDK or network:

- `Modules/PhoneTrain/Sources/PhoneTrain/CaptureDataset.swift`: awaited AVAsset
  track discovery followed by a synchronous actor-owned AVAssetReader pull loop;
  CoreImage/CoreGraphics RGB scaling and ImageIO JPEG encoding. Verify iOS 26
  AVAssetReader annotations, track Sendability, image orientation and pixel/depth
  colour registration in Xcode and on a saved phone scan.
- `Modules/PhoneTrain/Sources/PhoneTrain/PhoneTrainer.swift`: awaited session
  creation, steps, metrics, evaluation, checkpoint, PLY, preview and close on
  msplat's global runtime actor. Config/descriptor/telemetry values are Sendable
  in the pinned library. No direct Metal factory is called; msplat owns Metal
  creation. Private actor ownership, pause boundaries and auxiliary-operation
  exclusion avoid concurrent native operations. Verify native checkpoint restore,
  foreground transitions, cancellation, thermal stop and resource release on phone.
- `Modules/PhoneTrain/Sources/PhoneTrain/ProcessMemory.swift`: task VM info pointer
  rebinding and physical footprint. Confirm Darwin symbol imports/type layout
  with the iOS 26 SDK and compare the report to Instruments.
- `Modules/PhoneTrain/Sources/PhoneTrain/BenchmarkRunner.swift`: serial sweep,
  thermal notifications and sampled timeline, `os_proc_available_memory`, `uname`,
  actor-owned tasks and atomic JSON. Confirm peak sampling and critical detection
  across native calls and suspension. No background training is scheduled.
- `App/TrainBenchmarkScreen.swift`: MainActor SwiftUI, async detached inventory,
  scene-phase forwarding, cooperative cancellation, icon rows and URL ShareLink.
  `App/DebugMenu.swift` adds only the existing-style gated NavigationLink. Confirm
  hidden access, latest-scan choice, Files visibility and share sheet on phone.

`project.yml` wires local PhoneTrain and exact-version remote Msplat 3.0.0;
`Modules/PhoneTrain/Package.swift` includes that remote only on macOS hosts.
Verify XcodeGen package unification, binary linking and metallib packaging in the
Apple build. Linux tests compile the pure prep/policy/report code, not these five
Apple-only files. API source-file/line references, preset assumptions and the
complete phone acceptance list are in [PhoneTrain](Modules/PhoneTrain/README.md).

## Build B

See [Build B compile self-audit](BUILD_B_REPORT.md#compile-self-audit) for the
complete Apple-only source inventory and SDK ownership checks. The final local
gates cover PhoneTrain, LiveSplat, Upload, App support, CI scripts and formatting.
Apple compilation and physical-device acceptance remain required.

## Live Reality room publisher · 2026-12-19

The app target links LiveKit Swift 2.9.0 through XcodeGen. Linux tests cover the
local LiveLink package, Upload, and AppSupport. The app-only publisher has had
a Swift syntax parse and source review. Apple SDK type checking, physical camera
capture and device throughput still need an iOS build.

- `App/SharedSessionRecorder.swift` starts the publisher after writer admission.
  `ScanIngress` admits the archive first. A waiting room can request one owned
  snapshot. Observe keeps the room after Stop. Dismissal, replacement and
  failure cancel it. AreaCapture owns a RealityKit object-capture session without this
  ARFrame feed and has no room publisher.
- `App/RoomPublisher.swift` uses the configured API root and phone credential.
  Device operation needs HTTPS and a reachable secure WebSocket endpoint.
  No microphone or second camera session is opened. The
  [buffer track](https://github.com/livekit/client-sdk-swift/blob/2.9.0/Sources/LiveKit/Track/Capturers/BufferCapturer.swift)
  is started and fed a CVPixelBuffer before publication so dimensions can resolve.
  Check negotiated dimensions, colour, orientation and frame cadence on 4K and
  fallback formats. Exercise Scan → Watch → Auto during a still and interruption.
- The [room delegate](https://github.com/livekit/client-sdk-swift/blob/2.9.0/Sources/LiveKit/Protocols/RoomDelegate.swift)
  accepts pins only from viewer identities. Its only shared mutable field is lock
  protected. Inspect reconnect, disconnection at Stop, and thermal pressure on
  device. Confirm the original archive, resumable parts and relaunch identity when
  LiveKit is unreachable. New uploads reuse the capture directory UUID. Existing
  upload state always wins on resume.

## Live Reality · 2026-12-19

Source review from `03def5e94` through the integrated tracks. Linux exercises
LiveLink, Upload and AppSupport. The following Apple paths still need Xcode,
the pinned LiveKit dependency and a LiDAR device.

| File in apps/ios                                                                            | API and check                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| ------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| App/RoomPublisher.swift and App/RoomPreview.swift                                           | ARFrame timestamps, capturedImage, ARCamera transform, intrinsics and imageResolution, sceneDepth.depthMap, ARMeshAnchor transform, geometry faces and vertices, Metal buffer contents, offsets, formats, strides and 16/32-bit indices. Check simd_quatf and SIMD matrix orientation. Verify CoreVideo planar luma and DepthFloat32 locks, base addresses and row bytes. Check CIImage, CGAffineTransform, CIContext.jpegRepresentation, sRGB CGColorSpace and ImageIO lossy quality bridging. Compile RoomDelegate data callback with EncryptionType, RemoteParticipant identity, Room connect/disconnect, ConnectOptions, LocalParticipant publish, DataPublishOptions destinations, Dimensions, BufferCaptureOptions, LocalVideoTrack.createBufferTrack/start, BufferCapturer.capture, VideoEncoding, VideoPublishOptions and VideoCodec.vp8. Check permission failure, task cancellation, rotation and timing with two peers. |
| App/ARCameraView.swift                                                                      | ARSessionDelegate frame delivery to the bounded preview mailbox during Quick training.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| App/SharedSessionRecorder.swift                                                             | MainActor preview task, AR session continuity, directory UUID and cancellation on replacement, failure and teardown.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| App/Support/ScanRecordingWorker.swift                                                       | Archive admission under NSLock and synchronous preview handoff outside the lock. Verify preview survives Stop and no further frames reach the archive.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| App/CameraActions.swift                                                                     | MainActor observation state and training camera policy on interruption, background and a subsequent scan.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| App/CameraScreen.swift                                                                      | SwiftUI conditional views, id, sheet transitions, eye symbol, screen-awake policy and Fast training presentation.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| App/ScanQualitySheet.swift                                                                  | SwiftUI State, scenePhase, ForEach, Toggle, accessibility traits, Material, task and onChange. Check URLSession async stop/build responses, retry, site selection, remote decisions and cancellation.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| App/TrainingScreen.swift                                                                    | SwiftUI task and Quick start only while choosing. Check repeated appearance and cancellation.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| App/Support/CaptureUploadQueue.swift and Modules/Upload/Sources/Upload/BundleUploader.swift | UUID forwarding to the upload request. Verify URLSession background restoration and scan association without changing archive contents.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| UITests/HexUITests.swift                                                                    | XCUIApplication switches, descendants, accessibility identifiers, quality selection and result waits. Run fixture and device flows separately.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |

In `App/RoomPublisher.swift`, interrupt URLSession after admission and
interrupt Room.connect before publication. Verify that retries reuse the scan
UUID, that Task.sleep(for:) cancels on teardown and that the preview makes
no copies while waiting for network, user input or backoff. Denied requests
stop without retry. Check the first remote sensor identity across a lost response.

The camera and mesh publisher is guarded by iOS, ARKit and LiveKit imports.
Validate package linkage, Swift concurrency diagnostics and the delegate
witness against the Apple build. Linux cannot exercise these checks.

## Production scene preflight · 2026-12-20

The Hex target in `project.yml` links product `LiveKit` from
`client-sdk-swift` at exact version 2.9.0. The Mac build in `ios.yml` now checks
the Xcode-generated SwiftPM lock after building for testing. Linux can check
the project declaration, Swift syntax and AppSupport tests. Resolving the
package and compiling the Apple-only publisher still require the Mac job.

Release archives use `HEX_API_BASE_URL=https://twin-api.fly.dev` through the
generated Info.plist. The upload and scene paths share `ServiceConfiguration`.
Release ignores stale debug API preferences. The publisher posts to
`/api/v1/scenes/phone` with the phone credential and uses the returned WSS URL
and short-lived grant. No room signing key belongs on a phone. Stop and Build
use the same scene root. Only Debug permits a loopback HTTP/WS pair.

On device, confirm that a grant names `wss://hex-scene-room.fly.dev` without
logging the token. Check for video, pose, mesh and a growing preview on Wi-Fi
and cellular. Repeat with outbound UDP blocked and confirm ICE TCP 7881 in
connection statistics. Check Stop and Build against the original scan UUID.

## Place registration

- Build RoomPublisher, SharedSessionRecorder, CameraScreen and ScanQualitySheet
  together with LiveLink. The existing When In Use string covers the optional
  coarse fix. Test denied, approximate, stale and newly granted location with
  no additional prompt. Check that diagnostics contain no coordinates or images.
- Revisit a surveyed room from another doorway. Verify the first three normal
  tracking frames sampled about 1.3 seconds apart, RGB/depth orientation, and
  the final grant before video. Check poses, stills and refreshed mesh against
  the existing room during Scan and Observe. Verify Stop during a pending choice,
  offline retries, and concurrent builds using each recording's UUID.
- Test the thumbnail and New buttons with VoiceOver, then interrupt a match
  response after commit. Confirm one sensor, no duplicate preview and no pause
  or changes to the local archive.

## Unattended recording · run 10

Reviewed the 2.9.0 tag read-only. Linux does not type-check Apple imports.
Use the same scan UUID through match, disconnect and retry. Check the following
on a LiDAR phone with a 4K format and again on the fallback format.

- **RoomPreview.swift** borrows ARFrame only on the serial ARSession delegate.
  Check `AsyncStream.makeStream(bufferingPolicy: .bufferingOldest(1))`,
  `makeAsyncIterator().next()`, continuation `yield` and `finish`, and cancellation
  in Swift 6. Check the ARCamera tracking state, timing, depth and mesh reads
  listed above, including `MTLBuffer.contents()`. No anchor, Metal pointer,
  ARFrame or source image may escape the callback.
- **Core Video and Accelerate** use `CVPixelBufferPoolCreate` with
  `kCVPixelBufferPixelFormatTypeKey`, `kCVPixelBufferWidthKey`,
  `kCVPixelBufferHeightKey` and `kCVPixelBufferIOSurfacePropertiesKey`.
  Test `CVPixelBufferPoolCreatePixelBufferWithAuxAttributes` with
  `kCVPixelBufferPoolAllocationThresholdKey` set to three. Hold three outputs,
  check the fourth drops and release one to resume. Check `CVPixelBufferGetPixelFormatType`,
  `kCVPixelFormatType_420YpCbCr8BiPlanarFullRange` and
  `kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange`. Verify
  `CVPixelBufferLockBaseAddress` and `CVPixelBufferUnlockBaseAddress` with read-only
  source and writable destination, `CVPixelBufferGetWidth`, `CVPixelBufferGetHeight`,
  `CVPixelBufferGetPlaneCount`, `CVPixelBufferGetBaseAddressOfPlane`,
  `CVPixelBufferGetWidthOfPlane`, `CVPixelBufferGetHeightOfPlane` and
  `CVPixelBufferGetBytesPerRowOfPlane` with padded planes. Check `vImage_Buffer`,
  `vImagePixelCount`, `vImage_Flags(kvImageDoNotTile)`, `vImageScale_Planar8` and
  [vImageScale_CbCr8](<https://developer.apple.com/documentation/accelerate/vimagescale_cbcr8(_:_:_:_:)>) return `kvImageNoError`.
  Compare chroma and aspect at 640 pixels wide. Check JPEG orientation from the
  owned copy with one `CIContext(options: [.cacheIntermediates: false])` per scan.
- **LiveKit** must set [AudioManager.shared](https://github.com/livekit/client-sdk-swift/blob/2.9.0/Sources/LiveKit/Audio/Manager/AudioManager.swift)
  `.audioSession.isAutomaticConfigurationEnabled = false` and successfully call
  `setEngineAvailability(.none)` before `Room(delegate:)`. Verify
  `ConnectOptions(autoSubscribe: false, enableMicrophone: false)` and unchanged
  AVAudioSession category and activation on connect, reconnect and disconnect.
  Force audio setup failure and verify the archive continues without joining.
  Check `room.connectionState == .disconnected`, thrown publish errors and
  interrupted URLSession requests back off from 500 ms up to 8 s.
- **Track lifetime** should span all pins and Observe. Confirm the same track SID,
  actual BufferCapturer dimensions, `VideoEncoding(maxBitrate:maxFps:)` at
  900 kbps and 15 fps maximum, and [VideoPublishOptions](https://github.com/livekit/client-sdk-swift/blob/2.9.0/Sources/LiveKit/Types/Options/VideoPublishOptions.swift)
  with simulcast off and VP8 preferred. [LocalTrackPublication](https://github.com/livekit/client-sdk-swift/blob/2.9.0/Sources/LiveKit/TrackPublications/LocalTrackPublication.swift)
  recomputes sender parameters internally. Verify input cadence changes to 10 fps
  in Watch and 1 fps in Idle without another publication. Confirm pose, still,
  mesh and depth topics survive. Measure delegate time, memory and archive drops.
- **ARCameraView and CameraScreen** use `sessionWasInterrupted(_:)`,
  `sessionShouldAttemptRelocalization(_:)`, [sessionInterruptionEnded(_:)](<https://developer.apple.com/documentation/arkit/arsessionobserver/sessioninterruptionended(_:)>)
  and `session(_:didUpdate:)` with `ARCamera.TrackingState.normal`.
  Check `DispatchQueue.main.async` event order and SwiftUI `scenePhase` across
  calls, inactive and background transitions. Expect “Paused” with Stop available,
  then the same session and writer on normal tracking. Move the phone and verify
  relocalization before more samples. Check explicit Stop while paused, dismissal,
  late resume and `session(_:didFailWithError:)`. Kill mid-scan and check the
  incomplete folder remains local. Validate monotonic timestamps and sample counts.
- **Archive evidence** must retain `AVAssetWriter.status`, `AVAssetWriter.error`
  and `AVAssetReader.error` failure paths. Inspect the stage, allowlisted
  `NSError.domain`, `code` and `NSUnderlyingErrorKey` in the journal and next report.
  Verify both Scan and Model export after publication. Test disk full and codec
  failure separately. Tap refusals and preview outages must never show the red
  document. Verify no paths, descriptions, credentials or images in error records.
